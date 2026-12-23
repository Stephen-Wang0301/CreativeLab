"""Test the private directory index without accessing real credentials or records."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deployment'))
import local_catalog as catalog


class TestCatalog(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.base/'.creative-study-004').touch()
        self.guide = self.base/'README.md'
        self.guide.write_text('intro\n'+catalog.START+'\nold\n'+catalog.END+'\nprivate-operator-note\n', 'utf8')
        self.dbs = []
        for family, port, name in catalog.STORES:
            folder = self.base/name
            dbname = folder/'_system/study.sqlite3'
            dbname.parent.mkdir(parents=True)
            self.dbs.append(dbname)
            db = sqlite3.connect(dbname)
            self.addCleanup(db.close)
            db.executescript('''
              CREATE TABLE modes(id, revision, recruiting);
              INSERT INTO modes VALUES ('pilot',17,1);
              CREATE TABLE revisions(id,mode,version_no);
              INSERT INTO revisions VALUES (17,'pilot',4);
              CREATE TABLE participants(participant_code,participant_no,data,revision);
              CREATE TABLE invitations(revision,participant,disabled);
              INSERT INTO invitations VALUES (17,NULL,0),(17,NULL,1),(17,'existing',0);
            ''')
            alias = family+'-S0-V0004-P000003'
            batch = folder/'batches/pilot/v0.4'
            (batch/'releases').mkdir(parents=True)
            (batch/'protocol.json').write_text(json.dumps(dict(id=17,version_code='0.4',
                protocol=dict(schema='creative-2s-v1', main_briefs=['一豆里']))),'utf8')
            for version in ['0.4.2','0.4.10']:
                (batch/'releases'/(version+'.json')).write_text('{}', 'utf8')
            if family == 'Q':
                (batch/'participants'/alias/'images').mkdir(parents=True)
                (batch/'participants'/alias/'images'/'x2-ba.png').touch()
                db.execute('INSERT INTO participants VALUES (?,3,?,17)', (alias,json.dumps(dict(phase='done',
                    enrolled_release='0.4.2', last_release='0.4.10',main={'group':'G2','prompt':'raw-private-response'}))))
            db.commit()

    def test_read_only_refresh_keeps_manual_text_and_separates_environments(self):
        before=[f.read_bytes() for f in self.dbs]
        self.assertEqual(catalog.refresh(self.base), (2,1))
        current=self.guide.read_text('utf8')
        self.assertTrue(current.startswith('intro\n') and current.endswith('private-operator-note\n'))
        self.assertNotIn('\nold\n',current)
        self.assertIn('1（1 / 0 / 0） | 1 |',current)
        self.assertIn('0（0 / 0 / 0） | 1 |',current)
        self.assertLess(current.index('[0.4.2]'), current.index('[0.4.10]'))
        index=(self.base/catalog.NAV).read_text('utf8')
        for value in ['Q-S0-V0004-P000003','X2','0.4.10','G2','8919']:
            self.assertIn(value,index)
        self.assertNotIn('private-operator-note',index)
        self.assertNotIn('raw-private-response',index)
        catalog.refresh(self.base)
        self.assertEqual(current,self.guide.read_text('utf8'))
        self.assertEqual(before,[f.read_bytes() for f in self.dbs])

    def test_bad_input_keeps_both_prior_files(self):
        catalog.refresh(self.base)
        saved = (self.base/catalog.NAV).read_bytes()
        self.guide.write_text('operator notes without markers','utf8')
        with self.assertRaises(ValueError):
            catalog.refresh(self.base)
        self.assertEqual(self.guide.read_text('utf8'),'operator notes without markers')
        self.assertEqual(saved,(self.base/catalog.NAV).read_bytes())


if __name__ == '__main__':
    unittest.main()
