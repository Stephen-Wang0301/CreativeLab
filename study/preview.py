"""Private, durable rehearsals using the actual Study engine and participant renderer."""
import copy
import json
from pathlib import Path
import re
import secrets
import threading
import time

from .config import validate
from .pilot_protocol import is_pilot, BRANCH
from .catalog import FEATURE_VERSION
from .engine import Study, StudyError, TIMED, TERMINAL, find
from .flow import timing_semantic, flow_for
from .storage import Store, atomic_write, dumps, timestamp

IDENT = re.compile(r'^[a-f0-9]{32}$')
DEMO_DRAFT = {'title': '演示原稿（自动补齐）', 'concept': '这份稿件仅为跳到指定步骤的调试前置数据。', 'elements': ['演示窗户', '演示路线']}
DEMO_IDEAS = {'idea1': '演示构思一：使用网格排列。', 'idea2': '演示构思二：使用曲线路径。'}


class PreviewStore(Store):
    def allocate_participant(self, db, revision):
        number, code = super().allocate_participant(db, revision)
        return number, 'D-' + code


class PreviewStudy(Study):
    def __init__(self, store, meta):
        self.preview_meta = meta
        super().__init__(store, image_name=meta['image_provider'], clock=lambda: time.time() + meta.get('clock_offset', 0))

    def draw(self, db, scope, choices):
        options = self.preview_meta['options']
        kind = scope[1]
        if 'pilot' in options:
            selected=options['group' if kind=='pilot_T' else 'main_brief']
            if selected not in choices:
                raise StudyError('预览分组或材料无效。')
            return selected
        selected = {'main_brief': options['main_brief'], 'main': options['group'],
                    'timing_material': [options['timing_brief'], options['suggestion']], 'timing': options['timing_path']}[kind]
        if selected not in choices:
            raise StudyError('预览选项与冻结方案不一致，请重新创建预览。', 409)
        return selected

    def image_action(self, db, row, state, revision, body, now):
        if body.get('op') == 'image_generate':
            raise StudyError('调试预览不调用外部图像服务；可检查页面布局或跳过图像。', 409)
        return super().image_action(db, row, state, revision, body, now)

    def public_state(self, row, state, protocol):
        result = super().public_state(row, state, protocol)
        result.update(preview={'id': self.preview_meta['id'], 'source': self.preview_meta['source'],
            'source_version': self.preview_meta.get('source_version'), 'speed': self.preview_meta['speed'],
            'group': self.preview_meta['options']['group'], 'timing': self.preview_meta['options']['timing'],
            'seeded': self.preview_meta['options']['start_phase'] != 'main_brief'}, restart_allowed=False)
        if state.get('pilot'):
            result['preview']['seeded']=self.preview_meta['options']['start_phase']!='pre'
        return result

    def handle(self, db, row, state, revision, body, now):
        if body.get('op', '').startswith('restart_'):
            raise StudyError('请从研究后台新建定向预览；调试记录不生成采集邀请。', 409)
        return super().handle(db, row, state, revision, body, now)


