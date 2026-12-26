"""Participant-level and round-level data. Blank means not applicable or not yet observed."""

import collections
import json
import statistics
from .pilot_protocol import BRANCH, POST, template1221, two_stage
from . import pilot_ratings, recruitment
from .storage import dumps, timestamp, digest
from .pilot_jobs import Jobs, ACTIVE


POST2 = [q['id'] for q in template1221()['post']]


def order_ok(m):
    first = (m.get('rounds') or [{}])[0]
    start, stop = first.get('shown'), first.get('advanced')
    if stop is None or m.get('group') == 'G2' and not m.get('choice'):
        return None
    if start is None or first.get('visible_seconds', 0) < first['required_seconds']:
        return False
    exposed, selected = m.get('exposed'), m.get('choice', {}).get('selected')
    if m['group'] == 'G0':
        return exposed is None and selected is None
    if exposed is None or selected is None:
        return False
    return exposed <= selected <= start if m['group'] == 'G1' else stop <= exposed <= selected


def quality(s):
    m = s['main']
    rounds = m.get('rounds', [])
    flags = []
    if s['phase'] != 'done':
        flags.append(s['phase'])
    if s.get('recovery_count'):
        flags.append('recovered')
    if s.get('restart_from'):
        flags.append('restart')
    if any(r.get('rejected') for r in rounds):
        flags.append('content_revision')
    if any(r.get('attempts', 0) > 1 for r in rounds):
        flags.append('retried')
    if any(r.get('unchanged') for r in rounds):
        flags.append('unchanged')
    if s['image']['status'] in ('failed', 'held', 'uncertain', 'held_failure', 'review'):
        flags.append(s['image']['status'])
    if s.get('two_stage'):
        if s['phase'] == 'done':
            if (len(m.get('pre', {})) != 5 or len(m.get('answers', {})) != 11
                    or len(m.get('I0', [])) != 3 or not m.get('H1')):
                flags.append('missing_answers')
            if len(rounds) != 2 or any(not (r.get('prompt') and r.get('file') and r.get('shown')) for r in rounds):
                flags.append('missing_stage')
            if not order_ok(m):
                flags.append('advice_order')
            if bool(m.get('choice')) != (m.get('group') != 'G0'):
                flags.append('advice_count')
        return flags
    if s['phase'] == 'done':
        if (
            len(m.get('pre', {})) != 6
            or len(m.get('answers', {})) != 14
            or len(m.get('I0', [])) != 3
            or not m.get('H0')
        ):
            flags.append('missing_answers')
        if len(rounds) != 3 or any(
            not (r.get('prompt') and r.get('file') and r.get('shown')) for r in rounds
        ):
            flags.append('missing_round')
        expected = BRANCH.get(m.get('group'))
        if expected != m.get('choice', {}).get('round') or bool(expected) != bool(m.get('exposed')):
            flags.append('advice_count')
        if (
            rounds
            and expected
            and not (
                m.get('exposed', 0) < rounds[0].get('shown', 0)
                if expected == 1
                else m.get('exposed', 0) >= rounds[0].get('advanced', float('inf'))
            )
        ):
            flags.append('advice_order')
    return flags


def extra(s):
    m = s['main']
    return dict(
        two_stage=s.get('two_stage', False),
        round=m.get('round'),
        images=len(s['image']['rounds']),
        shown=sum('shown' in r for r in m.get('rounds', [])),
        S=m.get('choice', {}).get('S'),
        post_count=len(m.get('answers', {})),
        flags=quality(s),
    )


