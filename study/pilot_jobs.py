"""Durable, at-most-once submission. Only poll or redownload once accepted."""

import hashlib
import json
import os
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor

from . import pilot_provider as provider
from .errors import StudyError
from .pilot_protocol import MODELS
from .storage import atomic_write, dumps

ACTIVE = ('queued', 'sending', 'poll', 'download')
RATES = dict(zip(MODELS, (3.1, 12.1, 1.1)))
SAFE = re.compile(r'^x[1-3]-[0-9a-f]{24}\.(png|jpg|webp|svg)$')


def accepting_image(state):
    return state['phase'] == 'generate' or (
        state.get('two_stage') and state['phase'] == 'advice'
        and state['main'].get('order') == 'advice_first' and state['main'].get('round') == 1
    )


class Jobs:
    def __init__(self, study, demo):
        self.study, self.store, self.demo = study, study.store, demo
        self.lock = threading.Lock()
        self.running = set()
        self.pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix='pilot-images')
        with self.store.transaction() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS creative_jobs(
                id TEXT PRIMARY KEY, pid TEXT REFERENCES participants(id), revision INTEGER,
                status TEXT, due REAL, meta TEXT NOT NULL, receipt TEXT)"""
            )
            db.execute('CREATE INDEX IF NOT EXISTS creative_due ON creative_jobs(status,due)')
            db.execute('CREATE INDEX IF NOT EXISTS creative_pid ON creative_jobs(pid)')
            db.execute(
                'CREATE TABLE IF NOT EXISTS creative_holds(scope TEXT PRIMARY KEY, reason TEXT, at REAL)'
            )
            for row in list(db.execute("SELECT * FROM creative_jobs WHERE status='sending'")):
                self.update(db, row, 'uncertain', error='interrupted_submission')

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)

    def enabled(self):
        return (
            not self.demo
            and os.getenv('CREATIVELAB_LIVE') == '1'
            and bool(provider.endpoint()[0] and provider.credential())
        )

    @staticmethod
    def entries(db, pid):
        return [
            json.loads(x[0])
            for x in db.execute('SELECT meta FROM creative_jobs WHERE pid IS ? ORDER BY rowid', (pid,))
        ]

    @staticmethod
    def total(db, rev):
        return db.execute(
            """SELECT coalesce(sum(json_extract(meta,'$.reserved_fen')),0) FROM creative_jobs
                           WHERE revision IS ?""",
            (rev,),
        ).fetchone()[0]

    def enqueue(self, db, person, settings, prompt, seed, n, attempt, now, *, trial=None):
        rev = person['revision'] if person else None
        pid = person['id'] if person else None
        model = settings['model']
        if (self.study.local_live or (self.study.online_formal and not self.demo)) and (not person or trial or model != 'qwen-image-3.0' or self.demo):
            raise StudyError('本机实测仅支持在创作任务中提交千问 3.0 标准版。', 409)
        if not self.demo and not self.enabled():
            raise StudyError('图像服务未启用，请联系研究人员。你的文字可继续保存。', 409)
        if not self.demo and self.total(db, rev) + settings['unit_fen'] > settings['budget_fen']:
            raise StudyError('生成预算已达上限，请联系研究人员。', 409)
        ident = trial or secrets.token_hex(12)
        host, transport = provider.endpoint()
        meta = dict(
            id=ident,
            round=n,
            attempt=attempt,
            created=now,
            model=model,
            status='queued',
            host='simulation' if self.demo else host,
            transport='mock' if self.demo else transport,
            body=provider.request_body(model, prompt, seed, settings['size']),
            seed=seed,
            reserved_fen=0 if self.demo else settings['unit_fen'],
            simulation=self.demo,
        )
        db.execute(
            "INSERT INTO creative_jobs VALUES(?,?,?,'queued',?,?,NULL)",
            (ident, pid, rev, now + (1.3 if self.demo else 0), dumps(meta)),
        )
        return ident

    @staticmethod
    def holds(db):
        return [dict(x) for x in db.execute('SELECT * FROM creative_holds')]

    def release(self, scope):
        with self.store.transaction() as db:
            if scope not in ('trials', 'study'):
                raise StudyError('范围无效。')
            db.execute('DELETE FROM creative_holds WHERE scope=?', (scope,))
        return dict(ok=True)

    def trial(self, body):
        if self.study.local_live or self.study.online_formal:
            raise StudyError('单图对比请使用独立的接口联调入口。', 409)
        model = body.get('model')
        prompt, seed, key = body.get('prompt'), body.get('seed'), body.get('command')
        budget = body.get('budget_fen')
        if (
            self.demo
            or body.get('confirm') is not True
            or model not in list(MODELS)
            or not isinstance(prompt, str)
            or not 1 <= len(prompt.strip()) <= 800
            or type(seed) != int
            or not 0 <= seed < 2**31
            or type(budget) != int
            or not 1 <= budget <= 1000
            or not re.fullmatch('[a-f0-9]{24}', str(key))
        ):
            raise StudyError('请核对真实联调确认、模型、种子、测试提示词和独立预算。')
        with self.store.transaction() as db:
            prior = db.execute("SELECT * FROM creative_jobs WHERE id=?", (key,)).fetchone()
            if not prior:
                self.enqueue(
                    db,
                    None,
                    dict(model=model, size='1280*1280', unit_fen=MODELS[model], budget_fen=budget),
                    prompt,
                    seed,
                    1,
                    1,
                    self.study.clock(),
                    trial=key,
                )
        return {'id': key}

    def update(self, db, row, status, **changes):
        now = self.study.clock()
        job = json.loads(row['meta'])
        receipt = changes.pop('receipt', row['receipt'])
        delay = changes.pop('delay', 0)
        job.update(status=status, **changes)
        if status not in ACTIVE:
            job['ended'] = now
            if status in ('failed', 'rejected'):
                job['reserved_fen'] = 0
            if status in ('done', 'failed', 'rejected'):
                receipt = None
        db.execute(
            "UPDATE creative_jobs SET status=?,due=?,meta=?,receipt=? WHERE id=?",
            (status, now + delay, dumps(job), receipt, row['id']),
        )
        if not row['pid']:
            return
        pid = row['pid']
        record = db.execute('SELECT data FROM participants WHERE id=?', (pid,)).fetchone()
        state = json.loads(record['data'])
        if state['image']['job'] != job['id']:
            return
        if status == row['status'] and status in ('poll', 'download'):
            return
        stage = state['main']['rounds'][-1]
        if not accepting_image(state):
            return
        image = state['image']
        image['status'] = status
        if status not in ACTIVE:
            image['job'] = None
        if status == 'failed' and job['error'] == 'content_review':
            image['status'] = 'review'
        if status == 'failed' and stage.get('attempts', 0) >= 4 + stage.get('extra_tries', 0):
            image['status'] = 'held_failure'
        if status == 'done':
            image['rounds'].append(dict(round=job['round'], files=[job['file']], request_id=job['id']))
            stage.update(file=job['file'], stored=now)
        self.store.event(
            db,
            pid,
            now,
            'generate',
            'generation_' + status,
            job=job['id'],
            round=job['round'],
            error=job.get('error'),
            provider_id=job.get('external'),
        )
        self.store.save(db, pid, now, state)

    def simulate(self, pid, force=False, fail=False):
        if not self.demo:
            return
        with self.store.transaction() as db:
            row = db.execute("SELECT * FROM creative_jobs WHERE pid=? AND status='queued'", (pid,)).fetchone()
            if not row or not force and row['due'] > self.study.clock():
                return
            j = json.loads(row['meta'])
            if not j['simulation']:
                return
            if fail:
                self.update(db, row, 'failed', error='simulated_failure')
            else:
                self.save_image(db, row, 'svg', provider.illustration(j['round']))

    def save_image(self, db, row, ext, raw):
        job = json.loads(row['meta'])
        name = f"x{job['round']}-{row['id']}.{ext}"
        path = self.store.root / '_api_tests'
        if row['pid']:
            person = db.execute('SELECT * FROM participants WHERE id=?', (row['pid'],)).fetchone()
            path = self.store.participant_path(person) / 'images'
        atomic_write(path / name, raw)
        self.update(db, row, 'done', file=name, sha256=hashlib.sha256(raw).hexdigest(), error=None)

    def tick(self):
        if self.demo:
            with self.store.lock:
                pending = list(
                    self.store.db.execute(
                        "SELECT pid FROM creative_jobs WHERE status='queued' AND due<=?",
                        (self.study.clock(),),
                    )
                )
            for row in pending:
                self.simulate(row['pid'])
            return
        with self.store.lock:
            rows = list(
                self.store.db.execute(
                    """SELECT * FROM creative_jobs WHERE status IN ('queued','poll','download')
                                           AND due<=? ORDER BY due,rowid""",
                    (self.study.clock(),),
                )
            )
            stops = {h['scope'] for h in self.holds(self.store.db)}
        if not rows or not self.enabled():
            return
        with self.lock:
            for row in rows:
                if len(self.running) >= 5:
                    break
                j = json.loads(row['meta'])
                if j['simulation'] or j['host'] != provider.endpoint()[0] or row['id'] in self.running:
                    continue
                if row['status'] == 'queued':
                    if ('study' if row['pid'] else 'trials') in stops:
                        continue
                    with self.store.transaction() as db:
                        if row['pid']:
                            state = json.loads(
                                db.execute(
                                    'SELECT data FROM participants WHERE id=?', (row['pid'],)
                                ).fetchone()[0]
                            )
                            if not accepting_image(state) or state['image']['job'] != row['id']:
                                self.update(db, row, 'failed', error='cancelled_before_send')
                                continue
                        last = db.execute(
                            """SELECT max(json_extract(meta,'$.sent')) FROM creative_jobs
                                        WHERE json_extract(meta,'$.model')=?""",
                            (j['model'],),
                        ).fetchone()[0]
                        if last and self.study.clock() - last < RATES[j['model']]:
                            continue
                        count = db.execute(
                            """SELECT count(*) FROM creative_jobs WHERE status IN ('sending','poll')
                                         AND json_extract(meta,'$.model')=?""",
                            (j['model'],),
                        ).fetchone()[0]
                        if count >= 5:
                            continue
                        self.update(db, row, 'sending', sent=self.study.clock())
                self.running.add(row['id'])
                self.pool.submit(self.work, row['id'])

    def work(self, ident):
        try:
            with self.store.lock:
                row = self.store.db.execute('SELECT * FROM creative_jobs WHERE id=?', (ident,)).fetchone()
            job = json.loads(row['meta'])
            try:
                if row['status'] == 'download':
                    ext, raw = provider.download(row['receipt'])
                    with self.store.transaction() as db:
                        self.save_image(db, row, ext, raw)
                    return
                result = provider.call(job)
                url = result.pop('url', None)
                result.update(error=None, retries=0)
                with self.store.transaction() as db:
                    if url:
                        self.update(db, row, 'download', receipt=url, received=self.study.clock(), **result)
                    else:
                        self.update(db, row, 'poll', delay=3, **result)
            except provider.Rejected as e:
                with self.store.transaction() as db:
                    reason = str(e)
                    failures = job.get('rejections', []) + [dict(at=self.study.clock(), reason=reason)]
                    if reason == 'http_429' and len(failures) <= 5:
                        self.update(
                            db, row, 'queued', error=reason, delay=3 * 2 ** len(failures), rejections=failures
                        )
                    elif reason in ('http_401', 'http_402', 'http_403', 'account_balance'):
                        scope = 'study' if row['pid'] else 'trials'
                        db.execute(
                            'INSERT OR REPLACE INTO creative_holds VALUES (?,?,?)',
                            (scope, reason, self.study.clock()),
                        )
                        self.update(db, row, 'queued', error=reason, delay=5, rejections=failures)
                    else:
                        self.update(db, row, 'failed', error=reason, rejections=failures)
            except Exception:
                with self.store.transaction() as db:
                    if row['status'] == 'sending':
                        self.update(db, row, 'uncertain', error='check_acceptance')
                    else:
                        retries = job.get('retries', 0) + 1
                        self.update(
                            db,
                            row,
                            'held' if retries >= 5 else row['status'],
                            retries=retries,
                            error=row['status'] + '_error',
                            delay=min(60, 3**retries),
                        )
        finally:
            with self.lock:
                self.running.discard(ident)

    def resolve(self, ident, reason, decision):
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
            raise StudyError('请填写核对依据。')
        with self.store.transaction() as db:
            row = db.execute('SELECT * FROM creative_jobs WHERE id=?', (ident,)).fetchone()
            if row and row['pid'] and row['status'] == 'failed' and decision == 'extra_try':
                person = db.execute('SELECT data FROM participants WHERE id=?', (row['pid'],)).fetchone()
                s = json.loads(person['data'])
                if (
                    not accepting_image(s)
                    or s['main']['rounds'][-1]['job'] != ident
                    or s['image']['status'] != 'held_failure'
                ):
                    raise StudyError('请核对当前失败记录。', 409)
                r = s['main']['rounds'][-1]
                r['extra_tries'] = r.get('extra_tries', 0) + 1
                s['image']['status'] = (
                    'review' if json.loads(row['meta']).get('error') == 'content_review' else 'failed'
                )
                self.store.event(
                    db,
                    row['pid'],
                    self.study.clock(),
                    'generate',
                    'retry_authorized',
                    reason=reason,
                    job=ident,
                )
                self.store.save(db, row['pid'], self.study.clock(), s)
                return dict(ok=True)
            if not row or row['status'] not in ('held', 'uncertain'):
                raise StudyError('此任务当前无需人工核对。', 409)
            if decision == 'resume' and row['status'] == 'held':
                new = 'download' if row['receipt'] else 'poll'
            elif decision == 'rejected' and row['status'] == 'uncertain':
                new = 'failed'
            else:
                raise StudyError('只能继续已有任务，或在确认未受理后允许重试。')
            job = json.loads(row['meta'])
            if row['pid']:
                person = db.execute('SELECT data FROM participants WHERE id=?', (row['pid'],)).fetchone()
                s = json.loads(person['data'])
                if not accepting_image(s) or s['main']['rounds'][-1]['job'] != ident:
                    raise StudyError('记录已封存或进度已变化。', 409)
                s['image']['job'] = ident
                self.store.save(db, row['pid'], self.study.clock(), s)
            audit = job.get('interventions', []) + [
                dict(at=self.study.clock(), decision=decision, reason=reason)
            ]
            self.update(db, row, new, retries=0, interventions=audit)
        return dict(ok=True)
