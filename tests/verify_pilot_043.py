"""Confirm the local 0.4.3 amendment does not relabel earlier observations."""
import csv
import io
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import dependencies
dependencies()
from study.engine import Study
from study.http import create_apps
from study.pilot_protocol import template1221
from study.research import Research
from study.storage import Store, dumps


class ReleaseMaterials(unittest.TestCase):
    def test_old_code_cannot_ignore_frozen_amendments(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deployment'))
        self.addCleanup(sys.path.pop, 0)
        from server_release import check_data_compatibility
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        db = root/'data/_system/study.sqlite3'
        db.parent.mkdir(parents=True)
        connection = sqlite3.connect(db)
        self.addCleanup(connection.close)
        connection.execute('CREATE TABLE release_protocols (feature INTEGER)')
        connection.execute('INSERT INTO release_protocols VALUES (3)')
        connection.commit()
        previous = {'study/engine.py': b"'restarted' phase_rules pilot.handle",
                    'study/participation.py': b'', 'study/flow.py': b'', 'study/pilot.py': b''}
        with self.assertRaisesRegex(RuntimeError, 'release-specific'):
            check_data_compatibility(root, previous)

    def test_same_batch_preserves_timing_and_items_by_enrolled_feature(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(root/'quick-demo')
        self.addCleanup(store.db.close)
        study = Study(store, quick=True)
        self.addCleanup(study.jobs.close)
        app, admin = create_apps(study, dict(stage_one_demo=True, access='local', quick=True))
        self.addCleanup(study.previews.close)
        headers = {'X-Study-Request':'1'}
        def register():
            client = app.test_client()
            data = client.post('/p/pilot/api/local-test/join', headers=headers, json=dict(
                invite='',nonce=secrets.token_hex(16),test_group='G0',adult=True,consent=True)).get_json()
            self.assertNotEqual(client.get('/p/pilot/api/reward.png').status_code, 200)
            return client, data['view']

        def submit(client, view, work):
            r = client.post('/p/pilot/api/action', headers=headers, json=dict(op='submit',
                    command=secrets.token_hex(16),seq=view['seq'], edit_version=view['edit_version'],content=work))
            self.assertEqual(r.status_code, 200)
            return r.get_json()

        old = template1221()
        old['flow']['first_view_seconds'] = 30
        old['post'][0]['text'] = '历史题目'
        with patch('study.engine.FEATURE_VERSION',2), patch('study.catalog.FEATURE_VERSION',3):
            study.change_settings('pilot',dict(op='recruiting', value=False))
            for _ in range(3):
                rc = study.change_settings('pilot',dict(op='revision',protocol=old))
            self.assertEqual(rc['active']['release_code'],'0.4.2')
            study.change_settings('pilot',dict(op='recruiting', value=True))
            first = register()
        batch = store.root/'batches/pilot/v0.4'
        original = (batch/'protocol.json').read_bytes()
        rev = rc['active']['id']
        revised = template1221()
        with store.transaction() as db:
            db.execute('INSERT INTO release_protocols VALUES (?,3,?)', (rev,dumps(revised)))
        with self.assertRaises(sqlite3.IntegrityError):
            store.db.execute('DELETE FROM release_protocols')
        store.sync_catalog()
        self.assertEqual(store.catalog_errors,{})
        self.assertEqual((batch/'protocol.json').read_bytes(),original)
        self.assertEqual(json.loads((batch/'releases/protocols/0.4.3.json').read_text('utf8'))['protocol'],revised)
        second = register()
        for (client, view), expected in ((first,30),(second,20)):
            state = submit(client,view,{q['id']:q['options'][0] for q in view['questions']})
            state = submit(client,state,dict(i1='色彩',i2='构图',i3='空间',prompt='测试提示词'))
            self.assertEqual(state['view_seconds'],expected)
        with Research(study).raw_zip('pilot',rev) as fp, ZipFile(fp) as z:
            reader=csv.DictReader(io.StringIO(z.read('questionnaires.csv').decode('utf-8-sig')))
            self.assertEqual({r['enrolled_release']:r['text'] for r in reader if r['id']=='E1'},
                             {'0.4.2':'历史题目','0.4.3':revised['post'][0]['text']})
            for label, exp in [('0.4.2',old),('0.4.3',revised)]:
                self.assertEqual(json.loads(z.read('protocols/'+label+'.json'))['protocol'],exp)

        reviewer=admin.test_client()
        reviewer.post('/research/api/login',headers=headers,json=dict(key=store.admin_key))
        demo=study.previews.create('pilot',dict(source='published',options=dict(group='G2',start_phase='done')))
        asset=root/'reward-wechat.png'
        asset.write_bytes(b'offline-fake')
        with patch('study.http.REWARD_DIR', str(root)):
            response=reviewer.get('/research/preview/pilot/'+demo['id']+'/api/reward.png')
            self.assertEqual(response.data,b'offline-fake')
            response.close()
            self.assertNotEqual(app.test_client().get('/p/pilot/api/reward.png').status_code,200)


if __name__=='__main__':
    unittest.main()
