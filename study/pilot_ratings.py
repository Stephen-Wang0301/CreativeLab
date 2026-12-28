"""Local, invitation-only X2 ratings for the two-stage coffee pilot."""

import collections
import json
from pathlib import Path
import re
import secrets
import statistics

from flask import Response, jsonify, request, send_from_directory

from .errors import StudyError
from .pilot_jobs import SAFE
from .pilot_protocol import two_stage, coffee_brand
from .pilot_provider import illustration
from .storage import dumps, timestamp


PRICE = '39.90 元'
QUESTIONS = {
    'expert': (
        ('O1', '与常见的咖啡类商品主图相比，这幅作品的视觉构思给人耳目一新的感觉。'),
        ('O2', '这幅作品对咖啡产品的呈现具有独特的创意构思。'),
        ('O3', '这幅作品所采用的视觉表达方式，在同类商品主图中比较少见。'),
        ('U1', '这幅作品适合作为任务书中所描述的咖啡豆商品的电商主图。'),
    ),
    'consumer': (
        ('PI1', '我愿意购买这款咖啡豆。'),
        ('PI2', '如果近期需要购买咖啡豆，我很可能会选择这款产品。'),
        ('PI3', '我有购买这款咖啡豆的意向。'),
    ),
}
SCALE = {'expert': 9, 'consumer': 7}
TASKS = {'x2_' + role: role for role in QUESTIONS}


def _product(brief):
    return coffee_brand(brief)['title'] + ' · 200 克'


def _values(role, score):
    if role == 'expert':
        return dict(O=statistics.mean(score[key] for key in ('O1', 'O2', 'O3')), U=score['U1'])
    return dict(PI=statistics.mean(score[key] for key in ('PI1', 'PI2', 'PI3')))


def means(ratings):
    """One vote per reviewer for each applicable measure. Unobserved means stay missing."""
    values = collections.defaultdict(list)
    for rating in ratings:
        if rating['task'] in TASKS:
            for key, value in _values(TASKS[rating['task']], rating['score']).items():
                values[key].append(value)
    return dict(n_expert=len(values['O']), n_consumer=len(values['PI']),
                **{k: statistics.mean(values[k]) if values[k] else None for k in ('O', 'U', 'PI')})


def by_participant(db, revision):
    ratings = collections.defaultdict(list)
    for row in db.execute(
        """SELECT r.participant, r.task, r.score FROM ratings r
           JOIN participants p ON p.id=r.participant
           WHERE p.revision=? AND r.task IN ('x2_expert', 'x2_consumer')""",
        (revision,),
    ):
        ratings[row['participant']].append(dict(task=row['task'], score=json.loads(row['score'])))
    return {pid: means(items) for pid, items in ratings.items()}


def _final(state):
    rounds = state['main'].get('rounds', [])
    if state['phase'] == 'done' and len(rounds) >= 2:
        name = rounds[1].get('file')
        if isinstance(name, str) and name.startswith('x2-') and SAFE.fullmatch(name):
            return name


def tables(archive, bundles, protocol, csv_bytes):
    """Use the same frozen export snapshot as the personal JSON, including single-person ZIPs."""
    if not two_stage(protocol['protocol']):
        return
    details, summary = [], []
    for row, bundle in bundles:
        state = bundle['responses']
        filename = _final(state)
        if not filename:
            continue
        base = dict(ID=row['participant_code'], Group=state['main'].get('group'),
                    batch=protocol['batch_id'], X2=filename)
        summary.append({**base, **means(bundle['ratings'])})
        for rating in bundle['ratings']:
            role = TASKS.get(rating['task'])
            if role:
                score = rating['score']
                details.append(dict(**base, rater=rating['rater'], role=role, at=rating['at'],
                                    **score, **_values(role, score)))
    fields = 'ID Group batch X2 rater role position at O1 O2 O3 U1 PI1 PI2 PI3 O U PI'.split()
    archive.writestr('x2_ratings.csv', csv_bytes(fields, details))
    archive.writestr('x2_means.csv', csv_bytes('ID Group batch X2 n_expert n_consumer O U PI'.split(), summary))
    archive.writestr('x2_scales.json', dumps(dict(
        product=_product(protocol['protocol']['main_briefs'][0]), consumer_price=PRICE, scale_max=SCALE, anchors=['非常不同意', '非常同意'],
        items={role: dict(items) for role, items in QUESTIONS.items()},
        scoring='O 为 O1–O3 均值，U 为 U1，PI 为 PI1–PI3 均值。先按评审计算，再在作品内分指标取均值。',
        position='本评审看到该作品的顺序，从 1 开始。at 为提交时间，采用 UTC。'
    ), pretty=True))


