"""Isolated end-to-end tests for X2 evaluation. No real data or image API."""

import csv
import io
import json
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import dependencies

dependencies()
from study.engine import Study
from study.http import create_apps
from study.pilot_protocol import template1221
from study.pilot_provider import illustration
from study.pilot_ratings import _blind_image, by_participant
from study.storage import Store


MANAGE = '/research/api/pilot/x2-ratings'
BASE = '/research/api/pilot/'
EXPERT = dict(O1=2, O2=6, O3=4, U1=9)
CONSUMER = dict(PI1=1, PI2=7, PI3=4)
HEADERS = {'X-Study-Request': '1'}


class RatingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'quick-demo'
        self.now = 1700000000
        self.start()
        self.publish()

    def start(self):
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.study = Study(self.store, quick=True, clock=lambda: self.now)
        self.addCleanup(self.study.jobs.close)
        self.public, self.admin = create_apps(self.study, dict(access='local', stage_one_demo=True,
                                                                quick=True, local_url='http://127.0.0.1:8765'))
        self.addCleanup(self.study.previews.close)
        self.p = self.public.test_client()
        self.a = self.admin.test_client()
        self.assertEqual(self.a.post('/research/api/login', json={'key': self.store.admin_key},
                                     headers=HEADERS).status_code, 200)

    def publish(self):
        cfg = template1221()
        cfg['main_briefs'].append(dict(cfg['main_briefs'][0], id='other', brief='另一份任务书。'))
        self.study.change_settings('pilot', dict(op='recruiting', value=False))
        self.study.change_settings('pilot', dict(op='revision', protocol=cfg))
        settings = self.study.change_settings('pilot', dict(op='recruiting', value=True))
        self.revision, self.invite = settings['active']['id'], settings['invite']

    def work(self, finish=True):
        pid, _, token = self.study.join('pilot', dict(consent=True, adult=True, invite=self.invite,
                                                       nonce=secrets.token_hex(16)), test_group='G0')
        view = self.study.view('pilot', token)

        def act(op, **fields):
            nonlocal view
            body = dict(op=op, command=secrets.token_hex(16), seq=view['seq'],
                        edit_version=view['edit_version'], **fields)
            view = self.study.action('pilot', token, body)

        act('submit', content={q['id']: q['options'][0] for q in view['questions']})
        act('submit', content=dict(i1='目标一', i2='目标二', i3='目标三', prompt='私人初稿'))
        for stage in (1, 2):
            if stage == 2:
                act('submit', content={'prompt': '私人终稿'})
            self.now += 2
            view = self.study.view('pilot', token)
            job = view['history'][-1]['job']
            act('loaded', job=job)
            act('shown', job=job)
            if stage == 1:
                for _ in range(10):
                    self.now += 3
                    act('view_tick', job=job, visible=True)
            act('advance', job=job)
        self.assertEqual(view['phase'], 'survey')
        if finish:
            for _ in range(3):
                act('submit', content={q['id']: 2 for q in view['questions']})
            self.assertEqual(view['phase'], 'done')
        return pid

    def dashboard(self, **fields):
        result = self.a.post(MANAGE, json=dict(revision=self.revision, **fields), headers=HEADERS)
        self.assertEqual(result.status_code, 200, result.json)
        return result.json

    def invite_for(self, role):
        return self.dashboard(role=role)['links'][0]['key']

    def state(self, key):
        result = self.p.post('/rate/api/state', json={'key': key}, headers=HEADERS)
        self.assertEqual(result.status_code, 200, result.json)
        return result.json

    def submit(self, key, ticket, scores, expected=200, **extra):
        result = self.p.post('/rate/api/submit', json=dict(key=key, ticket=ticket, scores=scores, **extra),
                             headers=HEADERS)
        self.assertEqual(result.status_code, expected, result.json)
        return result.json

    def test_authentication_scope_and_assets(self):
        body = dict(revision=self.revision, role='expert')
        self.assertEqual(self.admin.test_client().post(MANAGE, json=body, headers=HEADERS).status_code, 401)
        self.assertEqual(self.p.post(MANAGE, json=body, headers=HEADERS).status_code, 404)
        self.assertEqual(self.a.post(MANAGE, json=body).status_code, 415)
        self.assertEqual(self.a.post(MANAGE, json=body, headers=HEADERS).status_code, 409)
        for revision in (1, 0, None, True, 'pilot', 2**64):
            resp = self.a.post(MANAGE, json=dict(body, revision=revision), headers=HEADERS)
            self.assertIn(resp.status_code, (400, 404))
        self.assertEqual(self.p.post('/rate/api/state', json=dict(key='invalid'), headers=HEADERS).status_code, 404)
        self.assertEqual(self.p.get('/rate/', environ_base={'REMOTE_ADDR': '10.0.0.1'}).status_code, 404)
        for client, path in ((self.p, '/rate/'), (self.p, '/rate/pilot_ratings.css'),
                             (self.p, '/rate/pilot_ratings.js'), (self.a, '/research/assets/pilot_ratings.js')):
            with client.get(path) as resp:
                self.assertEqual(resp.status_code, 200, path)
                self.assertIn('no-store', resp.headers['Cache-Control'])

    def test_roles_replay_resume_version_and_image_scope(self):
        self.work()
        self.work()
        self.work(finish=False)
        key = self.invite_for('expert')
        consumer = self.invite_for('consumer')
        first = self.state(key)
        self.assertEqual(first['total'], 2)
        self.assertEqual(first['scale'], 9)
        self.assertEqual([q[0] for q in first['questions']], ['O1', 'O2', 'O3', 'U1'])
        self.assertEqual(set(first), {'completed', 'total', 'questions', 'ticket', 'scale', 'product', 'brief'})
        other = self.state(consumer)
        self.assertEqual(other['scale'], 7)
        self.assertEqual(other['price'], '39.90 元')
        self.assertNotIn('brief', other)
        self.assertEqual([q[0] for q in other['questions']], ['PI1', 'PI2', 'PI3'])
        ticket = first['ticket']
        image = self.p.get('/rate/product/' + ticket)
        self.assertEqual(image.data, illustration(2))
        self.assertNotIn('Content-Disposition', image.headers)
        self.assertEqual(self.p.get('/rate/product/' + key).status_code, 404)
        for invalid in ({}, CONSUMER, dict(EXPERT, O1=0), dict(EXPERT, U1=10), dict(EXPERT, O2=True),
                        dict(EXPERT, PI1=1), dict(EXPERT, O3=2.5)):
            self.submit(key, ticket, invalid, 400)
        self.submit(key, ticket, EXPERT, 400, role='consumer')
        self.submit(consumer, other['ticket'], dict(CONSUMER, PI1=8), 400)
        self.submit(consumer, ticket, CONSUMER, 409)
        self.assertEqual(self.state(key), first)
        second = self.submit(key, ticket, EXPERT)
        self.assertNotEqual(second['brief'], first['brief'])
        self.assertNotEqual(second['ticket'], ticket)
        self.assertEqual(second['completed'], 1)
        self.submit(key, ticket, EXPERT, 409)
        self.assertEqual(self.p.get('/rate/product/' + ticket).status_code, 404)
        self.work()
        self.assertEqual(self.dashboard()['eligible'], 3)
        previous = self.revision
        self.publish()
        self.assertEqual(self.dashboard()['works'], [])
        self.assertEqual(self.dashboard()['links'], [])
        self.study.previews.close()
        self.study.jobs.close()
        self.store.db.close()
        self.start()
        self.assertEqual(self.state(key), second)
        self.assertEqual(self.submit(key, second['ticket'], EXPERT), dict(total=2, completed=2))
        self.submit(key, second['ticket'], EXPERT, 409)
        self.assertEqual(self.state(consumer), other)
        result = self.a.get(BASE + 'dashboard?page=analysis&revision=' + str(previous))
        links = result.json['analysis']['ratings']['links']
        self.assertEqual({link['key']: link['completed'] for link in links}, {key: 2, consumer: 0})
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM ratings').fetchone()[0], 2)
        with self.a.get(BASE + 'raw.zip?revision=' + str(previous)) as result:
            with ZipFile(io.BytesIO(result.data)) as archive:
                rows = list(csv.DictReader(io.StringIO(archive.read('x2_ratings.csv').decode('utf-8-sig'))))
                self.assertEqual(sorted(r['position'] for r in rows), ['1', '2'])
                self.assertEqual(len({r['ID'] for r in rows}), 2)

    def test_personal_archive_batch_export_and_means(self):
        pid = self.work()
        before = self.store.db.execute('SELECT * FROM participants WHERE id=?', (pid,)).fetchone()
        keys = []
        for role, scores in (('expert', EXPERT), ('expert', dict(O1=8, O2=8, O3=8, U1=1)),
                             ('consumer', CONSUMER)):
            key = self.invite_for(role)
            keys.append(key)
            self.submit(key, self.state(key)['ticket'], scores)
        self.assertEqual(self.store.db.execute('SELECT data FROM participants WHERE id=?', (pid,)).fetchone()[0],
                         before['data'])
        folder = self.store.participant_path(before)
        self.assertEqual(len(json.loads((folder / 'ratings.json').read_text(encoding='utf-8'))), 3)
        self.work()
        self.assertEqual(by_participant(self.store.db, self.revision)[pid],
                         dict(n_expert=2, n_consumer=1, O=6, U=5, PI=4))
        self.assertEqual(self.dashboard()['works'][0]['O'], 6)
        self.assertIsNone(self.dashboard()['works'][1]['PI'])
        analysis = self.a.get(BASE + 'dashboard?page=analysis&revision=' + str(self.revision))
        self.assertEqual(analysis.json['analysis']['ratings']['works'][0]['PI'], 4)
        self.assertEqual(analysis.json['analysis']['groups'][0]['O'], 6)
        response = self.a.get(BASE + 'analysis.csv?revision=' + str(self.revision))
        wide = list(csv.DictReader(io.StringIO(response.data.decode('utf-8-sig'))))
        self.assertEqual([float(wide[0][k]) for k in ('O', 'U', 'PI')], [6, 5, 4])
        self.assertEqual(wide[1]['O'], '')
        for query, count in (('?id=' + pid, 1), ('?revision=' + str(self.revision), 2)):
            with self.a.get(BASE + 'raw.zip' + query) as result:
                self.assertEqual(result.status_code, 200)
                with ZipFile(io.BytesIO(result.data)) as archive:
                    def records(name):
                        return list(csv.DictReader(io.StringIO(archive.read(name).decode('utf-8-sig'))))
                    details, summary = records('x2_ratings.csv'), records('x2_means.csv')
                    self.assertEqual(len(details), 3)
                    self.assertTrue(all(d['position'] == '1' and d['at'] for d in details))
                    self.assertEqual(len({d['rater'] for d in details}), 3)
                    self.assertEqual(len(summary), count)
                    self.assertEqual([float(summary[0][k]) for k in ('O', 'U', 'PI')], [6, 5, 4])
                    self.assertEqual(records('analysis_wide.csv')[0]['PI'], summary[0]['PI'])
                    self.assertEqual(json.loads(archive.read('x2_scales.json'))['consumer_price'], '39.90 元')
                    if count == 2:
                        self.assertEqual(summary[1]['PI'], '')
                    for path in archive.namelist():
                        self.assertFalse(any(key.encode() in archive.read(path) for key in keys))

    def test_metadata_is_not_sent_to_reviewers(self):
        data = b'prompt-private'
        tag = len(data).to_bytes(4, 'big') + b'tEXt' + data + bytes(4)
        png = b'\x89PNG\r\n\x1a\n' + tag + bytes(4) + b'IEND' + bytes(4)
        jpeg = b'\xff\xd8\xff\xe1' + (len(data) + 2).to_bytes(2, 'big') + data + b'\xff\xd9'
        webp = b'RIFF' + bytes(4) + b'WEBPEXIF' + len(data).to_bytes(4, 'little') + data
        for ext, raw in (('.png', png), ('.jpg', jpeg), ('.webp', webp)):
            self.assertNotIn(data, _blind_image(ext, raw)[0])


if __name__ == '__main__':
    unittest.main()
