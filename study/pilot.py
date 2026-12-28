"""Stage one. The role of the first displayed image is enforced here, not by UI routing."""

import secrets
from .errors import StudyError
from .pilot_protocol import NAMES, two_stage, coffee_brand


def image_allowed(state):
    if not state.get('two_stage') or state['phase'] != 'advice':
        return True
    # Only the image-first branch has already completed its first view.
    main = state['main']
    return bool(state.get('retain_first') and main.get('order') == 'image_first'
                and main.get('rounds') and main['rounds'][0].get('advanced'))


def viewing_time(stage, now, active):
    # A missing confirmation (e.g. close, sleep or network outage) is not viewing time.
    previous = stage.pop('view_tick', None)
    if previous is not None and 0 <= now - previous <= 3.5:
        stage['visible_seconds'] = min(stage['required_seconds'],
            stage.get('visible_seconds', 0) + now - previous)
    if active:
        stage['view_tick'] = now


def suspend_view(state, now):
    m = state['main']
    if state.get('two_stage') and m.get('round') == 1 and state['phase'] == 'generate':
        viewing_time(m['rounds'][0], now, False)


def task(protocol, m):
    brief = next(t for t in protocol['main_briefs'] if t['id'] == m['brief'])
    return coffee_brand(brief) if two_stage(protocol) else brief


def questions(protocol, s):
    if s['phase'] == 'pre':
        return protocol['pre']
    return [q for q in protocol['post'] if q['page'] == s['main']['page']]


def elapsed(s, now):
    stop = s.get('pause', {}).get('since', now)
    hidden = s.get('hidden_seconds', 0) + max(0, stop - s.get('hidden_at', stop))
    return round(max(0, stop - s['entered'] - s.get('phase_pause_seconds', 0) - hidden), 3)


def view(study, result, s, protocol):
    m, phase = s['main'], s['phase']
    two = two_stage(protocol)
    result.update(two_stage=two, stages=protocol['flow']['rounds'], post_pages=3 if two else 4)
    result.update(pilot=True, demo=study.jobs.demo, round=m.get('round'), presentation={})
    if two and phase == 'initial':
        result.update(round=1, phase_name='第一阶段 · 创作任务')
    if two and phase == 'advice':
        result['phase_name'] = '第一阶段 · 选择编辑起点'
    if 'test_group' in s:
        result.update(local_live=study.local_live, requested_group=s['test_group'], test_group=m.get('group'))
    if phase not in NAMES or s.get('pause'):
        return result
    info = task(protocol, m)
    result.update(work=s['work'], elapsed=elapsed(s, result['now']), hidden='hidden_at' in s)
    if phase in ('pre', 'survey'):
        result.update(questions=questions(protocol, s), page=m.get('page', 0))
        if two and phase == 'survey':
            # Only change what participants read. Keep the frozen items and IDs for exports.
            result['questions'] = [dict(q, text=q['text'].replace('创作意图', '构思').replace('意图', '构思'))
                                   for q in result['questions']]
        if m.get('page') == 2:
            result['intentions'] = m['I0']
        if m.get('page') == result['post_pages']:
            result['final'] = m['rounds'][-1]['file']
        return result
    result.update(
        brief=study.public_brief(info),
        instructions=protocol['instructions'],
        buttons=protocol['flow']['submit'],
        initial_button=protocol['flow']['initial'],
        reminder=protocol['durations_seconds']['compose'],
        diagram=protocol['flow'].get('diagram'),
    )
    if phase == 'initial':
        if two:
            result['instructions'] = dict(result['instructions'],
                goals='你的初步构思是什么？',
                hint='请你用三个简短的词语或句子，记录你希望这张商品主图呈现的不完全相同，且可以同时成立的想法',
                draft='请你撰写生成图片的提示词初稿')
        return result
    n = m['round']
    result.update(
        intentions=m['I0'],
        initial=m['H1' if two else 'H0'],
        history=[
            {k: r[k] for k in ('round', 'prompt', 'file', 'job', 'loaded', 'shown') if k in r}
            for r in m['rounds']
            if 'prompt' in r and image_allowed(s)
        ],
    )
    if two and phase == 'generate' and n == 1:
        first = m['rounds'][0]
        result.update(view_seconds=first['required_seconds'], viewed=first.get('visible_seconds', 0))
    if s.get('retain_first') and n == 1:
        result['retain_first'] = True
        if phase == 'generate' and m.get('order') == 'advice_first' and m.get('choice'):
            result.update(locked_choice=m['choice']['S'], own=m['H1'], suggestion=info['advice'],
                          labels=protocol['flow']['choice_labels'])
    if phase == 'advice' or phase == 'compose' and m.get('choice', {}).get('round') == n:
        result.update(
            own=m['H1'] if two else m['rounds'][-1]['previous'],
            suggestion=info['advice'],
            exposed=bool(m.get('exposed')),
            labels=protocol['flow']['choice_labels'],
        )
    if phase == 'generate':
        if (study.local_live or study.online_formal) and s['image']['status'] == 'queued':
            result['service_hold'] = next((h['reason'] for h in study.jobs.holds(study.store.db)
                                           if h['scope'] == 'study'), None)
        result.update(
            status=s['image']['status'], advance=protocol['flow']['finish' if n == protocol['flow']['rounds'] else 'advance']
        )
    return result


