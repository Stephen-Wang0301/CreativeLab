"""Generate private, read-only local pilot navigation. Never run on the server."""
from collections import Counter
from contextlib import closing
from datetime import date
from html import escape
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
NAV = Path('00_实验导航/实验版本与数据.html')
START, END = '<!-- pilot-catalog:start -->', '<!-- pilot-catalog:end -->'
STORES = (('Q', 8915, '.runtime/stage-one/quick-demo'), ('L', 8919, 'private/stage-one-live'))
STATUS = {'done': '完成', 'withdrawn': '退出', 'restarted': '重开前存档', 'incomplete': '未完成'}


def read_store(root, prefix, port, relative, *, mode='pilot'):
    if mode not in ('pilot','formal'):
        raise ValueError('未知实验类型')
    stage = 1 if mode == 'formal' else 0
    system = '模拟' if prefix == 'Q' else '真实'
    base = Path(relative)
    database = root / base / '_system/study.sqlite3'
    if not database.is_file() or not database.resolve().is_relative_to(root):
        raise ValueError(f'{port} 数据库不可用，保留原索引。')
    batches = []
    with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        current, recruiting = db.execute("SELECT revision,recruiting FROM modes WHERE id=?", (mode,)).fetchone()
        for rev, number in db.execute("SELECT id,version_no FROM revisions WHERE mode=? ORDER BY version_no DESC", (mode,)):
            code = f'{stage}.{number}'
            folder = base / 'batches' / mode / ('v' + code)
            path = root / folder
            if not path.resolve().is_relative_to(root):
                raise ValueError('批次目录超出项目范围。')
            snapshot = json.loads((path/'protocol.json').read_text('utf-8'))
            if snapshot['id'] != rev or snapshot['version_code'] != code:
                raise ValueError(f'{port} v{code} 的快照与数据库不一致。')
            protocol = snapshot['protocol']
            material = json.dumps(protocol.get('main_briefs'), ensure_ascii=False)
            brand = next((b for b in ('拾豆里', '一豆里', '珀里岚', '拾早') if b in material), None)
            if rev == current and brand == '一豆里':
                brand = '拾豆里'
            schema = protocol.get('schema')
            title = {'creative-2s-v1': '两阶段', 'creative-3r-v1': '三轮'}.get(schema, '早期示例' if number == 1 else '其他方案')
            if brand:
                title = brand + ' · ' + title
            versions = sorted([p.stem for p in (path/'releases').glob('*.json')
                               if re.fullmatch(re.escape(code) + r'\.\d+', p.stem)],
                              key=lambda x: int(x.split('.')[-1]))
            if not versions:
                raise ValueError(f'{port} v{code} 缺少功能版本清单。')
            latest = json.loads((path/'releases'/(versions[-1]+'.json')).read_text('utf-8'))
            snapshot_path = latest.get('protocol_snapshot','../protocol.json')
            if snapshot_path == '../protocol.json':
                material_path = folder/'protocol.json'
            elif snapshot_path == 'protocols/'+versions[-1]+'.json':
                material_path = folder/'releases'/snapshot_path
                frozen = json.loads((root/material_path).read_text('utf-8'))
                if frozen['id'] != rev or frozen['version_code'] != code:
                    raise ValueError(f'{port} v{code} 的功能版本与冻结材料不匹配。')
            else:
                raise ValueError(f'{port} v{code} 的冻结材料位置无效。')
            pending = db.execute('''SELECT count(*) FROM invitations
                WHERE revision=? AND participant IS NULL AND disabled=0''', (rev,)).fetchone()[0]
            people = []
            for alias, phase, paused, group, enrolled, last in db.execute('''
                SELECT participant_code,json_extract(data,'$.phase'),json_extract(data,'$.pause'),
                       json_extract(data,'$.main.group'),json_extract(data,'$.enrolled_release'),
                       json_extract(data,'$.last_release')
                FROM participants WHERE revision=? ORDER BY participant_no''', (rev,)):
                if not re.fullmatch((prefix + '-' if prefix else '') + rf'S{stage}-(?:V{number:02d}-P\d{{3,}}|V{number:04d}-P\d{{6,}})', alias):
                    raise ValueError(f'请核对 {port} v{code} 的参与编号。')
                state = STATUS.get(phase, '暂停' if paused else '进行中')
                people.append(dict(alias=alias, state=state, group=group if group in ('G0','G1','G2') else '—',
                                   enrolled=enrolled or '未记录', last=last or '未记录',
                                   folder=folder/'participants'/alias))
            batches.append(dict(prefix=prefix, number=number, port=port, system=system, folder=folder, code=code,
                                title=title, versions=versions, material_path=material_path,
                                current=rev == current, opened=bool(recruiting),
                                pending=pending, people=people, counts=Counter(r['state'] for r in people)))
    return batches


