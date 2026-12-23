"""Verify deterministic rehearsals, editable manipulations and frozen legacy flows."""
from contextlib import closing
import copy
import hashlib
import io
import json
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_flow import Clock, DRAFT, HEADERS
from study.config import create_initial, validate
from study.engine import Study
from study.flow import default_flow, describe, flow_for
from study.http import create_apps
from study.storage import Store, dumps
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deployment'))
from backup import snapshot_data


class DesignerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='creative-designer-')
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'data')
        self.addCleanup(self.store.db.close)
        self.study = Study(self.store, clock=Clock())
        self.public, self.admin = create_apps(self.study, {'local_url': 'http://127.0.0.1:8765'})
        self.manager = self.study.previews
        self.addCleanup(self.manager.close)
        self.owner = self.admin.test_client()
        self.assertEqual(self.owner.post('/research/api/login', headers=HEADERS, json={'key': self.store.admin_key}).status_code, 200)

    def create(self, group=1, timing='early', phase='main_edit', source='draft', **extra):
        body = {'source': source, 'editor_version': self.study.settings('pilot')['editor_version'],
                'options': {'group': group, 'timing': timing, 'start_phase': phase}, **extra}
        response = self.owner.post('/research/api/pilot/previews', json=body, headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.get_json())
        result = response.get_json()
        item = self.manager.get('pilot', result['id'])
        return result, item

    def act(self, item, op, **extra):
        meta = item.preview_meta; view = item.view(meta['mode'], meta['token'])
        return item.action(meta['mode'], meta['token'], {'op': op, 'seq': view['seq'], 'edit_version': view['edit_version'],
                    'command': secrets.token_hex(16), **extra})

    def save(self, config):
        settings = self.study.settings('pilot')
        return self.study.change_settings('pilot', {'op': 'save_draft', 'protocol': config, 'editor_version': settings['editor_version']})

    def official_hash(self):
        rows = {t: [tuple(r) for r in self.store.db.execute('SELECT * FROM '+t+' ORDER BY rowid')]
                for t in ['participants', 'blocks', 'participant_sequences', 'invitations', 'revisions', 'modes', 'protocol_drafts', 'revision_features']}
        return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()

    def test_all_four_groups_and_two_timings_are_deterministic_and_isolated(self):
        before = self.official_hash()
        for group in (1, 2, 3, 4):
            for timing in ('early', 'late'):
                result, item = self.create(group, timing, 'timing_suggestion')
                view = item.view('pilot', item.preview_meta['token'])
                raw = json.loads(item.store.db.execute('SELECT data FROM participants').fetchone()[0])
                self.assertEqual(raw['main']['group'], group)
                self.assertEqual(raw['main']['fit'], 'match' if group < 3 else 'mismatch')
                self.assertEqual(raw['timing']['entry'], timing)
                self.assertEqual(view['phase'], 'timing_suggestion')
                self.assertTrue(view['participant_code'].startswith('D-'))
                self.assertEqual(view['preview']['group'], group)
                self.assertNotIn('token', result)
                self.assertEqual(item.store.db.execute('SELECT count(*) FROM blocks').fetchone()[0], 0)
        self.assertEqual(self.official_hash(), before)
        self.assertEqual(len(self.manager.list('pilot')), 8)

    def test_preview_routes_require_admin_and_keep_framing_restricted(self):
        result, item = self.create()
        url = result['url']
        self.assertEqual(self.admin.test_client().get(url).status_code, 401)
        self.assertEqual(self.public.test_client().get(url).status_code, 404)
        page = self.owner.get(url)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers['X-Frame-Options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", page.headers['Content-Security-Policy'])
        with self.owner.get('/research/') as response:
            self.assertEqual(response.headers['X-Frame-Options'], 'DENY')
        self.assertEqual(self.owner.post(url+'api/entry', json={}, headers=HEADERS).status_code, 200)
        self.assertEqual(self.owner.post(url+'api/action', json={}, headers={**HEADERS, 'Origin':'https://other.example'}).status_code, 403)
        self.assertEqual(self.owner.get(url.replace('/pilot/','/formal/')).status_code, 404)
        self.assertEqual(self.owner.post('/research/api/pilot/previews', json={'source':'draft','editor_version':'stale'}, headers=HEADERS).status_code,409)

    def test_changed_recovery_path_layout_and_draft_are_frozen_per_preview(self):
        old_result, old = self.create()
        cfg = copy.deepcopy(self.study.settings('pilot')['active']['protocol'])
        cfg['flow']['recovery']['low'].update(path='confirm', position='editor_top', label='载回我的构思', references=['ai','own'])
        cfg['flow']['steps']['main_edit']['submit_position'] = 'top'
        self.save(cfg)
        _, new = self.create()
        view = new.view('pilot', new.preview_meta['token'])
        self.assertEqual(view['recovery_ui']['position'], 'editor_top')
        self.assertEqual(view['presentation']['submit_position'], 'top')
        self.assertEqual(self.act(new, 'restore_open')['restore_step'], 2)
        restored = self.act(new, 'restore_confirm')
        self.assertEqual(restored['work']['title'], '演示原稿（自动补齐）')
        self.assertEqual(old.view('pilot', old.preview_meta['token'])['recovery_ui']['path'], 'direct')
        old_token = old.preview_meta['token']
        self.manager.close()
        restored_old = self.manager.get('pilot', old_result['id'])
        self.assertEqual(restored_old.preview_meta['token'], old_token)
        self.assertEqual(restored_old.view('pilot', old_token)['recovery_ui']['position'], 'reference_bottom')

    def test_manual_finish_and_click_exposure_are_actual_engine_behaviors(self):
        cfg = copy.deepcopy(self.study.settings('pilot')['active']['protocol'])
        cfg['flow']['steps']['main_draft']['end'] = 'submit'
        cfg['flow']['steps']['timing_suggestion']['end'] = 'submit'
        cfg['flow']['suggestion']['display'] = 'expand'
        self.save(cfg)
        _, writing = self.create(phase='main_draft')
        view = writing.view('pilot', writing.preview_meta['token'])
        self.assertIsNone(view['deadline'])
        self.assertEqual(self.act(writing, 'submit', content=DRAFT)['phase'], 'main_edit')
        _, reading = self.create(phase='timing_suggestion')
        view = reading.view('pilot', reading.preview_meta['token'])
        self.assertNotIn('suggestion', view)
        events = list(reading.store.db.execute("SELECT * FROM events WHERE kind='suggestion_exposed'"))
        self.assertEqual(events, [])
        from study.errors import StudyError
        with self.assertRaisesRegex(StudyError, '先展开'):
            self.act(reading, 'submit')
        self.assertIn('suggestion', self.act(reading, 'suggestion_open'))
        self.assertEqual(reading.store.db.execute("SELECT count(*) FROM events WHERE kind='suggestion_exposed'").fetchone()[0], 1)
        self.assertEqual(self.act(reading, 'submit')['phase'], 'timing_ideas')

    def test_reordered_routes_record_actual_semantics_and_graph_matches_engine(self):
        cfg = copy.deepcopy(self.study.settings('pilot')['active']['protocol'])
        routes = cfg['flow']['timing_orders']; routes['early'], routes['late'] = routes['late'], routes['early']
        self.save(cfg)
        _, item = self.create(timing='early', phase='timing_ideas')
        raw = json.loads(item.store.db.execute('SELECT data FROM participants').fetchone()[0])
        self.assertEqual(raw['timing']['path'], 'late')
        self.assertEqual(raw['timing']['entry'], 'early')
        self.assertEqual(describe(cfg)['paths']['late']['semantic'], 'early')
        self.assertEqual(self.act(item, 'submit', content={'idea1':'演示一','idea2':'演示二'})['phase'], 'timing_final')

    def test_button_appearance_is_enforced_and_pause_time_does_not_count_towards_delay(self):
        from study.errors import StudyError
        cfg = copy.deepcopy(self.study.settings('pilot')['active']['protocol'])
        cfg['flow']['recovery']['low'].update(show_when='after_delay', delay_seconds=10)
        self.save(cfg)
        _, item = self.create()
        self.assertFalse(item.view('pilot', item.preview_meta['token'])['recovery_ui']['available'])
        with self.assertRaisesRegex(StudyError, '出现条件'):
            self.act(item, 'restore_open')
        self.act(item, 'pause', content=DRAFT)
        item.preview_meta['clock_offset'] += 100
        self.assertFalse(item.view('pilot', item.preview_meta['token'])['recovery_ui']['available'])
        self.act(item, 'continue')
        self.assertFalse(item.view('pilot', item.preview_meta['token'])['recovery_ui']['available'])
        item.preview_meta['clock_offset'] += 11
        self.assertTrue(item.view('pilot', item.preview_meta['token'])['recovery_ui']['available'])
        self.act(item, 'restore_open')
        cfg['flow']['recovery']['low'].update(show_when='after_edit', delay_seconds=0)
        self.save(cfg)
        _, edited = self.create()
        self.assertFalse(edited.view('pilot', edited.preview_meta['token'])['recovery_ui']['available'])
        self.assertTrue(self.act(edited, 'save', content=DRAFT)['recovery_ui']['available'])
        cfg['flow']['recovery']['low'].update(show_when='after_delay', delay_seconds=cfg['durations_seconds']['main_edit'])
        with self.assertRaisesRegex(ValueError, '无法在结束前'):
            validate(cfg)

    def test_publication_checks_prevent_missing_manipulations_and_keep_drafts_editable(self):
        cfg = copy.deepcopy(self.study.settings('pilot')['active']['protocol'])
        cfg['flow']['timing_orders']['late'] = cfg['flow']['timing_orders']['early'][:]
        self.save(cfg)
        inspection = self.study.settings('pilot')['flow_editor']
        self.assertFalse(inspection['valid'])
        self.assertIn('两个时机分支不能相同', inspection['errors'][0])
        self.assertTrue(inspection['changes'][0]['flow_change'])
        self.study.change_settings('pilot', {'op':'recruiting','value':False})
        response = self.owner.post('/research/api/pilot/settings', json={'op':'revision','protocol':cfg,'editor_version':self.study.settings('pilot')['editor_version']},headers=HEADERS)
        self.assertEqual(response.status_code,400)
        cfg['flow'] = default_flow(); cfg['flow']['recovery']['high']['path'] = 'direct'
        with self.assertRaisesRegex(ValueError,'低成本'):
            validate(cfg)
        cfg['flow'] = default_flow(); cfg['flow']['steps']['unknown'] = {}
        with self.assertRaises(ValueError): validate(cfg)

    def test_new_content_resets_feature_digit_without_moving_old_records(self):
        settings = self.study.settings('pilot')
        self.assertEqual(settings['active']['release_code'], '0.1.4')
        self.assertEqual(settings['next_version'], '0.2.1')
        pid, recovery, token = self.study.join('pilot', {'invite':settings['invite'],'consent':True,'adult':True,'nonce':secrets.token_hex(16)})
        path = self.store.root/'batches/pilot/v0.1/protocol.json'; frozen = path.read_bytes()
        self.study.change_settings('pilot', {'op':'recruiting','value':False})
        cfg = copy.deepcopy(settings['active']['protocol']); cfg['flow']['recovery']['low']['position']='editor_bottom'
        new = self.study.change_settings('pilot', {'op':'revision','protocol':cfg})
        self.assertEqual(new['active']['release_code'], '0.2.1')
        self.assertEqual(self.study.view('pilot',token)['release_code'],'0.1.4')
        self.assertEqual(path.read_bytes(),frozen)
        self.assertEqual(self.store.db.execute('SELECT revision FROM participants WHERE id=?',(pid,)).fetchone()[0],1)

    def test_legacy_protocol_without_flow_uses_identical_defaults_and_is_not_rewritten(self):
        with tempfile.TemporaryDirectory(prefix='creative-legacy-flow-') as folder:
            legacy = Store(Path(folder))
            try:
                cfg = create_initial(); cfg.pop('flow')
                with legacy.transaction() as db:
                    db.execute('INSERT INTO revisions(mode,created,protocol,image_provider,version_no) VALUES (?,?,?,?,1)',('pilot',1800000000,dumps(cfg),''))
                    db.execute('INSERT INTO modes VALUES (?,?,?,?)',('pilot',1,1,secrets.token_urlsafe(14)))
                engine = Study(legacy,clock=Clock()); path=legacy.root/'batches/pilot/v0.1/protocol.json'; before=path.read_bytes()
                pid, code, token = engine.join('pilot',{'invite':engine.settings('pilot')['invite'],'nonce':secrets.token_hex(16),'adult':True,'consent':True})
                self.assertEqual(engine.view('pilot',token)['presentation'],default_flow()['steps']['main_brief'])
                self.assertNotIn('flow',legacy.revision(legacy.db,1)['protocol'])
                self.assertEqual(path.read_bytes(),before)
            finally: legacy.db.close()

    def test_private_backup_keeps_preview_resume_data_and_raw_export_is_scoped(self):
        result,item=self.create()
        self.act(item,'pause',content=DRAFT)
        settings=self.study.settings('pilot')
        self.study.join('pilot',{'invite':settings['invite'],'nonce':secrets.token_hex(16),'adult':True,'consent':True})
        response=self.owner.get('/research/api/pilot/raw.zip?revision=1')
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertFalse(any('_previews' in name for name in archive.namelist()))
        response.close()
        with tempfile.TemporaryDirectory(prefix='creative-preview-backup-') as folder:
            target=Path(folder)/'data'; snapshot_data(self.store.root,target)
            restored=Store(target)
            try:
                clone=Study(restored); _,admin=create_apps(clone,{'local_url':'http://localhost:8765'})
                try:
                    demo=clone.previews.get('pilot',result['id'])
                    view=demo.view('pilot',demo.preview_meta['token'])
                    self.assertTrue(view['pause'])
                    self.assertEqual(view['work'],DRAFT)
                    self.assertEqual(restored.db.execute('SELECT count(*) FROM participants').fetchone()[0],1)
                finally: clone.previews.close()
            finally: restored.db.close()


if __name__ == '__main__': unittest.main(verbosity=2)