def normalize(protocol, s, content, submit):
    if not isinstance(content, dict):
        raise StudyError('请核对输入内容。')

    def word(k, maximum):
        value = content.get(k, '')
        if not isinstance(value, str) or len(value) > maximum or submit and not value.strip():
            raise StudyError(f'请填写完整，每项最多 {maximum} 字。')
        return value

    if s['phase'] in ('pre', 'survey'):
        values = {}
        for q in questions(protocol, s):
            key = q['id']
            v = content.get(key)
            if v is None and not submit:
                continue
            if v not in q['options'] if 'options' in q else type(v) != int or not 1 <= v <= q['scale']:
                raise StudyError('请回答本页所有问题。')
            values[key] = v
        return values
    out = {'prompt': word('prompt', protocol['instructions']['prompt_limit'])}
    if s['phase'] == 'initial':
        out.update({k: word(k, protocol['instructions']['goal_limit']) for k in ('i1', 'i2', 'i3')})
        if submit and len({''.join(out[k].split()).casefold() for k in ('i1', 'i2', 'i3')}) != 3:
            raise StudyError('请填写三个不同的构思。' if two_stage(protocol) else '请填写三条不同的创作意图。')
    return out


def handle(study, db, row, s, protocol, body, now):
    pid, m, phase, op = row['id'], s['main'], s['phase'], body['op']
    info = task(protocol, m)
    two = two_stage(protocol)
    n = m.get('round', 1 if two and phase == 'initial' else 0)

    def require(ok, reason='当前步骤不能执行此操作。'):
        if not ok:
            raise StudyError(reason, 409)

    def event(kind, **data):
        study.store.event(db, pid, now, phase, kind, round=n, **data)

    def move(target, work=None):
        study.transition(db, pid, s, target, now)
        s.update(phase_pause_seconds=0, hidden_seconds=0, started=now)
        s.pop('hidden_at', None)
        if work is not None:
            s['work'] = work
            s['work_version'] = study.store.version(
                db, pid, now, target, 'editor_loaded', dict(round=m['round'], **work)
            )

    def edit(origin, text):
        m['rounds'][-1].update(origin=origin, start_text=text, editor_open=now)
        move('compose', dict(prompt=text))

    def begin(num, previous):
        m['round'] = num
        m['rounds'].append(dict(round=num, previous=previous, opened=now))
        if protocol['flow']['advice_round'][m['group']] == num:
            move('advice')
        else:
            edit('previous', previous)

    def second_stage():
        choice = m.get('choice', {})
        m['round'] = 2
        m['rounds'].append(dict(round=2, previous=m['H1'], opened=now))
        edit(choice.get('S', 'previous'), choice.get('loaded_text', m['H1']))

    def enqueue(r):
        r['attempts'] = r.get('attempts', 0) + 1
        r['job'] = study.jobs.enqueue(
            db, row, protocol['generation'], r['prompt'], m['seed'], n, r['attempts'], now
        )
        s['image'].update(status='queued', job=r['job'])
        event('generation_queued', job=r['job'], attempt=r['attempts'])

    if op in ('foreground', 'background'):
        if op == 'background' and 'hidden_at' not in s:
            suspend_view(s, now)
            s['hidden_at'] = now
            event('background')
        elif op == 'foreground' and 'hidden_at' in s:
            duration = max(0, now - s.pop('hidden_at'))
            s['hidden_seconds'] = s.get('hidden_seconds', 0) + duration
            event('foreground', hidden_seconds=duration)
        return
    if op == 'reference':
        ref = body.get('reference')
        require(
            phase in ('compose', 'advice', 'generate')
            and ref in ('task', 'intentions', 'initial', 'history', 'advice')
        )
        require(ref != 'advice' or m.get('choice', {}).get('round') == n)
        event('reference_opened', reference=ref)
        return
    if op in ('save', 'submit') and phase in ('initial', 'pre', 'compose', 'survey'):
        submit = op == 'submit'
        work = normalize(protocol, s, body.get('content'), submit)
        if body.get('edit_version') != s['edit_version'] and work != s['work']:
            raise StudyError('另一页面已保存新内容，请保留当前内容并刷新核对。', 409, 'stale_edit')
        if work != s['work'] or submit:
            s['work'] = work
            s['edit_version'] += 1
            s['work_version'] = study.store.version(
                db,
                pid,
                now,
                phase,
                'confirmed' if submit else 'autosave',
                dict(round=n, page=m.get('page'), work=work),
                parent=s.get('work_version'),
            )
            event(
                'confirmed' if submit else 'draft_saved', version=s['work_version'], seconds=elapsed(s, now)
            )
        if not submit:
            return
        if phase == 'pre':
            m.update(pre=work, pre_at=now)
            move('initial')
        elif phase == 'initial':
            requested = s.get('test_group', 'random')
            group = m.get('group') or (requested if requested != 'random' else study.draw(
                db, [row['revision'], 'pilot_T', m['brief']], list(protocol['flow']['advice_round'])
            ))
            m.update(
                I0=[work[k] for k in ('i1', 'i2', 'i3')],
                **{'H1' if two else 'H0': work['prompt']},
                group=group,
                seed=secrets.randbelow(2**31),
                frozen=now,
                initial_seconds=elapsed(s, now),
                rounds=[],
                answers={},
                post_times={},
            )
            event('initial_frozen', version=s['work_version'])
            if 'allocation' not in m:
                event('group_allocated', group=group, task=m['brief'],
                      **({'requested_group': requested} if 'test_group' in s else {}))
            if not two:
                begin(1, m['H0'])
                return
            m.update(round=1, order=protocol['flow']['order'][group])
            first = dict(round=1, origin='independent', opened=s['entered'], editor_open=s['entered'],
                         prompt=m['H1'], version=s['work_version'], submitted=now,
                         edit_seconds=m['initial_seconds'], required_seconds=protocol['flow']['first_view_seconds'],
                         visible_seconds=0)
            m['rounds'].append(first)
            enqueue(first)
            move('advice' if m['order'] == 'advice_first' else 'generate')
        elif phase == 'compose':
            r = m['rounds'][-1]
            r.update(
                prompt=work['prompt'],
                version=s['work_version'],
                submitted=now,
                edit_seconds=elapsed(s, now),
                unchanged=work['prompt'] == r['start_text'],
                same_as_previous=work['prompt'] == r['previous'],
            )
            enqueue(r)
            move('generate')
        else:
            m['answers'].update(work)
            m['post_times'][str(m['page'])] = now
            if m['page'] == (3 if two else 4):
                m.update(finished=now)
                move('done')
            else:
                m['page'] += 1
                move('survey')
        return
    if phase == 'advice':
        if op == 'exposed':
            require('hidden_at' not in s)
            if 'exposed' not in m:
                m.update(exposed=now, exposure_et=elapsed(s, now), advice=info['advice'])
                event('suggestion_exposed', task=info['id'])
        else:
            require(
                op == 'choose' and m.get('exposed') is not None and 'choice' not in m, '请先查看我的提示词和AI建议。'
            )
            key = body.get('choice')
            require(key in protocol['flow']['choices'])
            text = {'own': m['H1'] if two else m['rounds'][-1]['previous'], 'ai': info['advice'], 'blank': ''}[key]
            m['choice'] = dict(
                round=2 if two else n,
                **({'stage': 1, 'order': m['order']} if two else {}),
                S=key,
                CT=round(max(0, elapsed(s, now) - m['exposure_et']), 3),
                selected=now,
                exposed=m['exposed'],
                loaded_text=text,
            )
            event('starting_point', choice=key)
            if two:
                if m['order'] == 'advice_first':
                    move('generate')
                else:
                    require(m['order'] == 'image_first' and m['rounds'][0].get('advanced'))
                    second_stage()
            else:
                edit(key, text)
        return
    if phase == 'generate':
        r = m['rounds'][-1]
        require(body.get('job') == r['job'], '图片状态已变化，请刷新。')
        if op == 'revise':
            require(s['image']['status'] == 'review' and not s['image']['job'])
            if two and n == 1:
                # Preserve the baseline and original exposure. A moderated first
                # prompt cannot be rewritten after advice without contamination.
                raise StudyError('首图文字未通过审核。请退出本次测试后用新编号重新开始。', 409)
            r.setdefault('rejected', []).append(
                {
                    k: r.pop(k)
                    for k in (
                        'prompt',
                        'submitted',
                        'job',
                        'version',
                        'edit_seconds',
                        'unchanged',
                        'same_as_previous',
                    )
                }
            )
            event('content_revision', attempt=r['attempts'])
            move('compose', dict(prompt=r['rejected'][-1]['prompt']))
            return
        if op == 'retry':
            require(s['image']['status'] == 'failed' and not s['image']['job'])
            require(r['attempts'] < 4 + r.get('extra_tries', 0), '图片生成已多次失败，请联系研究人员。')
            enqueue(r)
            s['seq'] += 1
            return
        require(s['image']['status'] == 'done' and r.get('file'))
        if op in ('loaded', 'shown'):
            if op == 'shown':
                require('loaded' in r and 'hidden_at' not in s, '请在当前窗口查看图片。')
            if op not in r:
                r[op] = now
                event('image_' + op, job=r['job'])
            if two and n == 1 and op == 'shown':
                viewing_time(r, now, True)
        elif op == 'view_tick' and two and n == 1:
            require('shown' in r and type(body.get('visible')) is bool)
            viewing_time(r, now, body['visible'] and 'hidden_at' not in s)
        elif op == 'advance':
            require('shown' in r, '请先查看这一轮生成的图片。')
            if two and n == 1:
                require('hidden_at' not in s, '请在当前窗口查看图片。')
                viewing_time(r, now, False)
                require(r['visible_seconds'] >= r['required_seconds'], '请继续查看第一阶段图片。')
                event('first_view_completed', seconds=r['visible_seconds'])
            r['advanced'] = now
            event('round_advanced', job=r['job'])
            if two and n == 1:
                if m['order'] == 'image_first':
                    move('advice')
                else:
                    second_stage()
            elif n < protocol['flow']['rounds']:
                begin(n + 1, r['prompt'])
            else:
                m['page'] = 1
                move('survey')
        else:
            require(False)
        return
    require(False)