def _batch(db, revision):
    if type(revision) is not int or not 0 < revision < 2**63:
        raise StudyError('请选择要评审的内容版本。')
    row = db.execute("SELECT protocol FROM revisions WHERE id=?", (revision,)).fetchone()
    if row:
        config = json.loads(row['protocol'])
        if two_stage(config):
            return config
    raise StudyError('请选择两阶段咖啡实验的已发布版本。', 404)


def _works(store, revision):
    """The assignment inventory is independent of enrollment and ongoing participants."""
    rows = store.db.execute("SELECT * FROM participants WHERE revision=? ORDER BY participant_no",
                            (revision,))
    for row in rows:
        state = json.loads(row['data'])
        if state['phase'] != 'done':
            continue
        filename = _final(state)
        path = store.participant_path(row) / 'images' / filename if filename else None
        available = bool(path and path.is_file() and not path.is_symlink())
        yield row, filename, available


def _has_links(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='x2_reviewers'").fetchone()


def dashboard(study, revision):
    """Logged-in analysis view. Review links are never added to participant exports."""
    store = study.store
    with store.lock:
        db = store.db
        _batch(db, revision)
        scores = by_participant(db, revision)
        empty = means([])
        works = [dict(ID=row['participant_code'], available=ready, **scores.get(row['id'], empty))
                 for row, _, ready in _works(store, revision)]
        enabled = getattr(study, 'x2_ratings_local', False)
        links = []
        if enabled and _has_links(db):
            for r in db.execute('SELECT * FROM x2_reviewers WHERE revision=? ORDER BY rowid DESC', (revision,)):
                total = len(json.loads(r['plan']))
                links.append(dict(rater=r['rater'], role=r['role'], created=timestamp(r['created']),
                                  completed=r['completed'], total=total, key=r['invite']))
        return dict(revision=revision, enabled=enabled, links=links, works=works,
                    eligible=sum(w['available'] for w in works))


def _create(study, revision, role):
    if not isinstance(role, str) or role not in QUESTIONS:
        raise StudyError('请选择专家或消费者。')
    with study.store.transaction() as db:
        _batch(db, revision)
        plan = [(row['id'], name) for row, name, ready in _works(study.store, revision) if ready]
        if not plan:
            raise StudyError('该版本还没有可评审的已完成作品。', 409)
        secrets.SystemRandom().shuffle(plan)
        # The invitation is a bearer credential. It stays in the private database. The
        # public image ticket is independent and is replaced at every committed step.
        db.execute("""CREATE TABLE IF NOT EXISTS x2_reviewers (
                     rater TEXT PRIMARY KEY, revision INTEGER NOT NULL REFERENCES revisions(id),
                     role TEXT NOT NULL CHECK(role IN ('expert','consumer')), created REAL NOT NULL,
                     invite TEXT UNIQUE NOT NULL, plan TEXT NOT NULL,
                     completed INTEGER NOT NULL DEFAULT 0, ticket TEXT UNIQUE)""")
        db.execute("""INSERT INTO x2_reviewers(rater,revision,role,created,invite,plan,ticket)
                      VALUES(?,?,?,?,?,?,?)""",
                   ('R-' + secrets.token_hex(6).upper(), revision, role, study.clock(),
                    secrets.token_urlsafe(32), dumps(plan), secrets.token_urlsafe(24)))


def _lookup(db, key, *, image=False):
    if isinstance(key, str) and re.fullmatch('[a-zA-Z0-9_-]{32,43}', key) and _has_links(db):
        column = 'ticket' if image else 'invite'
        row = db.execute(f'SELECT * FROM x2_reviewers WHERE {column}=?', (key,)).fetchone()
        if row:
            return row
    raise StudyError('请使用研究人员提供的完整评审链接。', 404)


def _current(store, link, *, check_image=True):
    plan = json.loads(link['plan'])
    if link['completed'] >= len(plan):
        raise StudyError('已完成全部评价。', 409)
    pid, filename = plan[link['completed']]
    row = store.db.execute("SELECT * FROM participants WHERE id=? AND revision=?",
                           (pid, link['revision'])).fetchone()
    if row and _final(json.loads(row['data'])) == filename:
        path = store.participant_path(row) / 'images' / filename
        if not check_image or path.is_file() and not path.is_symlink():
            return row, path
    raise StudyError('图片暂时不可用，请联系研究人员。', 409)


def _view(store, key):
    with store.lock:
        link = _lookup(store.db, key)
        role = link['role']
        total = len(json.loads(link['plan']))
        result = dict(completed=link['completed'], total=total)
        if link['completed'] == total:
            return result
        config = _batch(store.db, link['revision'])
        person, _ = _current(store, link, check_image=False)
        task = json.loads(person['data'])['main']['brief']
        brief = coffee_brand(next(item for item in config['main_briefs'] if item['id'] == task))
        if role == 'expert':
            result['brief'] = brief['brief']
        else:
            result['price'] = PRICE
        return dict(**result, product=_product(brief), ticket=link['ticket'],
                    questions=QUESTIONS[role], scale=SCALE[role])


def _submit(study, body):
    store = study.store
    with store.transaction() as db:
        link = _lookup(db, body.get('key'))
        if not link['ticket'] or body.get('ticket') != link['ticket']:
            raise StudyError('这幅作品的评价已提交，请刷新查看进度。', 409)
        role, scores = link['role'], body.get('scores')
        if (set(body) != {'key', 'ticket', 'scores'} or not isinstance(scores, dict)
                or scores.keys() != dict(QUESTIONS[role]).keys()
                or any(type(v) is not int or not 1 <= v <= SCALE[role] for v in scores.values())):
            raise StudyError('请按页面量表逐题选择分数。')
        _batch(db, link['revision'])
        person, _ = _current(store, link)
        done = link['completed'] + 1
        ticket = secrets.token_urlsafe(24) if done < len(json.loads(link['plan'])) else None
        db.execute('INSERT INTO ratings VALUES(?,?,?,?,?,?)',
                   (person['id'], 'x2_' + role, link['rater'], study.clock(),
                    dumps(dict(position=done, **scores)), ''))
        db.execute('UPDATE x2_reviewers SET completed=?,ticket=? WHERE rater=?', (done, ticket, link['rater']))
        db.execute('UPDATE participants SET serial=serial+1 WHERE id=?', (person['id'],))
    store.sync(person['id'])
    return _view(store, body['key'])


def _blind_image(ext, raw):
    """Keep encoded pixels but drop provider metadata, text, EXIF and embedded previews."""
    if ext == '.svg' and raw == illustration(2):
        return raw, 'image/svg+xml'
    if ext == '.png' and raw.startswith(b'\x89PNG\r\n\x1a\n'):
        data = bytearray(raw[:8])
        pos = 8
        while pos + 12 <= len(raw):
            kind = raw[pos + 4:pos + 8]
            end = pos + 12 + int.from_bytes(raw[pos:pos + 4], 'big')
            if end > len(raw):
                break
            if kind in (b'IHDR', b'PLTE', b'IDAT', b'IEND', b'tRNS', b'sRGB', b'gAMA', b'cHRM'):
                data.extend(raw[pos:end])
            if kind == b'IEND':
                return bytes(data), 'image/png'
            pos = end
    if ext == '.webp' and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        data = bytearray(b'WEBP')
        pos = 12
        while pos + 8 <= len(raw):
            kind = raw[pos:pos + 4]
            length = int.from_bytes(raw[pos + 4:pos + 8], 'little')
            end = pos + 8 + length + (length % 2)
            if end > len(raw):
                break
            if kind == b'VP8X' and length == 10:
                data.extend(raw[pos:pos + 8])
                data.append(raw[pos + 8] & ~0x2C)
                data.extend(raw[pos + 9:end])
            elif kind in (b'VP8 ', b'VP8L', b'ALPH'):
                data.extend(raw[pos:end])
            pos = end
        if pos == len(raw):
            return b'RIFF' + len(data).to_bytes(4, 'little') + data, 'image/webp'
    if ext == '.jpg' and raw.startswith(b'\xff\xd8'):
        data = bytearray(raw[:2])
        pos = 2
        while pos + 1 < len(raw) and raw[pos] == 0xff:
            tag = raw[pos + 1]
            if tag == 0xd9:
                return bytes(data) + b'\xff\xd9', 'image/jpeg'
            if tag == 0xff:
                pos += 1
                continue
            size = int.from_bytes(raw[pos + 2:pos + 4], 'big')
            end = pos + 2 + size
            if size < 2 or end > len(raw):
                break
            if tag == 0xda:  # Start of scan. Skip stuffed bytes and restart markers.
                marker = re.compile(rb'\xff[^\x00\xd0-\xd7]').search(raw, end)
                if not marker:
                    break
                end = marker.start()
            if not 0xe0 <= tag <= 0xef and tag != 0xfe:
                data.extend(raw[pos:end])
            pos = end
    raise StudyError('这张图片暂时无法显示，请联系研究人员。', 409)


PAGE = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>商品主图评价</title>
<link rel="stylesheet" href="/assets/style.css">
<link rel="stylesheet" href="/assets/pilot.css">
<link rel="stylesheet" href="/rate/pilot_ratings.css">
<script defer src="/assets/common.js"></script>
<script defer src="/rate/pilot_ratings.js"></script>
</head><body>
<main id="x2-survey" class="participant-shell stack">
<div id="message" class="notice" role="status" hidden></div>
<div id="x2-content" class="stack"><p>正在读取评价进度…</p></div>
</main></body></html>"""


def install(public, admin, study, network, same_origin_json):
    """Share the host apps' local-only scope, admin authentication, CSP and JSON checks."""
    online = study.online_pilot and network.get('online_mode') in ('sim', 'live', 'formal', 'rehearsal')
    study.x2_ratings_local = (online or network.get('access') == 'local') and not network.get('api_lab')
    if not study.x2_ratings_local:
        return
    store = study.store

    def local():
        if online and request.is_secure and request.remote_addr == '127.0.0.1':
            return
        if request.remote_addr != '127.0.0.1' or request.host.partition(':')[0] not in ('127.0.0.1', 'localhost'):
            raise StudyError('评审仅限本机访问。', 404)

    @admin.post('/research/api/formal/x2-ratings' if study.online_formal else '/research/api/pilot/x2-ratings')
    def x2_manage():
        local()
        body = same_origin_json()
        with store.lock:
            if set(body) == {'revision', 'role'}:
                _create(study, body['revision'], body['role'])
            elif set(body) != {'revision'}:
                raise StudyError('请选择要评审的内容版本。')
            return jsonify(dashboard(study, body['revision']))

    @public.get('/rate/')
    def x2_page():
        local()
        return Response(PAGE, mimetype='text/html')

    @public.get('/rate/<name>')
    def x2_assets(name):
        local()
        if name not in ('pilot_ratings.css', 'pilot_ratings.js'):
            raise StudyError('找不到此资源。', 404)
        return send_from_directory(Path(__file__).with_name('web'), name)

    @public.post('/rate/api/state')
    def x2_state():
        local()
        return jsonify(_view(store, same_origin_json().get('key')))

    @public.post('/rate/api/submit')
    def x2_submit():
        local()
        return jsonify(_submit(study, same_origin_json()))

    @public.get('/rate/product/<ticket>')
    def x2_product(ticket):
        local()
        with store.lock:
            link = _lookup(store.db, ticket, image=True)
            _batch(store.db, link['revision'])
            _, path = _current(store, link)
        try:
            image, mime = _blind_image(path.suffix, path.read_bytes())
        except OSError as error:
            raise StudyError('图片暂时不可用，请联系研究人员。', 409) from error
        return Response(image, mimetype=mime)