class PreviewManager:
    def __init__(self, study):
        self.study = study
        self.root = study.store.root / '_previews'
        self.lock = threading.RLock()
        self.cache = {}

    def close(self):
        with self.lock:
            for item in self.cache.values():
                item.jobs.close()
                item.store.db.close()
            self.cache.clear()

    def tick(self):
        with self.lock:
            for item in list(self.cache.values()):
                item.tick()

    def _cache(self, item):
        if len(self.cache) >= 8:
            oldest = self.cache.pop(next(iter(self.cache)))
            oldest.jobs.close()
            oldest.store.db.close()
        self.cache[item.preview_meta['id']] = item

    def get(self, mode, ident):
        if not IDENT.fullmatch(ident):
            raise StudyError('找不到此调试预览。', 404)
        with self.lock:
            if ident not in self.cache:
                path = self.root / ident / 'preview.json'
                if not path.is_file() or path.is_symlink():
                    raise StudyError('找不到此调试预览。', 404)
                meta = json.loads(path.read_text(encoding='utf-8'))
                if meta['mode'] != mode:
                    raise StudyError('预览所属阶段不一致。', 404)
                self._cache(PreviewStudy(PreviewStore(path.parent), meta))
            item = self.cache[ident]
            if item.preview_meta['mode'] != mode:
                raise StudyError('预览所属阶段不一致。', 404)
            return item

    def summary(self, meta):
        return {key: meta[key] for key in ('id', 'mode', 'created', 'source', 'source_version', 'speed', 'options')} | {
            'url': f"/research/preview/{meta['mode']}/{meta['id']}/"}

    def list(self, mode):
        if not self.root.exists():
            return []
        result = []
        for folder in self.root.iterdir():
            if not IDENT.fullmatch(folder.name) or folder.is_symlink() or not (folder / 'preview.json').is_file():
                continue
            meta = json.loads((folder / 'preview.json').read_text(encoding='utf-8'))
            if meta['mode'] == mode:
                result.append(self.summary(meta))
        return sorted(result, key=lambda item: item['created'], reverse=True)[:20]

    def create(self, mode, body):
        source = body.get('source', 'draft')
        with self.study.store.lock:
            settings = self.study.settings(mode)
            if source == 'draft':
                if body.get('editor_version') != settings['editor_version']:
                    raise StudyError('草稿已更新，请刷新设计页后再预览。', 409)
                raw = settings['saved_draft'] or (settings['active']['protocol'] if settings['active'] else settings['draft'])
                source_version = '未发布草稿（拟 ' + settings['next_version'] + '）'
                content_no = max((r['version_no'] for r in settings['revisions']), default=0) + 1
                feature_base = FEATURE_VERSION
                image_name = self.study.image_name
            elif source == 'published':
                revision = body.get('revision', settings['active']['id'] if settings['active'] else None)
                if type(revision) is not int or not self.study.store.db.execute('SELECT 1 FROM revisions WHERE id=? AND mode=?', (revision, mode)).fetchone():
                    raise StudyError('请选择已发布的方案版本。')
                frozen = self.study.store.revision(self.study.store.db, revision)
                released = self.study.store.release(self.study.store.db, revision)
                raw, source_version, image_name = frozen['protocol'], released['release_code'], frozen['image_provider']
                content_no, feature_base = frozen['version_no'], FEATURE_VERSION - released['feature_version'] + 1
            else:
                raise StudyError('请选择草稿或已发布方案。')
            try:
                protocol = validate(raw)
            except ValueError as error:
                raise StudyError('请先修正方案检查问题：' + str(error)) from error
        options = copy.deepcopy(body.get('options', {}))
        if not isinstance(options, dict):
            raise StudyError('预览条件格式无效。')
        if is_pilot(protocol):
            total = protocol['flow']['rounds']
            nodes = (['pre', 'initial', 'advice', 'done'] +
                     ['compose'+str(i) for i in range(1 if total==3 else 2, total+1)] +
                     [p+str(i) for p in ('wait','fail','image') for i in range(1,total+1)] +
                     ['survey'+str(i) for i in range(1,total+2)])
            group=options.get('group','G0')
            start=options.get('start_phase','pre')
            task=options.get('main_brief',protocol['main_briefs'][0]['id'])
            point=options.get('choice','own')
            speed=body.get('speed','real')
            if (group not in list(BRANCH) or point not in protocol['flow']['choices'] or speed not in ('fast','real')
                    or task not in [x['id'] for x in protocol['main_briefs']]
                    or start not in nodes
                    or start=='advice' and group=='G0'):
                raise StudyError('请核对预览分组、节点、材料和编辑起点。')
            options=dict(pilot=True,group=group,start_phase=start,choice=point,main_brief=task,timing='')
            return self._create(mode,source,source_version,content_no,feature_base,image_name,protocol,speed,options)
        group = options.get('group', 1)
        timing = options.get('timing', 'early')
        start = options.get('start_phase', 'main_brief')
        speed = body.get('speed', 'real')
        if type(group) is not int or group not in (1, 2, 3, 4) or timing not in ('early', 'late') or speed not in ('real', 'fast'):
            raise StudyError('预览分组、建议时机或计时模式无效。')
        phases = set(flow_for(protocol)['steps'])
        if not isinstance(start, str) or start not in phases or start == 'main_image' and not image_name:
            raise StudyError('此方案无法预览所选步骤。')
        main = next((x for x in protocol['main_briefs'] if x['id'] == options.get('main_brief', protocol['main_briefs'][0]['id'])), None)
        second = next((x for x in protocol['timing_briefs'] if x['id'] == options.get('timing_brief', protocol['timing_briefs'][0]['id'])), None)
        if not main or not second:
            raise StudyError('请选择方案内的简报。')
        intent = options.get('intent', main['intentions'][0]['id'])
        suggestion = options.get('suggestion', second['suggestions'][0]['id'])
        timing_intent = options.get('timing_intent', second['intentions'][0]['id'])
        if (intent not in [x['id'] for x in main['intentions']] or suggestion not in [x['id'] for x in second['suggestions']]
                or timing_intent not in [x['id'] for x in second['intentions']]):
            raise StudyError('优先意图或建议不属于所选简报。')
        path = next(key for key, value in flow_for(protocol)['timing_orders'].items() if timing_semantic(value) == timing)
        options = {'group': group, 'timing': timing, 'timing_path': path, 'start_phase': start,
                   'main_brief': main['id'], 'intent': intent, 'timing_brief': second['id'],
                   'suggestion': suggestion, 'timing_intent': timing_intent}
        return self._create(mode,source,source_version,content_no,feature_base,image_name,protocol,speed,options)

    def _create(self,mode,source,source_version,content_no,feature_base,image_name,protocol,speed,options):
        ident = secrets.token_hex(16)
        meta = {'id': ident, 'mode': mode, 'created': timestamp(time.time()), 'source': source,
                'source_version': source_version, 'speed': speed, 'options': options,
                'image_provider': image_name, 'clock_offset': 0}
        runtime = copy.deepcopy(protocol)
        if speed == 'fast':
            if runtime.get('schema') == 'creative-2s-v1':
                runtime['flow']['first_view_seconds'] = 3
            runtime['durations_seconds'] = {key: min(value, 3 if key == 'timing_suggestion' else 30)
                                           for key, value in runtime['durations_seconds'].items()}
        with self.lock:
            store = PreviewStore(self.root / ident)
            try:
                with store.transaction() as db:
                    db.execute('INSERT INTO revisions(mode,created,protocol,image_provider,version_no) VALUES (?,?,?,?,?)',
                               (mode, time.time(), dumps(runtime), image_name, content_no))
                    db.execute('INSERT INTO revision_features VALUES (?,?)', (1, feature_base))
                    for candidate in ('pilot', 'formal'):
                        db.execute('INSERT INTO modes VALUES (?,?,?,?)', (candidate, 1 if candidate == mode else None,
                                   int(candidate == mode), secrets.token_urlsafe(14)))
                item = PreviewStudy(store, meta)
                pid, recovery, token = item.join(mode, {'consent': True, 'adult': True,
                    'invite': item.settings(mode, False)['invite'], 'nonce': secrets.token_hex(16)})
                meta.update(participant=pid, token=token, source_protocol=protocol)
                self.prepare(item)
                atomic_write(store.root / 'preview.json', dumps(meta, pretty=True))
                self._cache(item)
            except BaseException:
                store.db.close()
                raise
        return self.summary(meta)

    def prepare(self, item):
        meta, mode = item.preview_meta, item.preview_meta['mode']
        target = meta['options']['start_phase']
        view = item.view(mode, meta['token'])
        def act(op, **extra):
            nonlocal view
            view = item.action(mode, meta['token'], {'op': op, 'seq': view['seq'], 'edit_version': view['edit_version'],
                                                    'command': secrets.token_hex(16), **extra})
        if view.get('pilot'):
            for _ in range(30):
                phase=view['phase']
                n=str(view.get('round'))
                if target==phase or target=='compose'+n and phase=='compose' or phase=='survey' and target=='survey'+str(view['page']):
                    return
                if phase in ('pre','survey'):
                    act('submit',content={q['id']:q['options'][0] if 'options' in q else 4 for q in view['questions']})
                elif phase=='initial':
                    act('submit',content=dict(i1='突出质感',i2='呈现日常氛围',i3='展示自然光影',prompt='演示提示词，写实商品摄影，暖色背景。'))
                elif phase=='advice':
                    act('exposed')
                    act('choose',choice=meta['options']['choice'])
                elif phase=='compose':
                    act('submit',content=dict(prompt=(view['work']['prompt'][:view['instructions']['prompt_limit']-16] or '模拟产品图')+' 第'+n+('阶段' if view.get('two_stage') else '轮')+'演示。'))
                elif phase=='generate':
                    if target=='wait'+n:
                        with item.store.transaction() as db:
                            db.execute("UPDATE creative_jobs SET due=? WHERE status='queued'",(item.clock()+8,))
                        return
                    item.jobs.simulate(meta['participant'],True,target=='fail'+n)
                    if target in ('image'+n,'fail'+n):
                        return
                    job = view['history'][-1]['job']
                    act('loaded', job=job)
                    act('shown', job=job)
                    if view.get('two_stage') and n == '1':
                        # Only the isolated, explicitly seeded preview clock is accelerated.
                        remaining = view['view_seconds']
                        while remaining > 0:
                            step = min(3, remaining)
                            meta['clock_offset'] += step
                            remaining -= step
                            act('view_tick', job=job, visible=True)
                    act('advance', job=job)
                else:
                    break
            raise StudyError('无法到达指定步骤。')
        for _ in range(30):
            phase = view['phase']
            if phase == target:
                if phase in TIMED and view['started'] is None:
                    act('start')
                return
            if phase in TERMINAL:
                raise StudyError('无法满足目标步骤的前置条件。')
            if phase in ('main_brief', 'timing_intro'):
                act('choose', intent=meta['options']['intent' if phase == 'main_brief' else 'timing_intent'], experience='some')
            elif phase == 'main_image':
                act('image_skip')
            elif phase == 'main_post':
                act('post', changed='no', reason='演示回顾（由指定步骤预览自动补齐）。')
            elif phase in TIMED:
                if view['started'] is None:
                    act('start')
                if phase == 'timing_suggestion':
                    if not view.get('suggestion'):
                        act('suggestion_open')
                    if view['presentation']['end'] == 'timeout':
                        meta['clock_offset'] += max(0, view['deadline'] - item.clock()) + .01
                        view = item.view(mode, meta['token'])
                    else:
                        act('submit')
                else:
                    content = DEMO_IDEAS if phase == 'timing_ideas' else ({k: v for k,v in DEMO_DRAFT.items() if k != 'elements'} if phase == 'timing_final' else DEMO_DRAFT)
                    if view['presentation']['end'] == 'timeout':
                        act('save', content=content)
                        meta['clock_offset'] += max(0, view['deadline'] - item.clock()) + .01
                        view = item.view(mode, meta['token'])
                    else:
                        act('submit', content=content)
        raise StudyError('预览流程超过允许步骤，请检查方案。')