def overview(study, batch, people):
    db = study.store.db
    config = batch['protocol']
    jobs = [
        json.loads(row[0])
        for row in db.execute('SELECT meta FROM creative_jobs WHERE revision=?', (batch['id'],))
    ]
    gen = config['generation']
    times = [j['ended'] - j['created'] for j in jobs if j['status'] == 'done']
    groups = []
    for g, n in config['flow']['advice_round'].items():
        members = [p for p in people if p['group'] == g]
        groups.append(
            dict(
                group=g,
                advice=n,
                assigned=len(members),
                images=sum(p['images'] for p in members),
                choices=sum(bool(p['S']) for p in members),
                completed=sum(p['phase'] == 'done' for p in members),
            )
        )
    issues = []
    for person in people:
        if person['phase'] == 'generate' and person['image_status'] in ('uncertain', 'held', 'held_failure'):
            j = Jobs.entries(db, person['id'])[-1]
            issues.append(
                dict(
                    id=j['id'],
                    status=person['image_status'],
                    error=j.get('error'),
                    code=person['participant_code'],
                    round=j['round'],
                )
            )
    return dict(
        pilot=True,
        groups=groups,
        two_stage=two_stage(config),
        holds=[h for h in Jobs.holds(db) if h['scope'] == 'study'],
        completed=sum(p['phase'] == 'done' for p in people),
        cap=(recruitment.status(db,batch['id'],config)['cap'] if study.online_formal else config['cap']),
        model=gen['model'],
        demo=study.jobs.demo,
        local_live=study.local_live,
        enabled=study.jobs.enabled(),
        jobs=dict(collections.Counter(j['status'] for j in jobs)),
        waiting=sum(j['status'] in ACTIVE for j in jobs),
        issues=issues,
        cost=Jobs.total(db, batch['id']) / 100,
        budget=gen['budget_fen'] / 100,
        latency=round(statistics.mean(times), 1) if times else None,
    )


def wide(s, code):
    m = s['main']
    answers = m.get('answers', {})
    choice = m.get('choice', {})
    out = dict(
        ID=code,
        Group=m.get('group'),
        T={'G1': 0, 'G2': 1}.get(m.get('group')),
        Task=m['brief'],
        phase=s['phase'],
        enrolled_release=s.get('enrolled_release'),
        last_release=s.get('last_release'),
        seed=m.get('seed'),
        S=choice.get('S'),
        CT=choice.get('CT'),
        H0=m.get('H0'),
        flags='|'.join(quality(s)),
        pause_count=s.get('pause_count', 0),
        pause_seconds=s.get('pause_seconds', 0),
        recovery_count=s.get('recovery_count', 0),
        restart_from=s.get('restart_from'),
        restart_to=s.get('restart_to'),
    )
    if 'allocation' in m:
        out['allocation'] = m['allocation']
        out['environment'] = m.get('environment', 'formal')
        out['quota_serial'] = m.get('quota_serial',0)
        out['G1_limit'] = m.get('limits',{}).get('G1',20)
        out['G2_limit'] = m.get('limits',{}).get('G2',20)
        out['consented_utc'] = s['consented']
        out['finished_utc'] = timestamp(m['finished']) if m.get('finished') else None
    if 'test_group' in s:
        out['LocalTestSelection'] = s['test_group']
    out.update(m.get('pre', {}))
    two = s.get('two_stage')
    if two:
        out.pop('H0')
        first = (m.get('rounds') or [{}])[0]
        out.update(order=m.get('order'), order_ok=order_ok(m), X1_shown=first.get('shown'),
                   X1_required_seconds=first.get('required_seconds'),
                   X1_visible_seconds=first.get('visible_seconds') if 'shown' in first else None,
                   X1_completed=first.get('advanced'), advice_exposed=m.get('exposed'), selected=choice.get('selected'))
    ids = POST2 if two else [k for k, *_ in POST]
    out.update({k: answers.get(k) for k in ids})
    for scale in (('E', 'AF', 'OW') if two else ('E', 'AF', 'ME', 'OP', 'OW')):
        items = [answers.get(k) for k in ids if k.startswith(scale)]
        out[scale] = statistics.mean(items) if None not in items else None
    for i in range(1, 4):
        out['I0' + str(i)] = m.get('I0', [None] * 3)[i - 1]
        if two and i == 3:
            continue
        r = next((r for r in m.get('rounds', []) if r['round'] == i), {})
        for name, key in [('ET', 'edit_seconds'), ('H', 'prompt'), ('X', 'file'), ('same', 'unchanged')]:
            if not (two and i == 1 and name == 'same'):
                out[name + str(i)] = r.get(key)
    return out


