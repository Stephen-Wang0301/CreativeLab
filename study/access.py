"""One personal invitation per attempt; readable labels are not credentials."""

import hashlib
import hmac
import json
import re
import secrets

from .errors import StudyError
from .storage import timestamp

PERSONAL_TOKEN = re.compile(r'^I([0-9a-f]{24})_([0-9a-f]{64})$')


class Invitations:
    def __init__(self, study):
        self.study = study
        self.store = study.store

    def token(self, row):
        message = f"personal-invite|{row['id']}|{row['mode']}|{row['revision']}|{row['participant_no']}"
        signature = hmac.new(self.store.secret.encode(), message.encode(), hashlib.sha256).hexdigest()
        return 'I' + row['id'] + '_' + signature

    def resolve(self, db, mode, value):
        match = PERSONAL_TOKEN.fullmatch(value or '') if isinstance(value, str) else None
        if not match:
            return None
        row = db.execute('SELECT * FROM invitations WHERE id=? AND mode=?', (match[1], mode)).fetchone()
        if not row or row['disabled'] or not hmac.compare_digest(value, self.token(row)):
            raise StudyError('个人邀请无效或已停用，请联系研究人员。', 403)
        return row

    def describe(self, db, row, include_token=True):
        version = self.store.revision(db, row['revision'])
        result = {'id': row['id'], 'label': row['label'], 'participant_code': row['participant_code'],
                  'version_code': version['version_code'], 'revision': row['revision'],
                  'created': timestamp(row['created']), 'used': bool(row['participant']),
                  'participant': row['participant'], 'disabled': bool(row['disabled'])}
        result.update(self.store.release(db, row['revision']))
        if include_token:
            result['token'] = self.token(row)
        return result

    def create(self, mode, revision=None, participant=None, db=None):
        if db is None:
            with self.store.transaction() as transaction:
                return self.create(mode, revision, participant, transaction)
        record = self.study.mode_status(db, mode)
        if participant is not None:
            person = db.execute('SELECT * FROM participants WHERE mode=? AND id=?', (mode, participant)).fetchone()
            if not person:
                raise StudyError('找不到此参与者。', 404)
            existing = db.execute('SELECT * FROM invitations WHERE participant_code=?', (person['participant_code'],)).fetchone()
            if existing:
                return self.describe(db, existing)
            revision, number, code = person['revision'], person['participant_no'], person['participant_code']
        else:
            revision = record['revision'] if revision is None else revision
            if not revision or revision != record['revision']:
                raise StudyError('请为当前已发布版本生成个人邀请。', 409)
            number, code = self.store.allocate_participant(db, revision)
        ident = secrets.token_hex(12)
        label = code  # Only the participant alias is displayed; the signed token authenticates.
        db.execute('''INSERT INTO invitations
            (id,mode,revision,participant_no,participant_code,label,created,participant,disabled)
            VALUES (?,?,?,?,?,?,?,?,0)''',
            (ident, mode, revision, number, code, label, self.study.clock(), participant))
        return self.describe(db, db.execute('SELECT * FROM invitations WHERE id=?', (ident,)).fetchone())

    def _local_source(self, db, token, invite):
        """Resolve an existing local attempt or its unused repeat without claiming it."""
        personal = self.resolve(db, 'pilot', invite)
        if personal:
            pid = personal['participant']
            if not pid:
                # Only auto-forward reservations issued by the local repeat button.
                # Ordinary personal invitations keep their original scope.
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demo_repeats'").fetchone():
                    return None, None
                repeat = db.execute('SELECT previous FROM demo_repeats WHERE invitation=?',
                                    (personal['id'],)).fetchone()
                if not repeat:
                    return None, None
                pid = repeat['previous']
            row = db.execute("SELECT * FROM participants WHERE mode='pilot' AND id=?", (pid,)).fetchone()
        elif token:
            row = self.study.authenticate(db, 'pilot', token)
        else:
            return None, None
        if not row or not json.loads(row['data']).get('pilot'):
            return None, None
        if not ((self.study.jobs.demo and row['participant_code'].startswith('Q-')) or
                (self.study.local_live and row['participant_code'].startswith('L-'))):
            return None, None
        return row, personal if personal and not personal['participant'] else None

    def _old_local_alias(self, db, source, revision):
        # Old local repeat reservations may predate the short format even within v0.4.
        # Keep the reservation intact for explicit links. Only a bare local URL upgrades.
        from .pilot_protocol import two_stage
        return (not self.study.online_pilot and source['revision'] == revision
                and re.fullmatch(r'[QL]-S0-V\d{4}-P\d{6}', source['participant_code']) is not None
                and two_stage(self.store.revision(db, revision)['protocol']))

    def local_upgrade(self, token, invite):
        """Read-only decision for the bare local pilot URL. Never advance the old attempt."""
        from .pilot_protocol import is_pilot

        with self.store.lock:
            db = self.store.db
            current = self.study.mode_status(db, 'pilot')['revision']
            if not current or not is_pilot(self.store.revision(db, current)['protocol']):
                return None
            row, pending = self._local_source(db, token, invite)
            if not row:
                return None
            compact = self._old_local_alias(db, pending or row, current)
            if (pending or row)['revision'] == current and not compact:
                return None
            switch = dict(target_revision=current, previous_id=None)
            if compact:
                switch['compact_upgrade'] = True
            if not pending:
                state = json.loads(row['data'])
                switch.update(previous_id=row['id'], participant_code=row['participant_code'],
                              old_version=self.store.revision(db, row['revision'])['version_code'],
                              phase=state['phase'], paused=bool(state.get('pause')))
            return dict(landing=self.study.landing('pilot'), local_switch=switch)

    def reserve_demo_repeat(self, token, previous_id, *, target_revision=None, invite=''):
        """Reserve a new local invitation, keeping the previous attempt and drafts intact."""
        from .pilot_protocol import is_pilot

        with self.store.transaction() as db:
            current = self.study.mode_status(db, 'pilot')
            revision = current['revision']
            row, unused = self._local_source(db, token, invite)
            if not row or previous_id != (None if unused else row['id']):
                raise StudyError('本机测试记录已变化，请刷新页面。', 409)
            if target_revision is None:
                if unused or json.loads(row['data'])['phase'] not in ('done', 'withdrawn'):
                    raise StudyError('请先完成本次测试。', 409)
            elif (type(target_revision) is not int or target_revision != revision
                  or ((unused or row)['revision'] == revision and
                      not self._old_local_alias(db, unused or row, revision))):
                raise StudyError('版本已变化，请刷新后重新确认。', 409)
            previous_id = row['id']
            if not current['recruiting'] or not revision:
                raise StudyError('当前已暂停报名，请先在本机研究后台开放新报名。', 409)
            protocol = self.store.revision(db, revision)['protocol']
            if not is_pilot(protocol):
                raise StudyError('当前发布的方案不是阶段一演练。', 409)
            count = db.execute('SELECT count(*) FROM participants WHERE revision=?', (revision,)).fetchone()[0]
            if count >= protocol['cap']:
                raise StudyError('本机演练名额已满，请在研究后台调整方案。', 409)
            # One outstanding reservation per source attempt. A failed response or a second
            # tab must not consume another anonymous number. This table is local-demo only.
            db.execute('''CREATE TABLE IF NOT EXISTS demo_repeats (
                previous TEXT NOT NULL REFERENCES participants(id),
                invitation TEXT PRIMARY KEY REFERENCES invitations(id))''')
            pending = db.execute('''SELECT i.* FROM invitations i JOIN demo_repeats r ON r.invitation=i.id
                WHERE r.previous=? AND i.revision=? AND i.participant IS NULL AND i.disabled=0''',
                (previous_id, revision))
            for reservation in pending:
                if not self._old_local_alias(db, reservation, revision):
                    return self.token(reservation)
            invitation = self.create('pilot', revision=revision, db=db)
            db.execute('INSERT INTO demo_repeats VALUES (?,?)', (previous_id, invitation['id']))
            return invitation['token']

    def list(self, mode, revision, offset=0):
        with self.store.lock:
            self.study.mode_status(self.store.db, mode)
            return [self.describe(self.store.db, row) for row in self.store.db.execute(
                '''SELECT * FROM invitations WHERE mode=? AND revision=? AND participant IS NULL
                   AND disabled=0 ORDER BY created DESC,id DESC LIMIT 11 OFFSET ?''',
                (mode, revision, offset))]

    def claim(self, mode, value):
        """A personal link may authenticate its existing attempt, never create a second one."""
        with self.store.transaction() as db:
            invitation = self.resolve(db, mode, value)
            if not invitation or not invitation['participant']:
                return None
            pid = invitation['participant']
            token = secrets.token_urlsafe(32)
            db.execute('UPDATE participants SET token=?,serial=serial+1 WHERE id=?',
                       (hashlib.sha256(token.encode()).hexdigest(), pid))
            self.store.event(db, pid, self.study.clock(), 'access', 'personal_link_opened', invitation=invitation['id'])
        self.store.sync(pid)
        return token
