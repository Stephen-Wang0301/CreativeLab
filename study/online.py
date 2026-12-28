"""Opt-in private study workers behind the existing HTTPS experiment service.

Each worker owns its pair of loopback listeners and exactly one store.
Only an explicitly provisioned installation can start paid online generation.
"""
import hmac
import http.client
import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

if __name__ == '__main__':
    import run
    run.dependencies()

from werkzeug.wrappers import Response

from . import recruitment
from .engine import Study
from .http import create_apps
from .pilot_protocol import formal_template, template1221, validate_pilot
from .catalog import FEATURE_VERSION
from .storage import LiveTestStore, Store, dumps, read_or_create_secret

PORTS = {'sim': (8915, 8916), 'live': (8919, 8920), 'formal': (8921, 8922), 'rehearsal': (8923, 8924)}
COHORTS = ('formal','rehearsal')
ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / 'private' / 'online'
DATA = ROOT / 'data' / 'online'
RELEASE = '0.4.5'
RESERVE = 1024 * 1024 * 1024


def target(root, name):
    if name in COHORTS:
        return root / name
    return root / name / ('quick-demo' if name == 'sim' else 'stage-one-live')


def seed_formal(store):
    """New, independent stage 1 batch. Never replace a published protocol or reopen enrollment."""
    with store.transaction() as db:
        record = db.execute("SELECT revision FROM modes WHERE id='formal'").fetchone()
        if record:
            if not record['revision'] or not store.revision(db, record['revision'])['protocol']['flow'].get('allocation'):
                raise RuntimeError('Unrecognized formal study database')
            return
        for table in ('modes', 'revisions', 'participants'):
            if db.execute('SELECT 1 FROM ' + table).fetchone():
                raise RuntimeError('Formal data root already occupied')
        cfg = validate_pilot(formal_template(), formal=True)
        db.execute("INSERT INTO revisions(id,mode,created,protocol,image_provider,version_no) "
                   "VALUES (1,'formal',?,?,?,1)", (time.time(), dumps(cfg), ''))
        db.execute('INSERT INTO revision_features VALUES (1,?)', (FEATURE_VERSION,))
        db.execute("INSERT INTO modes VALUES ('pilot',NULL,0,?)", (secrets.token_urlsafe(18),))
        db.execute("INSERT INTO modes VALUES ('formal',1,1,?)", (secrets.token_urlsafe(24),))


def seed(store):
    """Create one new empty online batch. Never import a workstation database."""
    with store.transaction() as db:
        if db.execute('SELECT 1 FROM modes').fetchone():
            return
        if db.execute('SELECT 1 FROM revisions').fetchone() or db.execute('SELECT 1 FROM participants').fetchone():
            raise RuntimeError('Unexpected pre-existing study records')
        cfg = validate_pilot(template1221())
        if cfg['flow']['first_view_seconds'] != 20 or cfg['generation']['model'] != 'qwen-image-3.0':
            raise RuntimeError('Unexpected initial protocol')
        db.execute("INSERT INTO revisions(id,mode,created,protocol,image_provider,version_no) "
                   "VALUES (4,'pilot',?,?,?,4)", (time.time(), dumps(cfg), ''))
        db.execute('INSERT INTO revision_features VALUES (4,2)')
        db.execute("INSERT INTO modes VALUES ('pilot',4,1,?)", (secrets.token_urlsafe(18),))
        if store.release(db, 4)['release_code'] != RELEASE:
            raise RuntimeError('Unexpected initial pilot version')


def applications(store, name, origin, *, dashboard_key=None):
    formal = name in COHORTS
    if formal:
        seed_formal(store)
        recruitment.initialize(store)
    else:
        seed(store)
    demo = name in ('sim','rehearsal')
    study = Study(store, quick=demo)
    study.online_pilot = True
    study.online_formal = formal
    tester = None if formal else read_or_create_secret(store.root / '_system' / 'tester.key')
    public_url = origin + '/' + name
    network = dict(access='fixed', quick=demo, stage_one_demo=demo, stage_one_live=not demo,
                   online_mode=name, local_url=public_url, lan_url=None, public_url=public_url,
                   admin_url=public_url + '/research/', tunnel_status='ready')
    apps = create_apps(study, network, dashboard_key=dashboard_key, online_tester=tester)
    return study, tester, apps


def reject(status, text):
    return Response(json.dumps(dict(error=text), ensure_ascii=False), status=status,
                    headers={'Cache-Control': 'no-store'}, mimetype='application/json')


