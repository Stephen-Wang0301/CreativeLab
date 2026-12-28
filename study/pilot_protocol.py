"""Versioned protocols for the timing-only pilot, including legacy batches."""

import copy
import re
from .storage import dumps

MODELS = {'qwen-image-3.0': 18, 'qwen-image-3.0-pro': 25, 'wan2.6-t2i': 20}
BRANCH = {'G0': None, 'G1': 1, 'G2': 2}
NAMES = {
    'pre': '基本情况',
    'initial': '任务与提示词',
    'advice': '选择编辑起点',
    'compose': '编辑提示词',
    'generate': '生成与查看',
    'survey': '创作回顾',
}
PRE = [
    ('age', '你的年龄', ['18–24 岁', '25–34 岁', '35–44 岁', '45–54 岁', '55 岁及以上', '不便透露']),
    ('gender', '你的性别', ['女', '男', '其他', '不便透露']),
    (
        'ai',
        '近三个月，你使用生成式 AI 的频率如何？',
        ['从未使用', '每月不足一次', '每月几次', '每周几次', '几乎每天'],
    ),
    ('t2i', '此前，你用文字生成过多少次图片？', ['没有用过', '1–5 次', '6–20 次', '21–50 次', '50 次以上']),
    ('design', '你的平面或视觉设计经验如何？', ['没有经验', '自己尝试过', '系统学习过', '有相关工作经验']),
    ('commerce', '你对电商商品主图设计有多熟悉？', ['很陌生', '比较陌生', '一般', '比较熟悉', '很熟悉']),
]
POST = [
    ('E1', 1, 5, '我检查了提示词是否接近自己最初想表达的目标。'),
    ('E2', 1, 5, '我核查了提示词是否符合任务要求。'),
    ('E3', 1, 5, '我检查了文字是否清楚表达我想呈现的内容。'),
    ('AF1', 1, 7, '创作平台限制了我可采用的做法。'),
    ('AF2', 1, 7, '创作平台把我推向了我不愿采用的做法。'),
    ('AF3', 1, 7, '创作平台没有给我足够选择，让我按自己的意愿完成任务。'),
    ('GA_self', 2, 7, '在前两轮创作中，我找到了比初始提示词更能表达自己原有创作意图的提示词写法。'),
    ('GR_self', 2, 7, '在前两轮创作中，我改变了最初想要表达的部分或全部创作目标。'),
    ('ME1', 3, 9, '我为完成三轮提示词构思与修改投入的脑力。'),
    ('ME3', 3, 9, '整个任务消耗我心力的程度。'),
    ('OP1', 3, 7, '完成界面操作时，我感到很费事。'),
    ('OP3', 3, 7, '提示词整理、保存和提交给我带来了较大操作负担。'),
    ('OW2', 4, 7, '我对这幅最终作品有很强的归属感。'),
    ('OW3', 4, 7, '我对这幅最终作品有一种“它属于我”的感觉。'),
]


