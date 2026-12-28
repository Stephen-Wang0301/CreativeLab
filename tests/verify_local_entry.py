"""Local pilot upgrades use isolated fake data and never generate images."""
from pathlib import Path
import secrets
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import dependencies
dependencies()
from study import pilot_provider, pilot_protocol
from study.engine import Study
from study.http import create_apps
from study.storage import LiveTestStore, Store


class LocalEntry(unittest.TestCase):
    def scenario(self, live, phase):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = LiveTestStore(root / 'live-test') if live else Store(root / 'quick-demo')
        self.addCleanup(store.db.close)
        study = Study(store, quick=not live)
        self.addCleanup(study.jobs.close)
        if live:
            self.enterContext(patch.object(study.jobs, 'enabled', return_value=True))
            self.enterContext(patch.object(pilot_provider, 'credential', return_value='offline'))
            self.enterContext(patch.object(pilot_provider, 'endpoint', return_value=(pilot_provider.REFERENCE, 'sync')))
        transport = self.enterContext(patch.object(pilot_provider, 'call', side_effect=AssertionError))

        def publish(protocol):
            study.change_settings('pilot', dict(op='recruiting', value=False))
            study.change_settings('pilot', dict(op='revision', protocol=protocol))
            return study.change_settings('pilot', dict(op='recruiting', value=True))['active']['id']

        revision = publish(pilot_protocol.template1221() if phase == 'long_alias' else pilot_protocol.template())
        app, _ = create_apps(study, dict(access='local', quick=not live, stage_one_live=live,
                                         stage_one_demo=not live))
        self.addCleanup(study.previews.close)
        client = app.test_client()

        def post(route, invite='', status=200, **fields):
            headers = {'X-Study-Request': '1'}
            if invite:
                headers['X-Study-Invitation'] = invite
            if route != 'repeat':
                fields['invite'] = invite
            response = client.post('/p/pilot/api/' + route, json=fields, headers=headers)
            self.assertEqual(response.status_code, status, response.json.get('error'))
            return response.json

        def join(invite=''):
            return post('local-test/join', invite, nonce=secrets.token_hex(16), consent=True,
                        adult=True, test_group='G2')['view']

        if phase == 'long_alias':
            from study.catalog import participant_code
            def legacy(mode, version, number, quick, **kwargs):
                return participant_code(mode, version, number, quick)
            with patch('study.storage.participant_code', side_effect=legacy):
                old = join()
            self.assertRegex(old['participant_code'], r'-V[0-9]{4}-P[0-9]{6}$')
            switch = post('entry')['local_switch']
            self.assertTrue(switch['compact_upgrade'])
            self.assertEqual(switch['target_revision'], revision)
            self.assertEqual(store.db.execute('SELECT count(*) FROM participants').fetchone()[0], 1)
            fields = dict(target_revision=revision, previous_id=old['id'])
            token = post('repeat', **fields)['invite']
            current = join(token)
            self.assertRegex(current['participant_code'], r'-V[0-9]{2}-P[0-9]{3}$')
            self.assertEqual(post('entry')['view']['id'], current['id'])
            self.assertEqual(store.db.execute('SELECT participant_code FROM participants WHERE id=?',
                                              (old['id'],)).fetchone()[0], old['participant_code'])
            transport.assert_not_called()
            return
        old = join()
        if phase in ('unused', 'withdrawn'):
            post('action', op='withdraw', seq=old['seq'], command=secrets.token_hex(16))
        if phase == 'paused':
            post('action', op='pause', content={}, seq=old['seq'], edit_version=old['edit_version'],
                 command=secrets.token_hex(16))
        invite = post('repeat', previous_id=old['id'])['invite'] if phase == 'unused' else ''
        personal = study.access.create('pilot')['token']
        revision = publish(pilot_protocol.template1221())
        db = store.db

        def snapshot():
            return [tuple(r) for r in db.execute('SELECT * FROM participants WHERE id=?', (old['id'],))]

        def reservations():
            return [tuple(r) for r in db.execute('SELECT * FROM invitations ORDER BY id')]

        before, saved = snapshot(), reservations()
        preview = post('entry')
        self.assertTrue(preview['landing']['open'] and preview['landing']['two_stage'])
        self.assertEqual(post('entry', invite, from_tab=True), preview if not invite else
                         {k: v for k, v in preview.items() if k != 'local_invite'})
        switch = preview['local_switch']
        self.assertEqual(switch['target_revision'], revision)
        self.assertFalse(post('entry', personal)['landing']['open'])
        self.assertEqual(snapshot(), before)
        self.assertEqual(reservations(), saved)
        if invite:
            self.assertIsNone(switch['previous_id'])
            self.assertEqual(preview['local_invite'], invite)
            self.assertFalse(post('entry', invite)['landing']['open'])
        else:
            self.assertEqual(switch['previous_id'], old['id'])
            self.assertEqual(switch['paused'], phase == 'paused')
            self.assertEqual(post('entry', continue_previous=True)['view']['id'], old['id'])
        before = snapshot()
        fields = dict(target_revision=revision, previous_id=switch['previous_id'])
        post('repeat', invite, 409, previous_id=switch['previous_id'], target_revision=revision-1)
        study.change_settings('pilot', dict(op='recruiting', value=False))
        post('repeat', invite, 409, **fields)
        study.change_settings('pilot', dict(op='recruiting', value=True))
        new = post('repeat', invite, **fields)['invite']
        self.assertEqual(post('repeat', invite, **fields)['invite'], new)
        self.assertEqual(len(reservations()), len(saved) + 1)
        self.assertTrue(post('entry')['landing']['open'])
        current = join(new)
        self.assertNotEqual(current['id'], old['id'])
        self.assertEqual(post('entry')['view']['id'], current['id'])
        self.assertEqual(snapshot(), before)
        self.assertEqual(len(db.execute('SELECT * FROM participants').fetchall()), 2)
        transport.assert_not_called()

    def test_simulated(self):
        for phase in ('unused', 'active', 'paused', 'withdrawn', 'long_alias'):
            with self.subTest(phase=phase):
                self.scenario(False, phase)

    def test_live(self):
        for phase in ('unused', 'active', 'paused', 'withdrawn', 'long_alias'):
            with self.subTest(phase=phase):
                self.scenario(True, phase)


if __name__ == '__main__':
    unittest.main()