def internal(app, origin, tester, channel, name, admin):
    """Authenticate the gateway independently from participant and admin sessions."""
    host = urlsplit(origin).netloc

    def serve(env, start):
        path = env['PATH_INFO']
        if (env.get('REMOTE_ADDR') != '127.0.0.1' or env.get('HTTP_HOST') != host
                or not hmac.compare_digest(channel.encode(), env.pop('HTTP_X_PILOT_GATE', '').encode())
                or admin != path.startswith('/research/')):
            return reject(403, '请使用在线实验入口。')(env, start)
        env['wsgi.url_scheme'] = 'https'
        testing = env.pop('HTTP_X_PILOT_TESTING', '') == '1'
        access = env.pop('HTTP_X_STUDY_TEST', '')
        if name in COHORTS and (testing or access):
            return reject(403, '正式实验由服务器分组。')(env, start)
        if testing and path.startswith('/p/pilot/api/') and env['REQUEST_METHOD'] == 'POST':
            if not hmac.compare_digest(tester.encode(), access.encode()):
                return reject(403, '请从在线导航页重新打开内部测试链接。')(env, start)
            env['creativelab.testing'] = True
        if path.endswith(('/join', '/repeat')) and shutil.disk_usage(DATA).free < RESERVE:
            return reject(503, '可用存储空间不足，暂缓新增实验。请联系研究人员。')(env, start)
        return app(env, start)
    return serve


def worker(name, origin):
    from .launch import bind_server, external_origin
    import fcntl
    os.umask(0o077)
    os.nice(5)
    origin = external_origin(origin)
    lock = (CONTROL / (name + '.lock')).open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    chan = sys.stdin.readline().strip()
    if len(chan) != 64:
        raise RuntimeError('Missing supervisor')
    for key in ('CREATIVELAB_LIVE', 'CREATIVELAB_WORKSPACE', 'CREATIVELAB_REFERENCE_KEY', 'DASHSCOPE_API_KEY'):
        os.environ.pop(key, None)
    from .host_storage import data_root
    dest = target(data_root(ROOT) / 'online', name)
    if dest.resolve() != dest:
        raise RuntimeError('Pilot directory points outside managed storage')
    if name in ('live', 'formal'):
        key = (CONTROL / 'qwen.key').read_text(encoding='ascii').strip()
        if not key or len(key) < 24:
            raise RuntimeError('Missing image provider configuration')
        os.environ.update(CREATIVELAB_LIVE='1', CREATIVELAB_REFERENCE_KEY=key)
        store = LiveTestStore(dest) if name == 'live' else Store(dest)
    else:
        store = Store(dest)
    dashboard_key = (CONTROL / 'dashboard.key').read_text(encoding='ascii').strip()
    if len(dashboard_key)<32:
        raise RuntimeError('Dashboard login unavailable')
    study, tester, apps = applications(store, name, origin, dashboard_key=dashboard_key)
    servers = []
    for i, port in enumerate(PORTS[name]):
        app = internal(apps[i], origin, tester, chan, name, bool(i))
        servers.append(bind_server(app, '127.0.0.1', port, threads=4 if i else 10,
                                   max_request_body_size=4194304 if i else 32768,
                                   max_request_header_size=16384, channel_timeout=90))
    def background():
        while True:
            try:
                study.tick()
            except Exception:
                logging.exception('Online pilot background sync failed')
            time.sleep(2)
    threading.Thread(target=background, daemon=True).start()
    other = threading.Thread(target=servers[1].run, daemon=True)
    other.start()
    servers[0].run()


