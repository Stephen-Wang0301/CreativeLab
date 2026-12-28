"""Exercise the two mounted environments in isolation, with no external API call."""
from pathlib import Path
from tempfile import TemporaryDirectory
import secrets
import threading
import unittest
from unittest.mock import patch

from werkzeug.test import Client
from werkzeug.wrappers import Response

from study import online
from study.launch import bind_server
from study.storage import Store, LiveTestStore
from study.pilot_protocol import template1221


class OnlineTests(unittest.TestCase):
    origin = 'https://pilot.example.org'

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scopes = {}
        self.threads = []
        self.channels = {}
        self.ports = {}
        self.addCleanup(self.shutdown)
        self.dashboard_key=secrets.token_urlsafe(32)
        for name in ['sim', 'live']:
            store = (LiveTestStore if name == 'live' else Store)(online.target(self.root, name))
            study, tester, apps = online.applications(store, name, self.origin, dashboard_key=self.dashboard_key)
            self.scopes[name] = study, tester
            channel = self.channels[name] = secrets.token_hex(32)
            self.ports[name] = []
            for i, app in enumerate(apps):
                handler = online.internal(app, self.origin, tester, channel, name, bool(i))
                listener = bind_server(handler, '127.0.0.1', 0, 2, 4000000)
                self.ports[name].append(listener.effective_port)
                thread = threading.Thread(target=listener.run, daemon=True)
                thread.start()
                self.threads.append((listener,thread))
        self.mapping = patch.dict(online.PORTS, self.ports)
        self.mapping.start()
        self.addCleanup(self.mapping.stop)
        self.client = Client(self.route, Response)
        self.enterContext(patch.object(online, 'DATA', self.root))
        self.enterContext(patch.object(online, 'RESERVE', 0))

    def shutdown(self):
        for listener,thread in self.threads:
            listener.close()
        for study,_ in self.scopes.values():
            study.previews.close()
            study.jobs.close()
            study.store.db.close()

    def route(self,env,start):
        name, path = env['PATH_INFO'][1:].split('/',1)
        return online.relay(env,start,self.origin,name,'/'+path,self.channels[name])

    def get(self,path):
        return self.client.get(path,base_url=self.origin)

    def post(self,path,body,test=''):
        return self.client.post(path,base_url=self.origin,json=body,
            headers={'X-Study-Request':'1','X-Study-Test':test,'Origin':self.origin})

    def test_phone_requests_stop_before_enrollment(self):
        for name, (study, tester) in self.scopes.items():
            for headers in ({'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)'},
                            {'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Mobile MicroMessenger'},
                            {'Sec-CH-UA-Mobile': '?1'}):
                page = self.client.get('/'+name+'/', base_url=self.origin, headers=headers)
                self.assertEqual(page.status_code, 200)
                self.assertIn('实验不支持手机参与，请切换到个人电脑完成', page.text)
                self.assertIn('/'+name+'/assets/pilot.css', page.text)
                self.assertNotIn('participant.js', page.text)
                for op in ('entry', 'local-test/join', 'repeat'):
                    response = self.client.post('/'+name+'/test/p/pilot/api/'+op, base_url=self.origin,
                        headers={**headers, 'X-Study-Test':tester,'Origin':self.origin,'X-Study-Request':'1'},
                        json={'invite':'','consent':True,'adult':True,'test_group':'G1','nonce':secrets.token_hex(16)})
                    self.assertEqual(response.status_code, 403)
                    self.assertIn('实验不支持手机参与', response.json['error'])
            self.assertEqual(study.store.db.execute('SELECT count(*) FROM participants').fetchone()[0], 0)

    def test_dashboard_session_has_distinct_scope_and_expires_on_logout(self):
        from itsdangerous import TimestampSigner
        sign=TimestampSigner(self.dashboard_key,salt='creative-dashboard-login')
        self.assertEqual(self.post('/sim/research/api/login',dict(key='invalid')).status_code,403)
        self.assertEqual(self.post('/sim/research/api/login',dict(key=sign.sign('operator').decode())).status_code,200)
        self.assertEqual(self.get('/live/research/api/health').status_code,200)
        self.assertEqual(self.post('/live/research/api/logout',{}).status_code,200)
        self.assertEqual(self.get('/sim/research/api/health').status_code,401)
        self.assertEqual(self.get('/live/research/api/health').status_code,401)

    def test_two_mounts_keep_admin_tester_and_participant_separate(self):
        for name,(study,tester) in self.scopes.items():
            store = study.store
            p = '/'+name
            self.assertEqual(study.landing('pilot')['release_code'],'0.4.5')
            self.assertEqual(store.revision(store.db,4)['protocol'],template1221())
            self.assertIn(p+'/assets/pilot.js',self.get(p+'/').text)
            self.assertNotIn(tester,self.get(p+'/').text)
            for old_path in ('/test/p/pilot/', '/p/pilot/', '/test/', '/p/pilot'):
                self.assertEqual(self.get(p+old_path).headers['Location'],p+'/')
            self.assertEqual(self.get(p+'/research/api/pilot/dashboard').status_code,401)
            self.assertIn(p+'/research/assets/',self.get(p+'/research/').text)
            self.assertIn(p+'/rate/pilot_ratings.js',self.get(p+'/rate/').text)
            self.assertEqual(self.get(p+'/research/api/health').status_code,401)
            self.assertEqual(self.post(p+'/research/api/login',dict(key=store.admin_key)).status_code,200)
            self.assertEqual(self.get(p+'/research/api/health').json['network']['public_url'],self.origin+p)
            self.assertNotIn(tester,self.get(p+'/research/api/health').text)
            self.assertEqual(self.get(p+'/research/api/pilot/dashboard').json['settings']['entry_path'],p+'/#test='+tester)
            self.assertTrue(self.post(p+'/research/api/pilot/x2-ratings',{'revision':4}).json['enabled'])
            self.assertEqual(self.post(p+'/test/p/pilot/api/entry',{}).status_code,403)
            self.assertEqual(self.post(p+'/test/p/pilot/api/entry',{},self.scopes['live' if name=='sim' else 'sim'][1]).status_code,403)
            entry = self.post(p+'/test/p/pilot/api/entry',{},tester).json
            self.assertTrue(entry['local_stage_one'])
            self.assertEqual(bool(entry.get('local_live')),name=='live')
            ordinary = self.post(p+'/p/pilot/api/entry',{},tester)
            self.assertNotIn('local_stage_one',ordinary.json)
            self.assertEqual(self.post(p+'/p/pilot/api/join',dict(test_group='G1')).status_code,403)
            self.assertEqual(self.post(p+'/p/pilot/api/local-test/join',{},tester).status_code,404)
            self.assertEqual(store.db.execute('select count(*) from participants').fetchone()[0],0)
            self.assertEqual(self.get(p+'/p/pilot/api/reward.png').status_code,401)

    def test_enrollment_and_repeatable_bootstrap(self):
        for name,(study,tester) in self.scopes.items():
            p = '/'+name
            store = study.store
            with patch.object(study.jobs,'enabled',return_value=True):
                body = dict(nonce=secrets.token_urlsafe(24),consent=True,adult=True,invite='',test_group='G2')
                result = self.post(p+'/test/p/pilot/api/local-test/join',body,tester)
                self.assertEqual(result.status_code,200,result.text[:100])
                self.assertEqual(result.json['view']['requested_group'],'G2')
                prefix = 'Q' if name == 'sim' else 'L'
                self.assertEqual(result.json['view']['participant_code'],prefix+'-S0-V04-P001')
                self.assertIn('view',self.post(p+'/test/p/pilot/api/entry',{},tester).json)
                self.assertIn('landing',self.post(p+'/p/pilot/api/entry',{}).json)
                invite = store.db.execute("SELECT invite FROM modes WHERE id='pilot'").fetchone()[0]
                ordinary = self.post(p+'/p/pilot/api/join',dict(nonce=secrets.token_urlsafe(24),consent=True,adult=True,invite=invite))
                self.assertEqual(ordinary.status_code,403)
            online.seed(store)
            self.assertEqual(store.db.execute('SELECT count(*) FROM participants').fetchone()[0],1)
            self.assertEqual(store.db.execute('SELECT count(*) FROM revisions').fetchone()[0],1)
            self.assertEqual(store.db.execute('SELECT count(*) FROM creative_jobs').fetchone()[0],0)
            self.assertEqual(self.post(p+'/research/api/login',dict(key=store.admin_key)).status_code,200)
            for filename in ('raw.zip','analysis.csv'):
                data = self.get(p+'/research/api/pilot/'+filename+'?revision=4')
                self.assertEqual(data.status_code,200)
                self.assertIn('online-'+name+'-',data.headers['Content-Disposition'])
                self.assertTrue(data.data)
                data.close()
