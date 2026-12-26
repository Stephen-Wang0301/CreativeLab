"""Append-only operational enrollment limits. Published materials remain immutable."""
from .errors import StudyError
from .storage import timestamp

ARMS = ('G1', 'G2')


def initialize(store):
    with store.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS cohort_limits(
            revision INTEGER NOT NULL REFERENCES revisions(id), serial INTEGER NOT NULL,
            changed REAL NOT NULL, g1 INTEGER NOT NULL CHECK(g1>=0), g2 INTEGER NOT NULL CHECK(g2>=0),
            used1 INTEGER NOT NULL, used2 INTEGER NOT NULL, PRIMARY KEY(revision,serial))""")
        for op in ('UPDATE', 'DELETE'):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS preserve_limits_{op}
                BEFORE {op} ON cohort_limits BEGIN SELECT RAISE(ABORT,'Limits log is immutable'); END""")


def status(db, revision, protocol, *, history=False):
    base = protocol['flow']['allocation']['limits']
    last = db.execute('SELECT serial,g1,g2 FROM cohort_limits WHERE revision=? ORDER BY serial DESC LIMIT 1',
                      (revision,)).fetchone()
    limits = dict(G1=last[1],G2=last[2]) if last else dict(base)
    counts = dict(db.execute("""SELECT json_extract(data,'$.main.group'),count(*)
        FROM participants WHERE revision=? GROUP BY 1""", (revision,)))
    if set(counts) - set(ARMS):
        raise StudyError('存在组别异常的记录，请先核对数据。',409)
    used = {arm:counts.get(arm,0) for arm in ARMS}
    remaining = {arm:limits[arm]-used[arm] for arm in ARMS}
    result = dict(revision=revision, serial=last[0] if last else 0, limits=limits, used=used,
                  cap=sum(limits.values()), remaining=remaining, full=not any(v>0 for v in remaining.values()))
    if history:
        result['initial'] = dict(base)
        result['history'] = [dict(serial=row[0], changed=timestamp(row[1]), G1=row[2], G2=row[3],
                                  enrolled_G1=row[4], enrolled_G2=row[5])
            for row in db.execute('SELECT serial,changed,g1,g2,used1,used2 FROM cohort_limits WHERE revision=? ORDER BY serial',
                                  (revision,))]
    return result


def update(study, mode, body):
    if not study.online_formal or mode != 'formal':
        raise StudyError('此入口不支持按组补招。',404)
    targets=body.get('limits')
    if (not isinstance(targets,dict) or set(targets)!=set(ARMS) or
            any(type(x) is not int or not 0<=x<=10000 for x in targets.values())):
        raise StudyError('请分别填写 G1、G2 的非负整数名额。')
    with study.store.transaction() as db:
        rev=study.mode_status(db, mode)['revision']
        protocol=study.store.revision(db,rev)['protocol']
        old=status(db,rev,protocol)
        if any(type(body.get(k)) is not int or body[k]!=old[k] for k in ('revision','serial')):
            raise StudyError('另一页面已调整名额，请刷新后重新核对。',409)
        for arm in ARMS:
            if targets[arm]<old['used'][arm]:
                raise StudyError(f"{arm} 已有 {old['used'][arm]} 人领号，名额不能低于该人数。",409)
        gen=protocol['generation']
        cost=protocol['flow']['rounds']*gen['unit_fen']
        if not study.jobs.demo and sum(targets.values())*cost>gen['budget_fen']:
            raise StudyError(f"按当前生图预算和单价估算，最多可设置 {gen['budget_fen']//cost} 个名额。请先核对预算。",409)
        if targets!=old['limits']:
            db.execute('INSERT INTO cohort_limits VALUES (?,?,?,?,?,?,?)',
                       (rev, old['serial']+1,study.clock(),targets['G1'],targets['G2'],old['used']['G1'],old['used']['G2']))
        return status(db,rev,protocol,history=True)