def collect(root):
    batches = [b for args in STORES for b in read_store(root, *args)]
    return sorted(batches, key=lambda b: (-b['number'], b['port']))


def current_label(b):
    return ('开放报名' if b['opened'] else '暂停报名') if b['current'] else '历史批次'


def markdown(batches, stamp):
    lines = [START, f'**{stamp} 电脑数据快照**　按内容批次汇总，括号外为已登记人数。预约另计。', '',
             '| 批次及材料 | 系统 | 版本清单 | 已登记（完成 / 退出 / 其余） | 未用预约 | 查看 |',
             '| --- | --- | --- | --- | --- | --- |']
    for b in batches:
        count, done, left = len(b['people']), b['counts']['完成'], b['counts']['退出']
        path = b['folder'].as_posix()
        releases = ' · '.join(f'[{v}]({path}/releases/{v}.json)' for v in b['versions'])
        status = current_label(b)
        if b['current']:
            status = '**' + status + '**'
        lines.append(f"| v{b['code']} {b['title']} | {b['system']} {b['port']} · {status} | {releases} | "
                     f"{count}（{done} / {left} / {count-done-left}） | {b['pending']} | "
                     f"[数据]({path}/) · [方案]({b['material_path'].as_posix()}) |")
    lines.append(END)
    return '\n'.join(lines)


def compact_markdown(batches, stamp):
    parts = []
    for prefix, port, _ in STORES:
        items = [b for b in batches if b['port'] == port]
        total = sum(len(b['people']) for b in items)
        done = sum(b['counts']['完成'] for b in items)
        name = '模拟' if prefix == 'Q' else '真实'
        parts.append(f'{name} {total} 条（完成 {done}）')
    return '\n'.join([START, f'{stamp} 本机各批次合计，' + '，'.join(parts) + '。未领取的预约不计入。', END])


def link(path, title):
    return '<a href="../' + quote(path.as_posix(), safe='/.-_') + '">' + escape(title) + '</a>'