def report(rows, scores=None, arms=BRANCH):
    data = [wide(json.loads(r['data']), r['participant_code']) for r in rows]
    if scores is not None:
        for rec, row in zip(data, rows):
            rec.update(scores.get(row['id'], pilot_ratings.means([])))
    groups = []
    for group in arms:
        members = [p for p in data if p['phase'] == 'done' and p['Group'] == group]
        means = {}
        for col in (('ET1','ET2','GA_self','GR_self','E','AF','OW','O','U','PI') if scores is not None
                    else ('ET1', 'ET2', 'ET3', 'GA_self', 'GR_self', 'E', 'AF', 'ME', 'OP', 'OW')):
            vals = [p[col] for p in members if p[col] is not None]
            means[col] = round(statistics.mean(vals), 3) if vals else None
        groups.append(dict(group=group, count=len(members), **means))
    return dict(
        pilot=True,
        total=len(data), two_stage=scores is not None,
        groups=groups,
        flags=dict(collections.Counter(f for p in data for f in p['flags'].split('|') if f)),
    )


def tables(archive, bundles, protocol, csv_bytes, variants=None):
    data = collections.defaultdict(list)
    cfg = protocol['protocol']
    two = two_stage(cfg)
    for row, b in bundles:
        s, m = b['responses'], b['responses']['main']
        enrolled = b['progress']['enrolled_release']
        cfg = (variants or {}).get(enrolled, protocol)['protocol']
        code = row['participant_code']
        base = dict(ID=code, Group=m.get('group'), Task=m['brief'], batch=protocol['batch_id'])
        w = wide(s, code)
        if two:
            w.update(pilot_ratings.means(b['ratings']))
        data['participants'].append({**base, **b['progress'], **m.get('pre', {}), **extra(s)})
        data['analysis_wide'].append(w)
        data['quality'].append(
            dict(ID=code, flags=w['flags'], paused=bool(s.get('pause')), generated=len(s['image']['rounds']))
        )
        for i, x in enumerate(m.get('I0', []), 1):
            data['intentions'].append(
                dict(**base, j=i, intention=x, **({'H1':m['H1']} if two else {'H0':m['H0']}), frozen=timestamp(m['frozen']))
            )
        if m.get('choice'):
            data['choices'].append(dict(**base, **m['choice'], advice=m['advice']))
        for r in m.get('rounds', []):
            num = r['round']
            record = dict(
                **base,
                **r,
                image_path=code + '/images/' + r['file'] if r.get('file') else None,
                wait_s=round(r['stored'] - r['submitted'], 3) if r.get('stored') else None
            )
            data['rounds'].append(record)
            exposed = m.get('choice', {}).get('round', 99) <= num
            data['analysis_long'].append(
                dict(
                    **record,
                    T=w['T'],
                    S=w['S'] if exposed else None,
                    CT=w['CT'] if m.get('choice', {}).get('round') == num else None,
                    AI_available=int(exposed),
                    GA_self=w['GA_self'],
                    GR_self=w['GR_self'],
                    flags=w['flags']
                )
            )
            if exposed or two and num == 2:
                data['content_sources'].append(
                    dict(
                        **base,
                        round=num,
                        **(dict(H1=m['H1'], before_advice=m['H1'] if m.get('choice') else None,
                                retained=None, coder=None, rule_version=None)
                           if two else dict(H0=m['H0'],before_advice=m['rounds'][m['choice']['round'] - 1]['previous'])),
                        A=m.get('advice'),
                        H=r.get('prompt'),
                        element=None,
                        source=None,
                        evidence=None
                    )
                )
        blind = digest(row['blind'] + 'goal')[:18]
        for i, x in enumerate(m.get('I0', []), 1):
            for num in (range(1,3) if two else range(4)):
                if w['H' + str(num)]:
                    data['goal_coding'].append(
                        dict(
                            case=blind,
                            j=i,
                            intention=x,
                            round=num,
                            H=w['H' + str(num)],
                            **(dict(status=None, C_partial=None) if two else {}),
                            J=None,
                            C=None,
                            evidence=None,
                            new_goal=None,
                            coder=None,
                            rule_version=None,
                        )
                    )
        data['coding_key'].append(dict(ID=code, case=blind))
        for j in b['generation']:
            data['generation'].append(
                dict(
                    **base,
                    **j,
                    actual_prompt=j['body']['input']['messages'][0]['content'][0]['text'],
                    elapsed_s=round(j['ended'] - j['created'], 3) if j.get('ended') else None
                )
            )
        for e in b['events']:
            data['events'].append(dict(**base, **e))
        for v in b['versions']:
            data['versions'].append(dict(**base, **v))
        for key in ('pre', 'post'):
            answers = m.get('pre' if key == 'pre' else 'answers', {})
            for q in cfg[key]:
                at = m.get('pre_at') if key == 'pre' else m.get('post_times', {}).get(str(q['page']))
                data['questionnaires'].append(
                    dict(**base, enrolled_release=enrolled, block=key, **q,
                         value=answers.get(q['id']), submitted=timestamp(at))
                )
    headers = {
        'choices': 'ID Group Task round S CT selected exposed loaded_text advice',
        'rounds': 'ID Group Task round prompt file shown',
        'analysis_long': 'ID Group T Task round prompt file edit_seconds',
        'intentions': 'ID j intention H0 frozen',
        'goal_coding': 'case j intention round H J C evidence new_goal coder rule_version',
        'content_sources': 'ID Group Task round H0 before_advice A H element source evidence',
        'generation': 'ID Group Task round id status model seed actual_prompt',
        'versions': 'ID at type contents',
    }
    if two:
        headers.update(intentions='ID j intention H1 frozen',
                       content_sources='ID Group Task round H1 before_advice A H element source evidence retained coder rule_version',
                       choices='ID Group Task stage round order S CT selected exposed loaded_text advice')
        pilot_ratings.tables(archive,bundles,protocol,csv_bytes)
    for name in sorted(set(data) | set(headers)):
        values = data[name]
        cols = list(dict.fromkeys(k for item in values for k in item)) or headers[name].split()
        archive.writestr(name + '.csv', csv_bytes(cols, values))
    if two:
        dictionary = """预测试阶段一 · 两阶段主图创作
按 ID 关联，Group 为 G0、G1、G2。G0 不提供 AI 建议，T 留空。G1=0 先选起点，G2=1 先看图。主比较 G2−G1。LocalTestSelection 为 random 或指定组，指定调试不作随机推断。
enrolled_release 对应登记时的冻结材料，见 protocols/ 下同名 JSON。questionnaires 逐人保留原题。X1_required_seconds 为该次首图要求的有效查看时长。请区分新旧题项与查看时长。
I01–I03 是初始意图，H1 与 H2 是两次提交。X1 和 X2 在编号/images。ET1 含三条意图与第一份提示词，ET2 为编辑页有效秒数，扣除暂停和已记录后台时间。same2=相对载入的起点没有改写。
order 为 no_advice / advice_first / image_first。X1_shown 为首图首次可见，X1_completed 为看图完成，X1_visible_seconds 为有效查看秒数，advice_exposed 为建议可见，selected 为选择提交，order_ok 核查顺序。可见回执不能证明注视。
choices.stage=1 是作选择时所在阶段，round=2 是起点作用的编辑阶段。S=own/ai/blank，CT=建议展示至选择的有效秒数。analysis_long.AI_available 表示撰写该提示词时已收到建议。
submitted/stored/loaded/shown/advanced 为提交、落盘、加载、可见和进入下一步。时间为 UTC ISO 或 Unix 秒；时长为秒。generation 每次尝试一行。simulation 区分模拟和真实，reserved_fen 是估算占用。表格中的公式起始文字增加单引号，完整原文见 responses.json。
questionnaires 对应前测5项与后测11项，E、AF、OW 各自三项取均值。GA_self 和 GR_self 为自评。未答、未发生与不适用留空。
goal_coding 是按 case 盲编的空表，通过 coding_key 对照。按三条意图分别对 H1 和 H2 评 J（0至1）。C 只在 H2 编码，明确调整或替换为1，其余为0，漏码待补。目标实现=三项 (1-C)×max(0,J2-J1) 的均值，重构=三项 C 的均值，缺码不补0。另可记录新增目标和证据。
content_sources 按要素比对 H1、A、H2，标记人独有、AI 独有、共享、重组和新增，另记是否沿用。G0 未展示 A，不能解释为采纳。quality 保留原始样本及核查标记。
x2_ratings、x2_means 和 x2_scales.json 为 X2 盲评明细、均分与量表。专家先评 O 三题后评 U，另一批消费者评 PI。各题先在评审内求均，再按作品求评审均值。未评价留空。"""
        if cfg['flow'].get('allocation'):
            dictionary = ('正式实验 · 两阶段主图创作\n'
                          '按领号顺序分配 ID。G1=0 先选起点，G2=1 先看图。recruitment.json 记录初始名额、历次调整与导出时的上限。environment 区分 formal 真实与 rehearsal 模拟。quota_serial 为领号时的调整序号，0 表示初始名额。\n'
                          'allocation 为 random 时等概率分配，remaining 表示另一组已满。退出和未完成记录保留名额。\n'
                          'consented_utc、finished_utc 为登记与完成时间，时间差包含暂停及生图等待。\n'
                          + dictionary.split('\n', 2)[2].replace('no_advice / ', '').replace('G0 未展示 A，不能解释为采纳。', ''))
        archive.writestr('dictionary.txt', dictionary.encode('utf-8-sig'))
        return
    archive.writestr(
        'dictionary.txt',
        """阶段一 · 三轮文生图
按 ID 关联，Group 为 G0、G1、G2。T 仅用于 G1=0、G2=1，G0 留空。主比较 G2−G1，另各自与 G0 比较。
原始文字以个人目录 responses.json 为准。表格中以公式符号开头的文字增加单引号。时间为 UTC ISO 或 Unix 秒，时长为秒。缺失和不适用留空。
I01–I03 为三条初始意图，H0 为确认初稿。H1–H3 为三次提交，X1–X3 文件位于编号/images。S 为主动起点，CT 从建议展示至选择。ET 为编辑页经过时间扣除暂停和已记录的后台时间，包含页面内思考。same 为相对载入文本未修改。
submitted、stored、loaded、shown、advanced 依次为提交、文件落盘、浏览器加载、前台可见、继续。图片回执由客户端上报，不保证视线注视。
generation 每次提交尝试一行，reserved_fen 为估算占用分，非实际账单。simulation 标识模拟。held 仅恢复查询或下载，uncertain 须核对是否受理。
问卷包含全部预设题目与已提交答案，未提交的页内草稿另见 responses.work。E、AF、ME、OP、OW 在各自题目完整时取均值。GA_self 与 GR_self 是自评。
goal_coding 为独立待编码表，另存 coding_key 对照表。J 在 0 至 1，C 为相对原始意图是否明确重构，H0 不填 C。按三项意图平均 (1-Cjr)×max(0,Jjr-Jj0) 得到目标实现，平均 Cjr 得到目标重构。主分析取第 2 轮。缺码不补 0。
content_sources 仅包含建议已展示的轮次，逐语义要素另行编码。比对 H0、建议前稿与 A，区分人独有、AI 独有、共享、重组和新增内容。G2 第一轮既有要素不能归因于建议。
quality 标记未完成、暂停、恢复、重试、未修改及缺失等情况，保留原始样本。""".encode(
            'utf-8-sig'
        ),
    )
