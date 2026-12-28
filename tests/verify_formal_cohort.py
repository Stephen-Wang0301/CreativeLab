"""Isolated formal study. No remote services, credentials or real participants."""
import io
import json
import secrets
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from study import online
from study.storage import Store


class FormalRecruitment(unittest.TestCase):
    origin = 'https://study.example.org'
    path = '/p/formal/api/'
    research = '/research/api/formal/'

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.store = Store(online.target(Path(directory), 'formal'))
        self.addCleanup(self.store.db.close)
        study, tester, (self.public, admin) = online.applications(self.store, 'formal', self.origin)
        self.assertIsNone(tester)
        self.addCleanup(study.jobs.close)
        self.addCleanup(study.previews.close)
        self.enterContext(patch.object(study.jobs, 'enabled', return_value=True))
        self.study = study
        self.invite = study.settings('formal')['invite']
        self.admin = admin.test_client()
        self.assertEqual(self.post(self.admin,'/research/api/login',key=self.store.admin_key).status_code,200)

    def post(self, client, path, **data):
        return client.post(path, json=data, base_url=self.origin,
                           headers={'X-Study-Request':'1','Origin':self.origin})

    def enter(self):
        c = self.public.test_client()
        data = self.post(c,self.path+'entry',invite=self.invite).json
        self.assertNotIn('local_picker',data)
        self.assertEqual(data['landing']['release_code'],'1.1.4')
        return c

    def claim(self,c,**extra):
        return self.post(c,self.path+'join',consent=True,adult=True,
                         invite=self.invite,nonce=secrets.token_hex(23),**extra)

    def read(self,name):
        r = self.admin.get(self.research+name,base_url=self.origin)
        self.assertEqual(r.status_code,200)
        return r


    def test_open_two_more_for_g1_only_on_same_link(self):
        initial=self.store.revision(self.store.db,1)
        def update(serial,g1,g2):
            return self.post(self.admin,self.research+'settings',op='quota',revision=1,
                             serial=serial,limits=dict(G1=g1,G2=g2))
        first=[self.enter() for _ in range(40)]
        self.assertTrue(all(self.claim(c).status_code==200 for c in first))
        self.assertTrue(self.study.landing('formal')['full'])
        self.assertEqual(update(0,19,20).status_code,409)
        self.assertEqual(update(0,20.5,20).status_code,400)
        self.assertEqual(update(0,22,20).json['remaining'],{'G1':2,'G2':0})
        self.assertEqual(update(0,20,22).status_code,409)
        self.assertTrue(self.study.landing('formal')['open'])
        self.assertEqual(self.claim(first[0]).json['view']['participant_code'],'S1-V01-P001')
        self.assertEqual(self.study.settings('formal')['invite'],self.invite)
        clients=[self.enter() for _ in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses=[r.status_code for r in pool.map(self.claim,clients)]
        self.assertEqual(statuses.count(200),2)
        self.assertEqual(statuses.count(409),6)
        rows=list(self.store.db.execute('SELECT participant_no,data FROM participants ORDER BY participant_no'))
        self.assertEqual([r[0] for r in rows[-2:]],[41,42])
        groups=[json.loads(r[1])['main']['group'] for r in rows]
        self.assertEqual([groups.count('G1'),groups.count('G2')],[22,20])
        self.assertEqual(groups[-2:],['G1','G1'])
        self.assertEqual(self.read('dashboard').json['overview']['cap'],42)
        self.assertEqual(self.store.revision(self.store.db,1),initial)
        raw=self.read('raw.zip?revision=1')
        with zipfile.ZipFile(io.BytesIO(raw.data)) as z:
            q=json.loads(z.read('recruitment.json'))
            self.assertEqual(q['serial'],1)
            self.assertEqual(q['used'],dict(G1=22,G2=20))
            self.assertEqual(q['history'][0]['enrolled_G1'],20)
        raw.close()
        self.assertEqual(self.post(self.admin,self.research+'settings',op='recruiting',value=False).status_code,200)
        self.assertEqual(update(1,22,21).status_code,200)
        self.assertFalse(self.study.landing('formal')['open'])
        self.assertEqual(self.post(self.admin,self.research+'settings',op='recruiting',value=True).status_code,200)
        self.assertEqual(self.claim(self.enter()).status_code,200)
        self.assertEqual(self.read('dashboard').json['settings']['quota']['used'],dict(G1=22,G2=21))
        self.assertEqual(update(2,22,10000).status_code,409)

    def test_compact_codes_continue_sequence_and_resume_both_formats(self):
        from study.catalog import participant_code
        def legacy(mode, version, number, quick, **kwargs):
            return participant_code(mode, version, number, quick)
        def claim_and_check():
            join = self.study.join
            issued = []
            def capture(*args, **kwargs):
                result = join(*args, **kwargs)
                issued.append(result)
                return result
            with patch.object(self.study, 'join', side_effect=capture):
                answer = self.claim(self.enter()).json
            self.assertNotIn('resume', answer)
            pid, code, _ = issued[0]
            alias = answer['view']['participant_code']
            result = self.post(self.public.test_client(), self.path+'resume', id=alias, code=code)
            self.assertEqual(result.status_code, 409)
            # Emulate a record from before the single-session change.
            with self.store.transaction() as db:
                db.execute("UPDATE participants SET data=json_remove(data,'$.single_session') WHERE id=?", (pid,))
            return dict(participant_code=alias, code=code)
        with patch('study.storage.participant_code', side_effect=legacy):
            old = claim_and_check()
        new = claim_and_check()
        self.assertEqual(old['participant_code'], 'S1-V0001-P000001')
        self.assertEqual(new['participant_code'], 'S1-V01-P002')
        for identity in (old, new):
            client = self.public.test_client()
            result = self.post(client, self.path+'resume', id=identity['participant_code'],
                               code=identity['code'])
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['view']['participant_code'], identity['participant_code'])
        self.assertEqual(participant_code('formal', 100, 1000, compact=True), 'S1-V100-P1000')

    def test_phone_cannot_reserve_or_join(self):
        client = self.public.test_client()
        client.environ_base['HTTP_USER_AGENT'] = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'
        self.assertEqual(self.post(client, self.path+'entry', invite=self.invite).status_code,403)
        self.assertEqual(self.claim(client).status_code,403)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM participants').fetchone()[0],0)
        self.assertEqual(self.claim(self.enter()).json['view']['participant_code'],'S1-V01-P001')

    def test_one_browser_claim_and_no_retest(self):
        c=self.enter()
        for field in ('group','test_group','T'):
            self.assertEqual(self.claim(c,**{field:'G0'}).status_code,403)
        self.assertEqual(self.post(c,self.path+'local-test/join',test_group='G1').status_code,404)
        self.assertEqual(self.post(c,self.path+'repeat').status_code,404)
        self.assertEqual(self.post(self.admin,self.research+'invitations',revision=1).status_code,409)
        self.assertEqual(self.claim(self.public.test_client()).status_code,409)
        first=self.claim(c).json['view']
        self.assertNotIn('group',first)
        self.assertFalse(first['restart_allowed'])
        self.assertEqual(first['participant_code'],'S1-V01-P001')
        self.assertEqual(self.claim(c).json['view']['id'],first['id'])
        self.assertEqual(self.post(c,self.path+'entry',invite=self.invite).json['view']['id'],first['id'])
        for op in ('pause', 'restart_prepare', 'withdraw'):
            self.assertEqual(self.post(c,self.path+'action',op=op,seq=first['seq'],command=secrets.token_hex(24)).status_code,409)
        self.assertEqual(self.post(self.admin,self.research+'settings',op='recruiting',value=False).status_code,200)
        online.seed_formal(self.store)
        self.assertFalse(self.study.landing('formal')['open'])
        self.assertEqual(self.claim(self.enter()).status_code,409)
        self.assertEqual(self.claim(c).json['view']['id'],first['id'])
        self.assertTrue(self.study.settings('formal')['flow_editor']['valid'])

    def test_parallel_quota_then_full_and_export(self):
        clients=[self.enter() for _ in range(48)]
        # Stress the worst imbalance: first 20 draws choose G1, all later draws must choose G2.
        with patch('study.engine.secrets.choice', side_effect=lambda available:available[0]):
            with ThreadPoolExecutor(max_workers=12) as pool:
                answers=list(pool.map(self.claim,clients))
        admitted=[i for i,r in enumerate(answers) if r.status_code==200]
        self.assertEqual(len(admitted),40)
        self.assertEqual(sum(r.status_code==409 for r in answers),8)
        self.assertTrue(self.study.landing('formal')['full'])
        i=admitted[0]
        self.assertEqual(self.claim(clients[i]).json['view']['id'],answers[i].json['view']['id'])
        rows=list(self.store.db.execute('SELECT participant_code,data FROM participants ORDER BY participant_no'))
        self.assertEqual([r[0] for r in rows],[f'S1-V01-P{n:03d}' for n in range(1,41)])
        self.assertEqual([json.loads(r[1])['main']['group'] for r in rows],['G1']*20+['G2']*20)
        self.assertEqual([json.loads(r[1])['main']['allocation'] for r in rows],['random']*20+['remaining']*20)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM events WHERE kind='group_allocated'").fetchone()[0],40)
        self.assertEqual(self.store.db.execute('SELECT count(*) FROM creative_jobs').fetchone()[0],0)
        self.assertEqual(self.read('dashboard').json['overview']['enrolled'],40)
        self.assertEqual([g['group'] for g in self.read('analysis?revision=1').json['groups']],['G1','G2'])
        csv=self.read('analysis.csv?revision=1')
        self.assertIn(b'allocation',csv.data)
        csv.close()
        raw=self.read('raw.zip?revision=1')
        with zipfile.ZipFile(io.BytesIO(raw.data)) as z:
            self.assertNotIn('G0',z.read('dictionary.txt').decode('utf-8-sig'))
        raw.close()