def table(headers, rows):
    head = ''.join('<th>' + escape(h) + '</th>' for h in headers)
    body = ''.join('<tr>' + ''.join('<td>' + cell + '</td>' for cell in row) + '</tr>' for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def html(root, batches, stamp):
    listings, persons = [], []
    for b in batches:
        p = b['folder']
        counts = b['counts']
        versions = '　'.join(link(p/'releases'/(v+'.json'), v) for v in b['versions'])
        listings.append([link(p, 'v'+b['code']), b['title'], b['system']+' '+str(b['port']),
                         current_label(b), versions, str(len(b['people'])), str(counts['完成']),
                         str(counts['退出']), str(b['pending']), link(b['material_path'], '查看方案')])
        for person in b['people']:
            home = person['folder']
            def item(name, text):
                dest = root / home / name
                return link(home/name, text) if dest.exists() and dest.resolve().is_relative_to(root) else ''
            files = '　'.join(filter(None, (item('responses.json', '回答'), item('events.jsonl', '行为'),
                                           item('versions.jsonl', '修改'), item('generation.json', '生图'))))
            images = []
            for picture in sorted((root/home/'images').glob('*')):
                if re.fullmatch(r'x[123]-[a-f0-9]+\.(?:png|jpe?g|webp|svg)', picture.name):
                    images.append(item('images/'+picture.name, picture.name[:2].upper()))
            persons.append([item('', person['alias']) or escape(person['alias']), person['group'], person['state'],
                            escape(person['enrolled']), escape(person['last']), files or '后台查看',
                            '　'.join(images) or item('images','图片目录') or '—'])
    links = []
    for name, label in (('README.md','操作手册'), ('output/research/实验流程演示1223.pptx','流程 PPT（1223）'),
                        ('output/research/实验数据与变量1223.docx','变量 Word（1223）'), ('output/research','研究材料'),
                        ('output/research/历史版本','历史文档'), ('private/versions','代码快照'),
                        ('private/local-backups','本机备份')):
        if (root/name).exists():
            links.append(link(Path(name), label))
    rows = []
    for b in batches:
        if b['current']:
            port = b['port']
            rows.append(f'<div><strong>{b["system"]}生图 · {b["versions"][-1]}</strong>'
                        f'<a href="http://127.0.0.1:{port}/p/pilot/">被试端 {port}</a>'
                        f'<a href="http://127.0.0.1:{port+1}/research/">研究后台 {port+1}</a></div>')
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer"><title>CreativeLab · 实验版本与数据</title>
<style>
*{box-sizing:border-box}body{margin:0 auto;padding:32px 4vw 56px;max-width:1440px;
background:#f6f7f4;color:#203733;font:17px/1.6 "Times New Roman","SimSun",serif}
h1,h2,p{margin:0}h1{font-size:32px}h2{font-size:23px;margin:30px 0 6px}
strong{font-size:19px}a{color:#006452;text-underline-offset:4px}a:hover{color:#9b4d1c}
p{color:#475e5b;margin:6px 0 12px}nav,section{display:flex;gap:12px 24px;flex-wrap:wrap}
section{margin:18px 0}section div{display:flex;gap:20px;flex-wrap:wrap;align-items:center;background:#e4eeea;
padding:18px 22px;flex:1;border-radius:10px}section div+div{background:#f4eadb}
.scroll{overflow:auto;background:white;border:1px solid #dfe5df;border-radius:10px}
table{border-spacing:0;width:100%;white-space:nowrap}th,td{text-align:left;padding:10px 14px}
tr+tr td{border-top:1px solid #e1e6e3}th{background:#e8eeea}tr:hover td{background:#f2f7f4}
</style><main><h1>实验版本与数据</h1>''' + f'''<p>电脑预测试 · {stamp} 快照　双击同目录的“刷新目录.bat”更新人数与文件链接。此页含匿名编号，仅供研究团队在本机使用。</p>
<section>{''.join(rows)}</section><nav>{''.join(links)}</nav>
<h2>按内容批次查找</h2><p>点击批次号打开对应文件夹。相同批次共用数据，功能版本链接指向版本清单。未用预约不计入已登记人数。</p>
{table(['批次','任务','系统','状态','功能版本','已登记','完成','退出','未用预约','材料'],listings)}
<h2>按参与编号查找</h2><p>按 Ctrl + F 搜索编号。Q 为模拟，L 为真实。点击编号看完整文件夹。两阶段的最终图为 X2，三轮的最终图为 X3。退出或尚未完成的记录可能缺图。</p>
{table(['参与编号','组别','状态','登记版本','最后使用','原始文件','图片'], persons)}
<p>登记版本和最后使用版本来自原始记录。查看盲评与分析表，请在对应研究后台选择批次后下载。真实端提交生图会产生费用。</p></main></html>
'''


def replace_file(path, content):
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists() and path.read_text('utf-8-sig') == content:
        return
    with NamedTemporaryFile(mode='w', dir=path.parent, delete=False, encoding='utf-8', newline='\n') as f:
        f.write(content)
    tmp = Path(f.name)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def refresh(root):
    path = root / 'README.md'
    text = path.read_text(encoding='utf-8-sig')
    if not (root/'.creative-study-004').exists() or text.count(START) != 1 or text.count(END) != 1 or text.index(END) < text.index(START):
        raise ValueError('项目或索引标记不完整，已保留原文件。')
    batches = collect(root)
    stamp = date.today().isoformat()
    render = compact_markdown if '<!-- pilot-summary:compact -->' in text else markdown
    updated = text.split(START)[0] + render(batches, stamp) + text.split(END)[1]
    page = html(root, batches, stamp)
    if path.read_text('utf-8-sig') != text:
        raise ValueError('README 刚被修改，请再次刷新。')
    replace_file(root/NAV, page)
    replace_file(path, updated)
    return len(batches), sum(len(b['people']) for b in batches)


if __name__ == '__main__':
    print('Updated private pilot index. Batch entries: %d. Registered: %d.' % refresh(ROOT))