def template():
    return dict(
        schema='creative-3r-v1',
        label='阶段一 · 咖啡电商主图',
        title='数字创意实验',
        consent='本研究关注数字创作体验。你将填写基本情况，独立构思并写下初始提示词，连续完成三轮图片创作，最后回答有关创作体验的问题。平台会以匿名编号记录文字、操作时间、选择、图片与问卷。正式生图时，你提交的提示词将发送给外部图像服务，请勿填写个人信息。参与自愿，可暂停或退出。数据仅用于研究。',
        contact='如有疑问，请通过收到邀请的渠道联系研究人员，并提供你的匿名编号。',
        adult_only=True,
        cap=60,
        durations_seconds={'compose': 240},
        instructions={
            'goals': '你希望画面实现哪三个目标？',
            'hint': '请用自己的话写，每条说一点。尽量写出三个不同、可以同时成立的想法。',
            'draft': '写下完整的初始提示词',
            'edit': '请写下这轮完整的画面描述。也可以沿用当前文字。',
            'goal_limit': 160,
            'prompt_limit': 800,
        },
        main_briefs=[
            dict(
                id='coffee',
                title='拾早 · 中度烘焙咖啡豆',
                brief='请为「拾早」的一款中度烘焙咖啡豆设计一张方形电商主图。产品每袋 200 克，面向日常饮用咖啡的消费者。希望顾客浏览商品列表时，愿意点进来了解这款咖啡。\n\n请采用写实商品广告风格。画面呈现什么、突出什么，由你决定。',
                advice='午后的暖光穿过窗帘，落在浅木桌上。一袋米白色包装的咖啡豆立在画面右侧，左前方是一杯刚冲好的黑咖啡，杯沿泛着金色微光。背景柔和虚化，整体传达忙碌中享受片刻闲暇的感觉。',
            )
        ],
        pre=[dict(id=k, text=t, options=list(a)) for k, t, a in PRE],
        post=[dict(id=k, page=p, scale=n, text=t) for k, p, n, t in POST],
        flow={
            'rounds': 3,
            'advice_round': BRANCH.copy(),
            'choices': ['own', 'ai', 'blank'],
            'choice_labels': ['从我的提示词继续', '从AI建议继续', '从空白开始'],
            'submit': '本轮撰写完毕，提交生成',
            'initial': '确认初始提示词，进入第一轮',
            'advance': '继续下一轮',
            'finish': '进入后测',
        },
        generation={
            'model': next(iter(MODELS)),
            'size': '1280*1280',
            'n': 1,
            'prompt_extend': False,
            'watermark': False,
            'seed_policy': 'per_person',
            'budget_fen': 3600,
            'unit_fen': 18,
        },
    )


TWO = 'creative-2s-v1'
ORDER = dict(G0='no_advice', G1='advice_first', G2='image_first')


def two_stage(config):
    return isinstance(config, dict) and config.get('schema') == TWO


def coffee_brand(brief):
    """Use the current name on copies of the coffee material, including frozen local templates."""
    if brief.get('id') != 'coffee' or '一豆里' not in brief['title']:
        return brief
    return {**brief, **{k: brief[k].replace('一豆里', '拾豆里') for k in ('title', 'brief', 'advice')}}


def template1221():
    cfg = template()
    cfg.update(schema=TWO, label='阶段一 · 咖啡豆主图 · 两阶段',
               consent='本研究关注数字创作体验。你将填写基本情况，写下三条意图，分两个阶段创作两张图片，最后回顾创作体验。平台以匿名编号保存文字、操作时间、选择、图片与问卷。最终作品将由其他人独立评价。真实生图时，提示词将发送给外部图像服务，请勿填写个人信息。参与自愿，可暂停或退出。')
    cfg['instructions'].update(draft='写下第一阶段的完整提示词', edit='可以修改或沿用当前文字。确认后生成最终图片。')
    cfg['main_briefs'] = [dict(id='coffee', title='「拾豆里」咖啡豆',
        brief='请为「拾豆里」咖啡豆设计一张正方形的电商商品主图。这款咖啡豆每袋 200 克，面向日常饮用咖啡的消费者。商家希望这张图片能吸引顾客的注意，让他们对这款咖啡豆产生购买兴趣。\n\n请采用写实商品广告风格。画面呈现什么、如何呈现、突出什么，由你决定。',
        advice='方形电商主图，写实商品摄影。暖米色背景前，一袋墨绿色哑光咖啡豆包装立在画面右侧，袋面有细腻的金色咖啡枝叶图案。左前方放一只透明矮杯，深棕色咖啡表面覆着一层细密的金色泡沫，杯旁散放几颗油亮的咖啡豆。柔和的侧光勾出包装轮廓，浅色台面上留下自然的投影。画面左上方以醒目的深绿色粗体字写着「拾豆里咖啡豆」，下方用稍小的字体标注「醇香满杯」，并配有简洁的「200克」规格标签。')]
    cfg['pre'] = [q for q in cfg['pre'] if q['id'] != 'ai']
    cfg['post'] = [q for q in cfg['post'] if q['page'] < 3]
    statements = {
        'E1': '我检查了提示词，使它更接近自己最初想表达的目标。',
        'E2': '我核查了提示词，以确保它符合任务要求。',
        'E3': '我检查了提示词的表述，来确保它清楚地表达了我想呈现的内容。',
        'GA_self': '在第二阶段，我找到了比第一阶段更能实现最初创作意图的提示词写法。',
    }
    for q in cfg['post']:
        if q['id'] in statements:
            q['text'] = statements[q['id']]
    cfg['post'][-1]['text'] = '在第二阶段，我改变了最初想要表达的部分或全部创作目标。'
    cfg['post'].extend(dict(id='OW'+str(i), page=3, scale=7, text=t) for i,t in enumerate(
        ('这是我的作品。', '我对这幅最终作品有很强的归属感。', '我对这幅最终作品有一种“它属于我”的感觉。'), 1))
    cfg['flow'].update(rounds=2, advice_round=dict(G0=None, G1=1, G2=1),
        order=ORDER.copy(), retain_first=True, first_view_seconds=20, diagram='placement1221.png',
        choice_labels=['从我的提示词继续', '从AI建议继续', '从空白开始'],
        initial='提交并生成第一阶段图片', submit='提交并生成最终图片', advance='继续', finish='进入创作回顾')
    return cfg


