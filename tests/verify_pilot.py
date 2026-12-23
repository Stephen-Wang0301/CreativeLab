"""Isolated tests for three-round phase one. External transports are never contacted."""

import csv
import io
import json
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import dependencies

dependencies()
from study import pilot_provider as transport
from study.engine import Study, StudyError
from study.config import validate
from study.http import create_apps
from study.pilot_protocol import template, MODELS
from study.research import Research
from study.storage import Store


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = 1700000000
        self.store = Store(self.temp.name)
        self.addCleanup(self.store.db.close)
        self.study = Study(self.store, quick=True, clock=lambda: self.now)
        self.addCleanup(self.study.jobs.close)
        self.study.change_settings('pilot', dict(op='recruiting', value=False))
        self.study.change_settings('pilot', dict(op='revision', protocol=template()))
        self.cfg = self.study.change_settings('pilot', dict(op='recruiting', value=True))
        self.rev = self.cfg['active']['id']
        self.report = Research(self.study)
        public, admin = create_apps(self.study, {'access': 'local', 'quick': True})
        self.addCleanup(self.study.previews.close)
        self.public = public.test_client()
        self.admin = admin.test_client()
        self.headers = {'X-Study-Request': '1'}
        self.admin.post('/research/api/login', json=dict(key=self.store.admin_key), headers=self.headers)
        self.raw = '  黑咖啡，暖光。\n产品\n'

    def enroll(self):
        pid, _, token = self.study.join(
            'pilot',
            dict(
                consent=True, adult=True, invite=self.cfg['invite'], nonce=secrets.token_hex(16), group='G1'
            ),
        )
        self.pid = pid
        self.token = token
        self.s = self.study
        self.v = self.s.view('pilot', token)
        self.assertEqual(self.v['phase'], 'pre')
        self.assertNotIn('group', self.v)
        self.assertNotIn('suggestion', self.v)
        self.act('submit', content={q['id']: q['options'][0] for q in self.v['questions']})
        self.assertNotIn('group', self.report.detail('pilot', pid)['responses']['main'])
        self.act('submit', content=dict(i1='热', i2='早晨', i3='阳光', prompt=self.raw))
        return self.report.detail('pilot', pid)['responses']['main']['group']

    def preview(self, g='G2', phase='compose1', point='ai'):
        p = self.study.previews.create(
            'pilot', dict(source='published', options=dict(group=g, start_phase=phase, choice=point))
        )
        self.s = self.study.previews.get('pilot', p['id'])
        self.pid = self.s.preview_meta['participant']
        self.token = self.s.preview_meta['token']
        self.v = self.s.view('pilot', self.token)
        return p

    def act(self, op, **extras):
        cmd = dict(
            seq=self.v['seq'], edit_version=self.v['edit_version'], command=secrets.token_hex(16), op=op
        )
        cmd.update(extras)
        self.v = self.s.action('pilot', self.token, cmd)
        return cmd

    def test_local_rehearsal_repeat_is_scoped_and_preserves_the_old_record(self):
        store = Store(Path(self.temp.name) / 'quick-demo')
        self.addCleanup(store.db.close)
        study = Study(store, quick=True, clock=lambda: self.now)
        self.addCleanup(study.jobs.close)
        study.change_settings('pilot', dict(op='recruiting', value=False))
        study.change_settings('pilot', dict(op='revision', protocol=template()))
        settings = study.change_settings('pilot', dict(op='recruiting', value=True))
        net = dict(quick=True, access='local', stage_one_demo=True)
        app, _ = create_apps(study, net)
        self.addCleanup(study.previews.close)
        client = app.test_client()

        def send(route, invitation='', **data):
            headers = dict(self.headers)
            if invitation:
                headers['X-Study-Invitation'] = invitation
            if route in ('join', 'entry'):
                data['invite'] = invitation
            return client.post('/p/pilot/api/' + route, json=data, headers=headers)

        def join(invitation=''):
            return send('join', invitation, consent=True, adult=True, nonce=secrets.token_hex(16)).json['view']

        entry = send('entry').json
        self.assertTrue(entry['local_stage_one'])
        old = join()
        self.assertEqual(send('repeat', previous_id=old['id']).status_code, 409)
        send('action', op='withdraw', seq=old['seq'], command=secrets.token_hex(16))
        def original():
            return tuple(store.db.execute('SELECT data,serial,token,resume FROM participants WHERE id=?',
                                          (old['id'],)).fetchone())

        sealed = original()
        self.assertEqual(send('entry').json['view']['phase'], 'withdrawn')
        self.assertEqual(send('repeat', previous_id='other').status_code, 409)
        self.assertEqual(send('repeat').status_code, 409)
        self.assertEqual(client.post('/p/formal/api/repeat', json={}, headers=self.headers).status_code, 404)
        self.assertEqual(self.public.post('/p/pilot/api/repeat', json={}, headers=self.headers).status_code, 404)
        study.change_settings('pilot', dict(op='recruiting', value=False))
        self.assertEqual(send('repeat', previous_id=old['id']).status_code, 409)
        study.change_settings('pilot', dict(op='recruiting', value=True))
        invite = send('repeat', previous_id=old['id']).json['invite']
        self.assertEqual(send('repeat', previous_id=old['id']).json['invite'], invite)
        self.assertEqual(store.db.execute('SELECT count(*) FROM participants').fetchone()[0], 1)
        landing = send('entry').json
        self.assertEqual(landing['local_invite'], invite)
        self.assertNotEqual(landing['landing']['reserved_code'], old['participant_code'])
        self.assertEqual(send('join', invite, consent=False).status_code, 400)
        new = join(invite)
        self.assertEqual(landing['landing']['reserved_code'], new['participant_code'])
        self.assertEqual(new['phase'], 'pre')
        self.assertEqual(new['id'], send('entry').json['view']['id'])
        self.assertEqual(new['id'], join(invite)['id'])
        self.assertEqual(old['id'], send('entry', settings['invite']).json['view']['id'])
        self.assertEqual(original(), sealed)
        self.assertEqual(store.db.execute('SELECT count(*) FROM participants').fetchone()[0], 2)

    def test_live_entry_selection_and_three_rounds(self):
        from study.storage import LiveTestStore

        store = LiveTestStore(Path(self.temp.name) / 'isolated-live')
        self.addCleanup(store.db.close)
        study = Study(store, clock=lambda: self.now)
        self.addCleanup(study.jobs.close)
        jobs = study.jobs
        self.assertFalse(jobs.demo)
        self.enterContext(patch.object(jobs, 'enabled', return_value=True))
        self.enterContext(patch.object(transport, 'endpoint', return_value=(transport.REFERENCE, 'sync')))
        self.enterContext(patch.object(transport, 'credential', return_value='isolated'))
        call = self.enterContext(patch.object(transport, 'call', side_effect=lambda job: dict(url='offline')))
        self.enterContext(patch.object(transport, 'download', return_value=('png', b'offline')))
        study.change_settings('pilot', dict(op='recruiting', value=False))
        study.change_settings('pilot', dict(op='revision', protocol=template()))
        study.change_settings('pilot', dict(op='recruiting', value=True))
        app, _ = create_apps(study, dict(access='local', quick=False, stage_one_live=True))
        self.addCleanup(study.previews.close)
        route = '/p/pilot/api/'
        client = app.test_client()
        def post(name, **data):
            return client.post(route + name, json=data, headers=self.headers)
        def start(group):
            return post('local-test/join', invite='', test_group=group, consent=True,
                        adult=True, nonce=secrets.token_hex(16))
        def action(op, **data):
            response = post('action', op=op, command=secrets.token_hex(16),
                            seq=view['seq'], edit_version=view['edit_version'], **data)
            self.assertEqual(response.status_code, 200, response.json.get('error'))
            return response.json
        def tick():
            self.now += 20
            pending = []
            with patch.object(jobs.pool, 'submit', side_effect=lambda fn, *a: pending.append((fn, a))):
                jobs.tick()
            for fn, args in pending:
                fn(*args)
        self.assertTrue(post('entry', invite='').json['local_live'])
        self.assertEqual(post('join', test_group='G2').status_code, 409)
        self.assertEqual(start('G3').status_code, 400)
        self.assertEqual(client.post(route + 'local-test/join', json={}, headers=self.headers,
                                     environ_base={'REMOTE_ADDR': '192.0.2.1'}).status_code, 404)
        self.assertEqual(self.public.post(route + 'local-test/join', json={}, headers=self.headers).status_code, 404)
        with self.assertRaises(StudyError):
            self.study.join('pilot', {}, test_group='G2')
        with self.assertRaises(StudyError):
            jobs.trial({})
        allocated = []
        for requested in ('G2', 'G1', 'G0', 'random', 'random', 'random'):
            client = app.test_client()
            view = start(requested).json['view']
            self.assertTrue(view['participant_code'].startswith('L-'))
            self.assertEqual(post('entry', invite='').json['view']['requested_group'], requested)
            self.assertIsNone(view['test_group'])
            view = action('submit', content={q['id']: q['options'][0] for q in view['questions']})
            view = action('submit', content=dict(i1='a', i2='b', i3='c', prompt=self.raw))
            self.assertIsNone(view['deadline'])
            if requested == 'random':
                allocated.append(view['test_group'])
                continue
            self.assertEqual(view['test_group'], requested)
            self.assertFalse(store.db.execute("SELECT * FROM blocks WHERE scope LIKE '%pilot_T%'").fetchall())
            if requested != 'G2':
                self.assertEqual(view['phase'], 'advice' if requested == 'G1' else 'compose')
                continue
            for n in (1, 2, 3):
                if n == 2:
                    self.assertEqual(view['phase'], 'advice')
                    view = action('exposed')
                    view = action('choose', choice='own')
                self.assertEqual(view['phase'], 'compose')
                self.assertEqual(call.call_count, n - 1)
                view = action('submit', content=dict(prompt='coffee ' + str(n)))
                job = view['history'][-1]['job']
                tick()
                tick()
                view = post('entry', invite='').json['view']
                self.assertEqual(view['status'], 'done')
                self.assertEqual(call.call_count, n)
                req = call.call_args.args[0]
                self.assertFalse(req['simulation'])
                self.assertEqual(req['body']['model'], 'qwen-image-3.0')
                self.assertEqual(req['body']['parameters']['n'], 1)
                self.assertEqual(req['body']['input']['messages'][0]['content'][0]['text'], 'coffee ' + str(n))
                view = action('loaded', job=job)
                view = action('shown', job=job)
                view = action('advance', job=job)
            self.assertEqual(view['phase'], 'survey')
            while view['phase'] == 'survey':
                view = action('submit', content={q['id']: 3 for q in view['questions']})
            self.assertEqual(view['phase'], 'done')
            self.assertTrue(post('repeat', previous_id=view['id']).json['invite'])
        self.assertCountEqual(allocated, ['G0', 'G1', 'G2'])

    def test_groups_initial_allocation_and_choice(self):
        for _ in range(2):
            groups = []
            for _ in range(3):
                g = self.enroll()
                groups.append(g)
                if g == 'G1':
                    self.assertEqual(self.v['phase'], 'advice')
                    with self.assertRaises(StudyError):
                        self.act('choose', choice='ai')
                    self.act('exposed')
                    self.act('choose', choice='blank')
                    self.assertEqual(self.v['work']['prompt'], '')
                else:
                    self.assertNotIn('suggestion', self.v)
                    self.assertEqual(self.v['work']['prompt'], self.raw)
            self.assertEqual(sorted(groups), ['G0', 'G1', 'G2'])

    def test_receipt_gate_duplicate_and_pause(self):
        self.preview()
        cmd = self.act('submit', content=dict(prompt=self.raw))
        self.s.action('pilot', self.token, cmd)
        self.assertEqual(len(self.s.jobs.entries(self.s.store.db, self.pid)), 1)
        self.s.jobs.simulate(self.pid, True)
        job = self.v['history'][0]['job']
        self.act('pause')
        self.assertNotIn('history', self.v)
        with self.assertRaises(StudyError):
            self.act('loaded', job=job)
        self.act('continue')
        for name, value in [('advance', job), ('shown', job), ('loaded', 'different')]:
            with self.assertRaises(StudyError):
                self.act(name, job=value)
        self.act('loaded', job=job)
        with self.assertRaises(StudyError):
            self.act('advance', job=job)
        self.act('background')
        with self.assertRaises(StudyError):
            self.act('shown', job=job)
        self.act('foreground')
        self.act('shown', job=job)
        self.assertNotIn('suggestion', self.v)
        self.act('advance', job=job)
        self.assertEqual(self.v['own'], self.raw)
        self.assertIn('suggestion', self.v)
        self.act('exposed')
        self.act('choose', choice='ai')
        self.assertEqual(self.v['work']['prompt'], template()['main_briefs'][0]['advice'])
        with self.assertRaises(StudyError):
            self.act('choose', choice='own')

    def test_preview_and_archives(self):
        for g in ('G0', 'G1', 'G2'):
            p = self.preview(g, 'done')
            self.assertEqual(self.v['phase'], 'done')
            self.assertTrue(self.v['participant_code'].startswith('D-'))
            bundle = Research(self.s).detail('pilot', self.pid)
            m = bundle['responses']['main']
            self.assertEqual(len(m['answers']), 14)
            self.assertEqual(len(bundle['generation']), 3)
            self.assertEqual(len(set(j['seed'] for j in bundle['generation'])), 1)
            self.assertEqual(
                len([e for e in bundle['events'] if e['type'] == 'suggestion_exposed']), int(g != 'G0')
            )
            self.assertEqual(int(g != 'G0'), int('choice' in m))
            self.assertTrue(all(j['simulation'] for j in bundle['generation']))
            with Research(self.s).raw_zip('pilot', 1) as stream, zipfile.ZipFile(stream) as z:
                self.assertIsNone(z.testzip())

                def read(name):
                    return list(csv.DictReader(io.StringIO(z.read(name + '.csv').decode('utf-8-sig'))))

                self.assertEqual(len(read('goal_coding')), 12)
                self.assertEqual(len(read('choices')), int(g != 'G0'))
                self.assertEqual(len(read('questionnaires')), 20)
                self.assertEqual(len(read('generation')), 3)
                self.assertEqual(len(read('content_sources')), {'G0': 0, 'G1': 3, 'G2': 2}[g])
                self.assertEqual(read('analysis_wide')[0]['T'], {'G0': '', 'G1': '0', 'G2': '1'}[g])
                self.assertTrue(all(z.getinfo(r['image_path']) for r in read('rounds')))
                self.assertNotIn(self.token, z.read('participants.csv').decode('utf-8-sig'))
            self.assertEqual(self.admin.get(p['url'] + 'api/state').status_code, 200)
        self.assertEqual(self.report.overview('pilot', self.rev)['enrolled'], 0)
        self.assertFalse(self.store.db.execute('SELECT * FROM blocks').fetchall())

    def test_simulated_retry_and_image_isolation(self):
        p = self.preview('G0', 'fail2')
        self.assertEqual(self.v['status'], 'failed')
        self.act('retry', job=self.v['history'][-1]['job'])
        self.s.jobs.simulate(self.pid, True)
        self.v = self.s.view('pilot', self.token)
        file = self.v['history'][-1]['file']
        with self.admin.get(p['url'] + 'api/image/' + file) as resp:
            self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.public.get('/p/pilot/api/image/' + file).status_code, 401)
        self.act('pause')
        self.assertEqual(self.admin.get(p['url'] + 'api/image/' + file).status_code, 404)
        self.act('continue')
        with self.assertRaises(StudyError):
            self.act('retry', job=self.v['history'][-1]['job'])

    def test_autosave_revision_recovery_and_duration(self):
        self.enroll()
        if self.v['phase'] == 'advice':
            self.act('exposed')
            self.act('choose', choice='own')
        self.now += 10
        self.act('save', content=dict(prompt='新稿'))
        with self.assertRaises(StudyError):
            self.act('save', edit_version=0, content=dict(prompt='旧稿'))
        self.act('pause', content=dict(prompt='最新稿'))
        self.now += 100
        self.act('continue')
        self.assertEqual(self.v['work']['prompt'], '最新稿')
        self.act('background')
        self.now += 12
        self.act('foreground')
        detail = self.report.detail('pilot', self.pid)
        self.s.recovery.restore('pilot', self.pid, detail['progress']['serial'], '测试干预')
        self.v = self.s.view('pilot', self.token)
        self.assertEqual(self.v['work']['prompt'], '最新稿')
        self.now += 2
        self.act('submit', content=self.v['work'])
        self.assertEqual(
            self.report.detail('pilot', self.pid)['responses']['main']['rounds'][0]['edit_seconds'], 12
        )

    def test_protocol_and_model_constraints(self):
        for key, value in [('n', 2), ('prompt_extend', True), ('model', 'unknown'), ('budget_fen', 1)]:
            cfg = template()
            cfg['generation'][key] = value
            with self.assertRaises(ValueError):
                validate(cfg)
        for model in MODELS:
            body = transport.request_body(model, self.raw, 123, '1280*1280')
            self.assertEqual(body['input']['messages'][0]['content'][0]['text'], self.raw)
            self.assertFalse(body['parameters']['prompt_extend'])
            self.assertEqual(body['parameters']['n'], 1)
        with self.assertRaises(StudyError):
            self.study.jobs.trial(
                dict(
                    model='qwen-image-3.0',
                    confirm=True,
                    seed=2,
                    budget_fen=100,
                    command=secrets.token_hex(12),
                    prompt=self.raw,
                )
            )
        self.assertEqual(transport.error_kind('DataInspectionFailed', 'other'), 'content_review')

    def test_mocked_real_transport(self):
        jobs = self.study.jobs
        jobs.demo = False
        # Explicitly substitute the transports, even if a private credential exists.
        with patch.object(jobs, 'enabled', return_value=True), patch.object(
            transport, 'call'
        ) as call, patch.object(transport, 'download') as download:

            def dispatch():
                self.now += 20
                with patch.object(
                    jobs.pool, 'submit', side_effect=lambda fn, *args: pending.append((fn, args))
                ):
                    pending = []
                    jobs.tick()
                for fn, args in pending:
                    fn(*args)

            def trial():
                req = dict(
                    model='qwen-image-3.0',
                    prompt=self.raw,
                    seed=3,
                    confirm=True,
                    budget_fen=100,
                    command=secrets.token_hex(12),
                )
                self.assertEqual(jobs.trial(req), jobs.trial(req))

            def last():
                return jobs.entries(self.store.db, None)[-1]

            trial()
            call.side_effect = TimeoutError
            dispatch()
            dispatch()
            self.assertEqual(last()['status'], 'uncertain')
            self.assertEqual(call.call_count, 1)
            jobs.resolve(last()['id'], '未受理', 'rejected')
            self.assertEqual(last()['reserved_fen'], 0)
            trial()
            call.side_effect = [
                transport.Rejected('http_429'),
                dict(external='fake_result'),
                dict(url='fake_receipt'),
            ]
            download.side_effect = [OSError(), ('png', b'fake_image')]
            for _ in range(5):
                dispatch()
            self.assertEqual(last()['status'], 'done')
            self.assertEqual(call.call_count, 4)
            self.assertEqual(download.call_count, 2)
            self.assertNotIn('fake_receipt', json.dumps(last()))
            trial()
            call.side_effect = transport.Rejected('account_balance')
            dispatch()
            dispatch()
            self.assertEqual(call.call_count, 5)
            self.assertEqual(jobs.holds(self.store.db)[0]['scope'], 'trials')
            jobs.release('trials')
            call.side_effect = transport.Rejected('content_review')
            dispatch()
            self.assertEqual(last()['error'], 'content_review')

    def test_reference_http_envelope_and_validation(self):
        from unittest.mock import MagicMock
        import struct, zlib

        helper = MagicMock()

        def reply(data):
            helper.open.return_value = io.BytesIO(data)

        reference = dict(
            host=transport.REFERENCE, body=transport.request_body("qwen-image-3.0", self.raw, 42, "1280*1280")
        )
        with patch.object(transport.urllib.request, 'build_opener', return_value=helper), patch.object(
            transport, 'credential', return_value='test'
        ), patch.object(transport, 'endpoint', return_value=(transport.REFERENCE, 'sync')):
            url = "https://fixture.oss-cn-beijing.aliyuncs.com/image.png"
            reply(
                json.dumps(
                    dict(output=dict(choices=[dict(message=dict(content=[dict(image=url)]))]))
                ).encode()
            )
            self.assertEqual(transport.call(reference)['url'], url)
            request = helper.open.call_args.args[0]
            self.assertTrue(request.full_url.endswith('/multimodal-generation/generation'))
            self.assertEqual(json.loads(request.data), reference['body'])
            self.assertIsNone(request.get_header('X-dashscope-async'))
            with self.assertRaises(ValueError):
                transport.download('https://localhost/image.png')

            def chunk(kind, data):
                return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

            raw = (
                b'\x89PNG\r\n\x1a\n'
                + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
                + chunk(b'IDAT', zlib.compress(bytes(4)))
                + chunk(b'IEND', b'')
            )
            reply(raw)
            self.assertEqual(transport.download(url), ('png', raw))
            reply(raw[:-8])
            with self.assertRaises(ValueError):
                transport.download(url)

    def test_controlled_revision_after_content_rejection(self):
        g = self.enroll()
        if g == 'G1':
            self.act('exposed')
            self.act('choose', choice='own')
        self.act('submit', content=dict(prompt='原提交'))
        ident = self.v['history'][-1]['job']
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM creative_jobs WHERE id=?', (ident,)).fetchone()
            self.study.jobs.update(db, row, 'failed', error='content_review')
        self.act('revise', job=ident)
        self.assertEqual(self.v['work']['prompt'], '原提交')
        self.act('submit', content=dict(prompt='修改稿'))
        self.study.jobs.simulate(self.pid, True)
        b = self.report.detail('pilot', self.pid)
        self.assertEqual(b['responses']['main']['rounds'][0]['rejected'][0]['prompt'], '原提交')
        self.assertEqual(len(b['responses']['image']['rounds']), 1)
        self.assertEqual(len(b['generation']), 2)

    def test_previews_survive_reopen_and_do_not_leak(self):
        p = self.preview('G2', 'image1')
        self.study.previews.close()
        self.assertEqual(self.admin.get(p['url'] + 'api/state').json['status'], 'done')
        self.assertEqual(self.public.get(p['url'] + 'api/state').status_code, 404)
        self.admin.post('/research/api/logout', json={}, headers=self.headers)
        self.assertEqual(self.admin.get(p['url'] + 'api/state').status_code, 401)
        self.assertEqual(self.admin.get('/research/api/pilot/raw.zip').status_code, 401)

    def test_privacy_legacy_and_frozen_settings(self):
        self.enroll()
        with self.public.get('/p/pilot/api/landing') as landing:
            self.assertNotIn('advice', landing.get_data(as_text=True))
        with self.admin.get('/research/api/pilot/dashboard?page=protocol') as admin:
            self.assertNotIn('Authorization', admin.get_data(as_text=True))
            self.assertTrue(admin.json['settings']['active']['protocol']['schema'])
        self.assertEqual(self.report.overview('pilot', 1)['enrolled'], 0)
        for page in ('overview', 'people', 'analysis', 'protocol'):
            self.assertEqual(self.admin.get('/research/api/pilot/dashboard?page=' + page).status_code, 200)
        cfg = template()
        cfg['main_briefs'][0]['title'] = '新任务'
        self.study.change_settings(
            'pilot', dict(op='save_draft', protocol=cfg, editor_version=self.cfg['editor_version'])
        )
        self.assertNotEqual(self.s.view('pilot', self.token)['brief']['title'], '新任务')


if __name__ == '__main__':
    unittest.main()
