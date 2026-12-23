"""One declarative flow used by the engine, participant UI and design inspector."""
import copy
import math

NODES = {
    'main_brief': ('阅读任务简报', '阅读简报，并选出你最希望在方案中体现的方向。', '保存选择并继续'),
    'main_draft': ('独立构思', '请写出自己的初始方案，至少填写两个不同的关键视觉元素。', '提交本阶段'),
    'main_edit': ('编辑视觉方案', '请以工作稿为起点完成定稿。你可以查看参考稿、自由编辑或恢复原稿。', '提交本阶段'),
    'main_image': ('选择最终图像', '用已封存的文字方案生成候选图，再选择一张提交。', '提交候选图'),
    'main_post': ('回顾你的设计', '文字定稿已经封存。请简短回顾刚才的决策。', '保存并进入任务二'),
    'timing_intro': ('阅读任务简报', '请根据这份新简报单独选择优先意图。', '保存选择并继续'),
    'timing_suggestion': ('阅读一条 AI 建议', '请阅读完整建议，计时结束后页面会进入下一步。', '读完并继续'),
    'timing_ideas': ('写下两条构思', '为这份简报写下两个可以继续发展的创意方向。', '提交本阶段'),
    'timing_final': ('完成视觉提案', '提交一句主题语和约 150 字的视觉提案。', '提交本阶段'),
}
TIMED = {'main_draft', 'main_edit', 'timing_suggestion', 'timing_ideas', 'timing_final'}
PATHS = {'direct': ('直接恢复', ['恢复原稿']), 'confirm': ('确认后恢复', ['打开确认', '确认恢复']),
         'history_confirm': ('经历史恢复', ['打开历史', '选择本人原稿', '确认恢复'])}
POSITIONS = {'reference_top': '参考区顶部', 'reference_bottom': '参考区底部',
             'editor_top': '编辑区顶部', 'editor_bottom': '编辑区底部'}
ENDS = {'submit_or_timeout': '提交或计时结束', 'submit': '手动提交结束', 'timeout': '仅计时结束'}
SHOW = {'stage_start': '开始编辑时出现', 'after_edit': '首次编辑保存后出现', 'after_delay': '编辑开始一段时间后出现'}


def default_flow():
    return {'schema': 1, 'steps': {key: {'title': value[0], 'description': value[1],
        'submit_label': value[2], 'submit_position': 'bottom', 'start_label': '开始本阶段',
        'end': 'timeout' if key == 'timing_suggestion' else 'submit_or_timeout' if key in TIMED else 'submit'}
        for key, value in NODES.items()},
        'timing_orders': {'early': ['timing_suggestion', 'timing_ideas', 'timing_final'],
                          'late': ['timing_ideas', 'timing_suggestion', 'timing_final']},
        'recovery': {key: {'path': path, 'label': '恢复我的原稿', 'position': 'reference_bottom',
                          'references': ['own', 'ai'], 'show_when': 'stage_start', 'delay_seconds': 0}
                     for key, path in [('low', 'direct'), ('high', 'history_confirm')]},
        'suggestion': {'display': 'automatic', 'open_label': '展开 AI 建议'}}


def validate_flow(raw, allow_incomplete=False):
    if raw is None:
        return default_flow()
    if not isinstance(raw, dict) or type(raw.get('schema')) is not int or raw.get('schema') != 1 or set(raw) != set(default_flow()):
        raise ValueError('流程须使用受支持的 schema 1，不能含未知的流程字段。')
    result = copy.deepcopy(raw)
    def text(obj, key, maximum):
        value = obj.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > maximum:
            raise ValueError(f'流程 {key} 须填写 1–{maximum} 字。')
    if not isinstance(raw['steps'], dict) or set(raw['steps']) != set(NODES):
        raise ValueError('流程必须包含全部必要步骤，不能删除或添加未知步骤。')
    for key, step in raw['steps'].items():
        if not isinstance(step, dict) or set(step) != set(default_flow()['steps'][key]):
            raise ValueError('步骤字段无效：' + key)
        for name, maximum in [('title', 100), ('description', 1000), ('submit_label', 60), ('start_label', 60)]:
            text(step, name, maximum)
        if not isinstance(step['submit_position'], str) or not isinstance(step['end'], str) or step['submit_position'] not in {'top', 'bottom'} or step['end'] not in ENDS:
            raise ValueError('步骤按钮位置或结束方式无效。')
        if key not in TIMED and step['end'] != 'submit':
            raise ValueError('阅读选择、图像和回顾步骤须由参与者操作完成。')
    orders = raw['timing_orders']
    if not isinstance(orders, dict) or set(orders) != {'early', 'late'}:
        raise ValueError('时机任务须保留两条条件分支。')
    for order in orders.values():
        if (not isinstance(order, list) or len(order) != 3 or not all(isinstance(x, str) for x in order) or set(order) !=
                {'timing_suggestion', 'timing_ideas', 'timing_final'} or order[-1] != 'timing_final'):
            raise ValueError('建议阅读、构思两案必须各出现一次，最终提案必须在两者之后。')
    if not allow_incomplete and orders['early'] == orders['late']:
        raise ValueError('两个时机分支不能相同，否则建议时机操控没有差异。')
    if not isinstance(raw['recovery'], dict) or set(raw['recovery']) != {'low', 'high'}:
        raise ValueError('须保留低成本和高成本两种恢复条件。')
    for key, profile in raw['recovery'].items():
        if (not isinstance(profile, dict) or not {'path', 'label', 'position', 'references'} <= set(profile)
                or set(profile) - {'path', 'label', 'position', 'references', 'show_when', 'delay_seconds'}
                or not isinstance(profile['path'], str) or not isinstance(profile['position'], str)
                or profile['path'] not in PATHS or profile['position'] not in POSITIONS
                or profile['references'] not in [['own', 'ai'], ['ai', 'own']]):
            raise ValueError('恢复路径、按钮区域或参考稿顺序无效。')
        text(profile, 'label', 60)
        normalized = result['recovery'][key]
        normalized.setdefault('show_when', 'stage_start'); normalized.setdefault('delay_seconds', 0)
        if (not isinstance(normalized['show_when'], str) or normalized['show_when'] not in SHOW
                or type(normalized['delay_seconds']) is not int or not 0 <= normalized['delay_seconds'] <= 3600):
            raise ValueError('恢复按钮出现条件或延迟秒数无效。')
        if normalized['show_when'] != 'after_delay':
            normalized['delay_seconds'] = 0
    if not allow_incomplete and len(PATHS[raw['recovery']['low']['path']][1]) >= len(PATHS[raw['recovery']['high']['path']][1]):
        raise ValueError('低成本恢复的点击步数须少于高成本恢复，避免两种操控失去区别。')
    suggestion = raw['suggestion']
    if (not isinstance(suggestion, dict) or set(suggestion) != {'display', 'open_label'}
            or not isinstance(suggestion['display'], str) or suggestion['display'] not in {'automatic', 'expand'}):
        raise ValueError('AI 建议须选择自动展示或点击展开。')
    text(suggestion, 'open_label', 60)
    return result