def is_pilot(config):
    return isinstance(config, dict) and config.get('schema') in ('creative-3r-v1', TWO)


def formal_template():
    """First independent two-arm cohort, using the frozen 0.4.3 creative materials."""
    cfg = template1221()
    cfg.update(cap=40, label='正式实验 · 咖啡豆主图 · 首批')
    cfg['flow'].update(advice_round={'G1': 1, 'G2': 1},
                       order={g: ORDER[g] for g in ('G1', 'G2')},
                       allocation={'at': 'enrollment', 'rule': 'equal_until_full',
                                   'limits': {'G1': 20, 'G2': 20}})
    return cfg


def validate_pilot(config, draft=False, *, formal=False):
    two = two_stage(config)
    base = formal_template() if formal else template1221() if two else template()

    def check(ok, reason):
        if not ok:
            raise ValueError(reason)

    def keys(o, spec):
        check(isinstance(o, dict) and set(o) == set(spec), '请核对当前版本的流程、材料和问卷字段。')

    def words(x, n=2000):
        check(isinstance(x, str) and (draft or x.strip()) and len(x) <= n, f'请填写文字，最多 {n} 字。')

    def number(x, a, b):
        check(type(x) is int and a <= x <= b, f'数值须为 {a} 至 {b} 的整数。')

    keys(config, base)
    if formal:
        # Existing formal databases can still contain the original coffee brand.
        original = copy.deepcopy(base)
        for field in ('title', 'brief', 'advice'):
            original['main_briefs'][0][field] = original['main_briefs'][0][field].replace('拾豆里', '一豆里')
        check(two and dumps(config) in (dumps(base), dumps(original)), '请核对首批正式实验的冻结设置。')
    for key in ('label', 'title', 'consent', 'contact'):
        words(config[key], 3000 if key == 'consent' else 300)
    check(config['adult_only'] is True, '本次预测试仅限成年人。')
    number(config['cap'], 1, 10000)
    keys(config['durations_seconds'], ['compose'])
    number(config['durations_seconds']['compose'], 0, 3600)
    inst = config['instructions']
    keys(inst, base['instructions'])
    for key in ('goals', 'hint', 'draft', 'edit'):
        words(inst[key], 300)
    number(inst['goal_limit'], 10, 200)
    number(inst['prompt_limit'], 100, 800)
    f, gen = config['flow'], config['generation']
    if two and 'retain_first' not in f:
        # Published 0.3 batches kept the two displays separate.
        base['flow'].pop('retain_first')
    elif two:
        check(f['retain_first'] is True, '请保留第一阶段已有的图片和提示词。')
    keys(f, base['flow'])
    keys(gen, base['generation'])
    for obj, spec, fixed in [
        (f, base['flow'], ('rounds', 'advice_round', 'choices')),
        (gen, base['generation'], ('n', 'prompt_extend', 'seed_policy', 'watermark')),
    ]:
        for k in fixed:
            check(
                obj[k] == spec[k] and type(obj[k]) is type(spec[k]),
                '请保持分组、图片数量、原文提交和固定种子规则。',
            )
    check(all(type(f['advice_round'][k]) == type(v) for k, v in base['flow']['advice_round'].items()), '分组时点无效。')
    if two:
        check(f['order'] == base['flow']['order'] and f['diagram'] == base['flow']['diagram'], '请核对呈现顺序和图例。')
        # Previously frozen material and existing previews use a 30-second window.
        check(type(f['first_view_seconds']) is int and f['first_view_seconds'] in (20, 30),
              '首图查看时间应为 20 秒，历史方案可保留 30 秒。')
    for k in ('submit', 'initial', 'advance', 'finish'):
        words(f[k], 60)
    labels = f['choice_labels']
    check(isinstance(labels, list) and len(labels) == 3, '请设置三个起点。')
    for s in labels:
        words(s, 35)
    check(draft or len(set(x.strip() for x in labels)) == 3, '三个起点的文字须不同。')
    check(
        gen['model'] in list(MODELS) and gen['size'] in ('1024*1024', '1280*1280'),
        '请选择可用的模型与方图尺寸。',
    )
    number(gen['unit_fen'], 1, 10000)
    number(gen['budget_fen'], 1, 10000000)
    check(
        draft or gen['unit_fen'] * f['rounds'] * config['cap'] <= gen['budget_fen'],
        '预算需覆盖每人全部图片，请核对名额和预算。',
    )
    tasks = config['main_briefs']
    check(isinstance(tasks, list) and 1 <= len(tasks) <= 20, '请设置 1 至 20 个任务。')
    ids = set()
    for task in tasks:
        keys(task, base['main_briefs'][0])
        ident = task['id']
        check(
            isinstance(ident, str) and re.fullmatch('[a-z][a-z0-9-]{0,39}', ident) and ident not in ids,
            '请为各任务设置不同的英文编号。',
        )
        ids.add(ident)
        for k in ('title', 'brief', 'advice'):
            words(task[k], {'title': 100, 'brief': 1500, 'advice': inst['prompt_limit']}[k])
    for k in ('pre', 'post'):
        items = config[k]
        spec = {q['id']: q for q in base[k]}
        check(isinstance(items, list) and len(items) == len(spec), '请保留前测 5 题与后测 11 题。' if two else '请保留前测 6 题与后测 14 题。')
        for q in items:
            keys(q, base[k][0])
            check(isinstance(q['id'], str) and q['id'] in spec, '问卷编号有误或重复。')
            ref = spec.pop(q['id'])
            words(q['text'], 400)
            if k == 'pre':
                opts = q['options']
                check(isinstance(opts, list) and 2 <= len(opts) <= 15, '每道前测请设置 2 至 15 个选项。')
                for s in opts:
                    words(s, 70)
                check(draft or len(set(opts)) == len(opts), '同一题的选项须不同。')
            else:
                check(
                    all(type(q[t]) is int and q[t] == ref[t] for t in ('page', 'scale')),
                    '请核对后测题块和量尺。',
                )
    check(len(dumps(config).encode()) <= 150000, '方案超过 150 KB。')
    return copy.deepcopy(config)


def inspect(config, previous, *, formal=False):
    try:
        validate_pilot(config, formal=formal)
    except ValueError as e:
        return dict(valid=False, errors=[str(e)], warnings=[], graph=None, changes=[])
    changes = [k for k, v in config.items() if not previous or v != previous.get(k)]
    return dict(valid=True, errors=[], warnings=[], graph=config['flow'], changes=changes)
