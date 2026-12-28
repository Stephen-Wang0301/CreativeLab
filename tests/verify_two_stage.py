"""1221 timing pilot: test on isolated local stores, never submit external requests."""
import io
import csv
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
from study import pilot_provider, pilot_protocol
from study.engine import Study, StudyError
from study.http import create_apps
from study.research import Research
from study.storage import LiveTestStore

HEADERS = {'X-Study-Request': '1'}
BASE = '/p/pilot/api/'


class TwoStages(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.now = 1720000000
        self.store = LiveTestStore(Path(tmp) / 'live-test')
        self.addCleanup(self.store.db.close)
        self.study = Study(self.store, clock=lambda: self.now)
        jobs = self.study.jobs
        self.addCleanup(jobs.close)
        self.enterContext(patch.object(jobs, 'enabled', return_value=True))
        self.enterContext(patch.object(pilot_provider, 'credential', return_value='isolated'))
        self.enterContext(patch.object(pilot_provider, 'endpoint', return_value=(pilot_provider.REFERENCE, 'sync')))
        self.transport = self.enterContext(patch.object(pilot_provider,'call',side_effect=lambda job: dict(url='offline')))
        self.enterContext(patch.object(pilot_provider,'download',return_value=('png', b'isolated')))
        self.publish(pilot_protocol.template1221())
        public, _ = create_apps(self.study, dict(access='local', stage_one_live=True, quick=False))
        self.addCleanup(self.study.previews.close)
        self.client = public.test_client()

    def publish(self, cfg):
        self.study.change_settings('pilot', dict(op='recruiting',value=False))
        self.study.change_settings('pilot', dict(op='revision',protocol=cfg))
        self.rev=self.study.change_settings('pilot',dict(op='recruiting',value=True))['active']['id']

    def post(self, route, **fields):
        return self.client.post(BASE + route, json=fields, headers=HEADERS)

    def do(self, op, expect=200, **fields):
        body = dict(op=op,command=secrets.token_hex(16),seq=self.v['seq'],edit_version=self.v['edit_version'],**fields)
        res = self.post('action',**body)
        self.assertEqual(res.status_code, expect, res.json.get('error'))
        if expect==200:
            self.v = res.json
        return body

    def start(self, group):
        self.v = self.post('local-test/join',invite='',nonce=secrets.token_hex(16),
                           consent=True,adult=True,test_group=group).json['view']
        self.assertEqual(len(self.v['questions']), 5)
        self.do('submit',content={q['id']:q['options'][0] for q in self.v['questions']})
        self.assertEqual(self.v['round'],1)
        self.assertEqual(self.v['instructions']['goals'],'你的初步构思是什么？')
        self.do('submit',expect=400,content=dict(i1='重复', i2='重复', i3='色彩', prompt='独立构思'))
        cmd=self.do('submit',content=dict(i1='味道', i2='粗粝质感', i3='色彩', prompt='独立构思'))
        self.assertEqual(self.post('action',**cmd).status_code,200)
        self.assertEqual(len(self.study.jobs.entries(self.store.db,self.v['id'])),1)
        self.assertIsNone(self.v['deadline'])

    def tick(self):
        pending = []
        self.now += 4
        with patch.object(self.study.jobs.pool, 'submit', side_effect=lambda f,x:pending.append((f,x))):
            self.study.jobs.tick()
        for f,x in pending:
            f(x)
        self.v=self.post('entry',invite='').json['view']

    def choose(self, value):
        self.assertEqual(self.v['phase'],'advice')
        if self.v['history']:
            self.assertTrue(self.v.get('retain_first'))
            self.assertEqual([r['prompt'] for r in self.v['history']],['独立构思'])
            self.assertTrue(self.v['history'][0]['file'])
        self.do('choose',expect=409,choice=value)
        self.do('exposed')
        self.now += 2
        self.do('choose', choice=value)

    def view_first(self):
        self.assertEqual(self.v['phase'],'generate')
        if self.v.get('locked_choice'):
            self.assertEqual(self.v['own'],'独立构思')
            self.assertIn('拾豆里咖啡豆',self.v['suggestion'])
            self.do('choose',expect=409,choice='own')
        else:
            self.assertNotIn('suggestion',self.v)
        r=self.v['history'][0]
        self.assertTrue(r.get('file'))
        self.do('shown',expect=409,job=r['job'])
        self.do('loaded',job=r['job'])
        self.do('shown',job=r['job'])
        self.now+=2
        for op in ('pause', 'withdraw', 'archive_exit', 'restart_prepare', 'restart_confirm'):
            self.do(op, expect=409)
        self.do('view_tick',job=r['job'],visible=True)
        self.assertEqual(self.v['viewed'],2)
        self.do('background')
        self.now+=65
        self.do('foreground')
        self.do('view_tick',job=r['job'],visible=True)
        self.assertEqual(self.v['viewed'],2)
        self.now+=20
        self.do('view_tick',job=r['job'],visible=True)
        self.assertEqual(self.v['viewed'],2)
        self.assertEqual(self.v['view_seconds'],20)
        for i in range(9):
            self.do('advance',expect=409,job=r['job'])
            self.now+=2
            self.do('view_tick',job=r['job'],visible=True)
        self.assertEqual(self.v['viewed'],20)
        self.do('advance',job=r['job'])
        return r['file']

    def finish(self, group):
        self.assertEqual(self.v['phase'],'compose')
        self.assertEqual(self.v['round'],2)
        self.assertEqual(len(self.v['history']),1)
        self.assertNotIn('locked_choice', self.v)
        self.assertEqual('suggestion' in self.v,group!='G0')
        self.do('submit',content=dict(prompt='最终提示词'))
        self.tick()
        self.tick()
        self.assertEqual(self.transport.call_count,2)
        jobs=[c.args[0] for c in self.transport.call_args_list]
        self.assertEqual([j['body']['input']['messages'][0]['content'][0]['text'] for j in jobs],['独立构思','最终提示词'])
        self.assertEqual(jobs[0]['seed'],jobs[1]['seed'])
        job=self.v['history'][1]['job']
        for op in ('loaded','shown','advance'):
            self.do(op,job=job)
        for count in (6,2,3):
            self.assertEqual(len(self.v['questions']),count)
            self.do('submit',content={q['id']:3 for q in self.v['questions']})
        self.assertEqual(self.v['phase'],'done')
        with Research(self.study).raw_zip('pilot', self.rev) as raw, zipfile.ZipFile(raw) as z:
            def read(name):
                return list(csv.DictReader(io.StringIO(z.read(name+'.csv').decode('utf-8-sig'))))
            w=read('analysis_wide')[0]
            self.assertNotIn('H0',w)
            self.assertFalse(set(w) & {'H3','X3','ai','ME','OP'})
            self.assertEqual((w['order_ok'],w['flags'],w['Group']),('True','',group))
            self.assertEqual(len(read('goal_coding')),6)
            self.assertEqual(len(read('questionnaires')),16)
            self.assertEqual(len(read('generation')),2)
            self.assertEqual(len(read('choices')), int(group!='G0'))

    def test_generated_x1_not_available_before_g1_choice(self):
        self.start('G1')
        self.tick()
        self.tick()
        job=self.study.jobs.entries(self.store.db,self.v['id'])[0]
        self.assertEqual(job['status'],'done')
        self.assertEqual(self.client.get(BASE+'image/'+job['file']).status_code,404)
        self.assertEqual(self.v['history'],[])
        self.choose('ai')
        self.assertEqual(self.v['locked_choice'],'ai')
        self.view_first()
        self.assertEqual(self.v['work']['prompt'],self.v['suggestion'])
        self.finish('G1')

    def test_g1_choice_while_request_in_flight(self):
        self.start('G1')
        self.choose('blank')
        self.assertEqual(self.v['locked_choice'],'blank')
        self.assertNotIn('file',self.v['history'][0])
        self.tick()
        self.tick()
        self.view_first()
        self.assertEqual(self.v['work']['prompt'],'')
        self.finish('G1')

    def test_g2_keeps_x1_while_comparing(self):
        self.start('G2')
        self.tick()
        self.tick()
        file=self.view_first()
        with self.client.get(BASE+'image/'+file) as res:
            self.assertEqual(res.status_code,200)
        self.assertEqual(self.v['history'][0]['file'],file)
        self.choose('own')
        self.assertEqual(self.v['work']['prompt'],'独立构思')
        with self.client.get(BASE+'image/'+file) as res:
            self.assertEqual(res.status_code,200)
        self.finish('G2')

    def test_original_batch_keeps_original_g2_comparison(self):
        original = pilot_protocol.template1221()
        original['flow'].pop('retain_first')
        self.publish(original)
        self.start('G2')
        self.tick()
        self.tick()
        file=self.view_first()
        self.assertEqual(self.v['history'],[])
        self.assertEqual(self.client.get(BASE+'image/'+file).status_code,404)
        self.choose('own')
        self.assertIn('suggestion', self.v)

    def test_g0_no_suggestion(self):
        self.start('G0')
        self.tick()
        self.tick()
        self.view_first()
        self.assertEqual(self.v['work']['prompt'],'独立构思')
        self.assertNotIn('suggestion',self.v)
        self.finish('G0')

    def test_preview_nodes_and_legacy(self):
        for g in ['G0','G1','G2']:
            p=self.study.previews.create('pilot',dict(source='published',options=dict(group=g,start_phase='done')))
            demo=self.study.previews.get('pilot',p['id'])
            self.assertEqual(demo.view('pilot',demo.preview_meta['token'])['phase'],'done')
        self.assertEqual(self.transport.call_count,0)
        with self.assertRaises(StudyError):
            self.study.previews.create('pilot',dict(source='published',options=dict(group='G1',start_phase='image3')))
        self.publish(pilot_protocol.template())
        self.v=self.post('local-test/join',invite='',nonce=secrets.token_hex(16),consent=True,adult=True,test_group='G1').json['view']
        self.publish(pilot_protocol.template1221())
        offer = self.post('entry',invite='').json
        self.assertTrue(offer['landing']['two_stage'])
        self.assertEqual(offer['local_switch']['previous_id'], self.v['id'])
        self.assertFalse(self.post('entry',invite='',continue_previous=True).json['view']['two_stage'])
        self.do('withdraw')
        self.post('repeat',previous_id=self.v['id'])
        self.assertTrue(self.post('entry',invite='').json['landing']['two_stage'])


if __name__ == '__main__':
    unittest.main()