def flow_for(protocol):
    return validate_flow(protocol.get('flow'), allow_incomplete=True)


def phase_rules(protocol, phase):
    return flow_for(protocol)['steps'].get(phase, {})


def recovery_rules(protocol, group):
    return flow_for(protocol)['recovery']['low' if group in (1, 3) else 'high']


def recovery_availability(profile, state, now):
    mode = profile.get('show_when', 'stage_start')
    due = (state['started'] + state.get('phase_pause_seconds', 0) + profile.get('delay_seconds', 0)
           if mode == 'after_delay' and state.get('started') is not None else None)
    moment = state['pause']['since'] if state.get('pause') else now
    available = mode == 'stage_start' or mode == 'after_edit' and state['edit_version'] > 0 or mode == 'after_delay' and due is not None and moment >= due
    return {'available': bool(available), 'available_at': due,
            'remaining_seconds': max(0, math.ceil(due - moment)) if due is not None else None}


def timing_order(protocol, timing):
    return flow_for(protocol)['timing_orders'][timing.get('path', timing.get('entry', 'early'))]


def timing_semantic(order):
    return 'early' if order.index('timing_suggestion') < order.index('timing_ideas') else 'late'


def group_label(protocol, group):
    return ('契合' if group in (1, 2) else '偏离') + ' × ' + PATHS[recovery_rules(protocol, group)['path']][0]


def describe(protocol, image_enabled=False):
    flow = flow_for(protocol)
    paths = {}
    main = ['main_brief', 'main_draft', 'main_edit'] + (['main_image'] if image_enabled else []) + ['main_post', 'timing_intro']
    for name, order in flow['timing_orders'].items():
        ids = main + order
        paths[name] = {'ids': ids, 'semantic': timing_semantic(order), 'edges': list(zip(ids, ids[1:])),
                       'label': ('分支 A' if name == 'early' else '分支 B') + ' · ' + ('早期建议' if timing_semantic(order) == 'early' else '延后建议')}
    return {'nodes': [{'id': key, **step, 'duration': protocol['durations_seconds'].get(key),
                        'timed': key in TIMED} for key, step in flow['steps'].items()], 'paths': paths,
            'conditions': [{'group': g, 'label': group_label(protocol, g),
                **recovery_rules(protocol, g), 'clicks': PATHS[recovery_rules(protocol, g)['path']][1]} for g in (1, 2, 3, 4)],
            'image_enabled': image_enabled}


def differences(previous, current):
    previous = copy.deepcopy(previous or {})
    current = copy.deepcopy(current)
    previous['flow'] = flow_for(previous)
    current['flow'] = flow_for(current)
    result = []
    labels = {'flow': '流程', 'steps': '步骤', 'timing_orders': '建议时机顺序', 'recovery': '恢复操作',
              'show_when': '出现条件', 'delay_seconds': '出现延迟（秒）',
              'early': '分支 A', 'late': '分支 B', 'low': '低成本', 'high': '高成本',
              'position': '按钮区域', 'path': '操作路径', 'references': '参考稿顺序',
              'title': '标题', 'description': '说明', 'submit_label': '提交按钮文案',
              'submit_position': '提交按钮位置', 'start_label': '开始按钮文案', 'end': '结束方式',
              'durations_seconds': '阶段时长', 'main_briefs': '主任务材料', 'timing_briefs': '时机任务材料',
              'contact': '联系方式', 'consent': '知情说明', 'cap': '名额上限', 'suggestion': 'AI 建议',
              'display': '呈现方式', 'open_label': '展开按钮文案', 'label': '名称'}
    def walk(before, after, path):
        if before == after:
            return
        if isinstance(before, dict) and isinstance(after, dict):
            for key in sorted(set(before) | set(after)):
                walk(before.get(key), after.get(key), path + [key])
        else:
            result.append({'path': '.'.join(path), 'label': ' / '.join(NODES[k][0] if k in NODES else labels.get(k, k) for k in path),
                           'before': before, 'after': after, 'flow_change': path[0] in {'flow', 'durations_seconds'}})
    walk(previous, current, [])
    return result


def editor_schema():
    return {'defaults': default_flow(), 'positions': POSITIONS, 'ends': ENDS, 'show_conditions': SHOW,
            'recovery_paths': {key: value[0] for key, value in PATHS.items()},
            'recovery_clicks': {key: value[1] for key, value in PATHS.items()}, 'timed': sorted(TIMED)}