def relay(env, start, origin, name, path, channel):
    if (env.get('wsgi.url_scheme') != 'https' or env.get('HTTP_HOST', '').lower() != urlsplit(origin).netloc.lower()
            or env.get('REQUEST_METHOD') not in ('GET', 'HEAD', 'POST')):
        return reject(403, '请通过固定 HTTPS 地址访问。')(env, start)
    prefix = '/' + name
    entry = '/p/formal/' if name in COHORTS else '/p/pilot/'
    testing = path.startswith('/test/')
    if testing and name in COHORTS:
        return reject(404, '正式实验没有测试入口。')(env, start)
    # Normalize browser entry paths only. Keep the existing API and cookie scopes
    # so already-issued attempts, recovery and no-repeat cookies continue to work.
    legacy = path[5:] if testing else path
    if (env['PATH_INFO'] == prefix or legacy in (entry, entry.rstrip('/'), '/research')
            or (testing and legacy == '/') or (name not in COHORTS and path == '/test')):
        location = prefix + ('/research/' if legacy == '/research' and not testing else '/')
        return Response(status=302, headers={'Location':location, 'Cache-Control':'no-store'})(env, start)
    if path == '/':
        path = entry
    elif testing:
        prefix += '/test'
        path = legacy
    if (not path.startswith((entry, '/assets/', '/research/', '/rate/')) and path != '/healthz'
            or testing and not path.startswith(('/p/pilot/', '/assets/'))
            or '..' in path or '\\' in path):
        return reject(404, '找不到此入口。')(env, start)
    admin = path.startswith('/research/')
    port = PORTS[name][int(admin)]
    length = int(env.get('CONTENT_LENGTH') or 0)
    if length < 0 or length > (4194304 if admin else 32768):
        return reject(413, '提交内容过大。')(env, start)
    headers = {'Host':urlsplit(origin).netloc, 'X-Pilot-Gate':channel,
               'X-Pilot-Testing':'1' if testing else '0'}
    for k in ('Cookie','X-Study-Invitation','X-Study-Request','Origin','X-Study-Test','Accept',
              'User-Agent','Sec-CH-UA-Mobile'):
        key = 'HTTP_' + k.upper().replace('-', '_')
        if env.get(key):
            headers[k] = env[key]
    if env.get('CONTENT_TYPE'):
        headers['Content-Type'] = env['CONTENT_TYPE']
    from urllib.parse import quote
    url = quote(path, safe='/-._~')
    if env.get('QUERY_STRING'):
        url += '?' + env['QUERY_STRING']
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=90 if admin else 16)
    try:
        conn.request(env['REQUEST_METHOD'], url, body=env['wsgi.input'].read(length) if length else None, headers=headers)
        res = conn.getresponse()
        html = res.getheader('Content-Type', '').startswith('text/html') and env['REQUEST_METHOD'] == 'GET'
        outgoing = []
        for k,v in res.getheaders():
            key = k.lower()
            if key in ('connection','transfer-encoding','server','date','keep-alive','upgrade'):
                continue
            if html and key in ('content-length','etag','last-modified'):
                continue
            if key == 'set-cookie':
                if admin and v.startswith('creative_online_session='):
                    # Keep the dashboard session off participant, rating and archive routes.
                    for scope in PORTS:
                        outgoing.append((k,v.replace('Path=/research/',f'Path=/{scope}/research/')))
                    continue
                v = v.replace('Path=/', 'Path=' + prefix + '/')
            if key == 'location' and v.startswith('/'):
                v = prefix + v
            if key == 'content-disposition' and 'attachment' in v:
                marker = 'filename="' if 'filename="' in v else 'filename='
                v = v.replace(marker, marker + 'online-' + name + '-', 1)
            outgoing.append((k,v))
        if html:
            page = res.read().replace(b'src="/', b'src="' + prefix.encode() + b'/').replace(
                b'href="/', b'href="' + prefix.encode() + b'/')
            outgoing.append(('Content-Length',str(len(page))))
            conn.close()
        start(f'{res.status} {res.reason}',outgoing)
        if html:
            return [page]
        def stream():
            try:
                while chunk := res.read(65536):
                    yield chunk
            finally:
                res.close()
                conn.close()
        return stream()
    except (OSError, ValueError, http.client.HTTPException):
        conn.close()
        return reject(503, '实验服务正在恢复，请稍后刷新。')(env, start)


def attach(public, origin, stop):
    """Mount the explicit study paths. No host-wide listener or tunnel changes."""
    read_or_create_secret(CONTROL / 'dashboard.key')
    prior = public.wsgi_app
    channels = {name:secrets.token_hex(32) for name in PORTS}
    ready = {name:threading.Event() for name in PORTS}

    def check(name):
        for i, port in enumerate(PORTS[name]):
            conn = http.client.HTTPConnection('127.0.0.1',port,timeout=1)
            try:
                path = '/research/' if i else '/p/' + ('formal' if name in COHORTS else 'pilot') + '/api/landing'
                conn.request('GET',path,headers={'Host':urlsplit(origin).netloc,'X-Pilot-Gate':channels[name]})
                response = conn.getresponse()
                body = response.read()
                if response.status != 200 or (not i and not json.loads(body).get('two_stage')):
                    return False
            except (ValueError, OSError, http.client.HTTPException):
                return False
            finally:
                conn.close()
        return True

    def supervise(name):
        while not stop.is_set():
            child = subprocess.Popen([sys.executable, '-B', '-m','study.online', name, origin],
                                     cwd=ROOT, stdin=subprocess.PIPE)
            child.stdin.write((channels[name] + '\n').encode())
            child.stdin.close()
            for _ in range(50):
                if child.poll() is not None or stop.is_set():
                    break
                if check(name):
                    ready[name].set()
                    break
                stop.wait(.2)
            if not ready[name].is_set() and child.poll() is None:
                child.terminate()
            while child.poll() is None:
                if stop.wait(1):
                    child.terminate()
                    child.wait(timeout=10)
                    return
            ready[name].clear()
            logging.error('Pilot worker %s stopped, restarting',name)
            stop.wait(5)

    def route(env, start):
        path = env['PATH_INFO']
        if path in ('/research', '/research/') and env.get('QUERY_STRING') != 'archive=1':
            return Response(status=302, headers={'Location':'/formal/research/', 'Cache-Control':'no-store'})(env,start)
        if path in ('/p/formal', '/p/formal/'):
            return Response(status=302, headers={'Location':'/formal/', 'Cache-Control':'no-store'})(env,start)
        name, _, suffix = env['PATH_INFO'][1:].partition('/')
        if name in PORTS:
            if not ready[name].is_set():
                return reject(503, '实验服务启动中，请稍后刷新。')(env,start)
            return relay(env,start,origin,name,'/' + suffix,channels[name])
        return prior(env,start)
    public.wsgi_app = route
    for name in PORTS:
        threading.Thread(target=supervise, args=(name,),daemon=True,name='pilot-'+name).start()
    deadline = time.monotonic() + 15
    if not all(flag.wait(max(0,deadline-time.monotonic())) for flag in ready.values()):
        stop.set()
        raise RuntimeError('Online pilot startup or port verification failed')


if __name__ == '__main__':
    worker(*sys.argv[1:])
