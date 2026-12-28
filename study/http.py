import hmac
import json
import os
import re
import secrets
import subprocess
import time
from urllib.parse import urlsplit

from flask import Flask, Response, g, jsonify, redirect, request, send_file, send_from_directory
from itsdangerous import BadSignature, TimestampSigner
from werkzeug.exceptions import HTTPException

from .engine import MODES, PID_FORMAT, TOKEN_FORMAT, StudyError
from .research import Research, TASKS
from .access import PERSONAL_TOKEN
from .preview import PreviewManager
from .pilot_jobs import SAFE
from .pilot import image_allowed

WEB = os.path.join(os.path.dirname(__file__), 'web')
PHONE_NOTICE = '实验不支持手机参与，请切换到个人电脑完成'
PHONE_AGENT = re.compile(r'iPhone|iPod|Windows Phone|Android.*Mobile|HarmonyOS.*Mobile|BlackBerry|Opera Mini|Mobi(?:le)? Safari', re.I)


def phone_request():
    agent = request.headers.get('User-Agent', '')
    return (request.headers.get('Sec-CH-UA-Mobile') == '?1'
            or ('iPad' not in agent and PHONE_AGENT.search(agent) is not None))


REWARD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          'private', 'participant-assets')
IMAGE_FILE = re.compile(r'^r[12]-[12]-[a-f0-9]{24}\.(png|jpg|webp)$')
ADMIN_COOKIE = 'creative_research'
ADMIN_PATH = '/research/'
ADMIN_SESSION_SECONDS = 8 * 60 * 60


def same_origin_json():
    origin = request.headers.get('Origin')
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError as error:
            raise StudyError('请求来源无效。', 403) from error
        if (parsed.scheme not in ('https', 'http') or parsed.netloc.lower() != request.host.lower()
                or parsed.path or parsed.query or parsed.fragment):
            raise StudyError('请求来源与当前站点不一致。', 403)
    if request.headers.get('X-Study-Request') != '1' or not request.is_json:
        raise StudyError('请求格式无效。', 415)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise StudyError('提交数据不是有效的 JSON。')
    return body


def create_apps(study, network, *, dashboard_key=None, online_tester=None):
    public = Flask('creative_participant', static_folder=None)
    admin = Flask('creative_research', static_folder=None)
    research = Research(study)
    formal = study.online_formal
    online = study.online_pilot and network.get('online_mode') in ('sim', 'live', 'formal', 'rehearsal')
    live = study.local_live and network.get('stage_one_live') and (online or network.get('access') == 'local')
    study.local_picker = bool(study.jobs.demo and network.get('stage_one_demo') and network.get('quick')
                              and network.get('access') == 'local' and study.store.root.name == 'quick-demo')
    if online:
        study.local_picker = not formal
    if study.local_live and not live:
        raise ValueError('实测数据只能用于本机实测入口。')
    if live and not online:
        public.config['TRUSTED_HOSTS'] = ['localhost', '127.0.0.1']
    suffix = ('_formal' if formal else '_stage_one_live' if live else '_lab' if network.get('api_lab')
              else '_stage_one' if network.get('stage_one_demo') else '')
    admin_cookie = ADMIN_COOKIE + suffix
    participant_prefix = 'creative' + suffix + '_'
    study.previews = PreviewManager(study)
    public.config.update(MAX_CONTENT_LENGTH=32 * 1024)
    admin.config.update(MAX_CONTENT_LENGTH=4 * 1024 * 1024)
    admin.config['TRUSTED_HOSTS'] = ['localhost', '127.0.0.1']
    admin_host = urlsplit(network.get('admin_url') or '').hostname
    if admin_host:
        admin.config['TRUSTED_HOSTS'].append(admin_host)
    signer = TimestampSigner(study.store.secret, salt='creative-research-session')

    dashboard_signer = (TimestampSigner(dashboard_key, salt='creative-dashboard-session')
                 if online and dashboard_key else None)
    ticket = TimestampSigner(dashboard_key, salt='creative-dashboard-login') if dashboard_signer else None
    shared_cookie = 'creative_online_session'

    def valid_signature(signer, value, age):
        try:
            return bool(signer and isinstance(value,str) and len(value)<=180 and
                        signer.unsign(value, max_age=age)==b'operator')
        except (BadSignature, UnicodeError):
            return False

    admission_cookie = 'creative_formal_claim'
    admission_signer = TimestampSigner(study.store.secret, salt='formal-admission')

    def browser_nonce():
        try:
            return admission_signer.unsign(request.cookies.get(admission_cookie, ''), max_age=180*86400).decode('ascii')
        except BadSignature:
            return None

    def request_clock():
        g.study_started = time.perf_counter()

    public.before_request(request_clock)
    admin.before_request(request_clock)

    def admin_signature():
        return hmac.new(study.store.secret.encode(),
                        ('research|' + study.store.admin_key).encode(), 'sha256').hexdigest()

    @admin.before_request
    def protect_admin():
        if formal and (request.path.startswith('/research/api/pilot/') or
                       request.path.startswith('/research/preview/') or request.path.endswith('/previews')):
            raise StudyError('请在独立内测入口预览。', 404)
        if request.remote_addr != '127.0.0.1':
            raise StudyError('研究后台仅在实验电脑上开放。', 403)
        if admin_host and request.host.split(':')[0].lower() == admin_host and not request.is_secure:
            raise StudyError('请通过 HTTPS 登录研究后台。', 403)
        if (request.path.startswith('/research/api/') or request.path.startswith('/research/preview/')) and request.path != '/research/api/login':
            if valid_signature(dashboard_signer,request.cookies.get(shared_cookie),ADMIN_SESSION_SECONDS):
                return
            supplied = request.cookies.get(admin_cookie, '')
            if admin_host:
                try:
                    supplied = signer.unsign(supplied, max_age=ADMIN_SESSION_SECONDS).decode('ascii')
                except (BadSignature, UnicodeError):
                    supplied = ''
            if not re.fullmatch(r'[0-9a-f]{64}', supplied) or not hmac.compare_digest(supplied, admin_signature()):
                raise StudyError('请先登录研究后台。', 401)

    def make_app_headers(response):
        response.headers['Server-Timing'] = f'app;dur={(time.perf_counter()-getattr(g,"study_started",time.perf_counter()))*1000:.2f}'
        response.headers.update({
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
            'Referrer-Policy': 'no-referrer',
            'X-Frame-Options': 'DENY',
            'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; "
                                       "img-src 'self'; object-src 'none'; base-uri 'none'; "
                                       "frame-ancestors 'none'; form-action 'self'",
        })
        if request.path.startswith('/research/preview/'):
            response.headers['X-Frame-Options'] = 'SAMEORIGIN'
            response.headers['Content-Security-Policy'] = response.headers['Content-Security-Policy'].replace("frame-ancestors 'none'", "frame-ancestors 'self'")
        return response

    def study_error(error):
        return jsonify(error=str(error), code=error.code), error.status

    def http_error(error):
        messages = {400: '请求有误。', 404: '找不到此页面。', 405: '请求方法不可用。',
                    413: '提交内容超出大小限制。', 500: '服务暂时无法处理此操作，请稍后重试。'}
        return jsonify(error=messages.get(error.code, '请求无法完成。')), error.code

    for app in (public, admin):
        app.after_request(make_app_headers)
        app.register_error_handler(StudyError, study_error)
        app.register_error_handler(HTTPException, http_error)

    @public.before_request
    def public_scope():
        # Reject before an invitation is resolved or a participant/session is created.
        if request.path.startswith('/p/') and phone_request():
            if request.endpoint != 'participant_home':
                raise StudyError(PHONE_NOTICE, 403)
            return Response(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>数字创意实验 · 被试者端</title>'
                '<link rel="stylesheet" href="/assets/pilot.css">'
                f'<body class="phone-block"><h1>{PHONE_NOTICE}</h1></body></html>',
                mimetype='text/html', headers={'Vary': 'User-Agent, Sec-CH-UA-Mobile'})
        if formal and (request.view_args or {}).get('mode', 'formal') != 'formal':
            raise StudyError('请使用研究人员提供的正式实验链接。', 404)
        if live and (request.remote_addr != '127.0.0.1' or (request.view_args or {}).get('mode', 'pilot') != 'pilot'):
            raise StudyError('此入口仅限本机阶段一实测。', 404)
        if network.get('api_lab') and request.path!='/healthz':
            raise StudyError('接口联调没有被试入口。',404)
        if network.get('access') == 'pilot_tunnel' and request.view_args and request.view_args.get('mode') == 'formal':
            raise StudyError('临时公网入口用于预试。', 404)

    @public.get('/')
    def public_home():
        return redirect('/p/pilot/', code=302)

    @public.get('/healthz')
    def public_health():
        return jsonify(service='creative-study', instance=network.get('_probe_id'), https=request.is_secure)

    @public.get('/p/<mode>/')
    def participant_home(mode):
        if mode not in MODES:
            raise StudyError('实验入口不存在。', 404)
        return send_from_directory(WEB, 'participant.html')

    @public.get('/assets/<name>')
    def public_assets(name):
        if name not in ('common.js', 'participant.js', 'style.css','pilot.js','pilot.css','placement1221.png'):
            raise StudyError('找不到此资源。', 404)
        return send_from_directory(WEB, name)

    @public.get('/p/<mode>/api/landing')
    def landing(mode):
        return jsonify(study.landing(mode, request.headers.get('X-Study-Invitation')))

    def personal_scope(mode, value=None):
        value = value if value is not None else request.headers.get('X-Study-Invitation', '')
        with study.store.lock:
            return study.access.resolve(study.store.db, mode, value)

    def participant_token(mode, invite=None):
        personal = personal_scope(mode, invite)
        access_id = request.args.get('access')
        if not personal and access_id and re.fullmatch(r'[0-9a-f]{24}', access_id):
            with study.store.lock:
                personal = study.store.db.execute('SELECT * FROM invitations WHERE id=? AND mode=? AND disabled=0',
                    (access_id, mode)).fetchone()
        if personal:
            if not personal['participant']:
                return ''
            token = (request.cookies.get(participant_prefix + mode + '_i_' + personal['id'])
                     or request.cookies.get(participant_prefix + mode, ''))
            if token:
                with study.store.lock:
                    row = study.authenticate(study.store.db, mode, token)
                    if row['id'] != personal['participant']:
                        return ''
            return token
        return request.cookies.get(participant_prefix + mode, '')

    def session_cookie(response, mode, token, invite=None):
        personal = personal_scope(mode, invite)
        name = participant_prefix + mode + ('_i_' + personal['id'] if personal else '')
        response.set_cookie(name, token, httponly=True,
                            secure=request.is_secure, samesite='Lax', max_age=60*60*24*(180 if formal else 30), path=f'/p/{mode}/')
        return response

    def local_stage_one(mode):
        if online:
            return not formal and mode == 'pilot' and request.environ.get('creativelab.testing') is True
        demo = study.jobs.demo and network.get('stage_one_demo') and network.get('quick')
        return bool(mode == 'pilot' and (live or demo) and network.get('access') == 'local'
                    and request.remote_addr == '127.0.0.1'
                    and request.host.partition(':')[0] in ('127.0.0.1', 'localhost'))

    repeat_cookie = participant_prefix + 'pilot_latest'

    @public.post('/p/<mode>/api/repeat')
    def repeat_demo(mode):
        if not local_stage_one(mode):
            raise StudyError('此入口仅限本机阶段一演练。', 404)
        body = same_origin_json()
        target = body.get('target_revision')
        source = request.headers.get('X-Study-Invitation', '') if target is not None else ''
        invitation = study.access.reserve_demo_repeat(
            '' if source else participant_token(mode), body.get('previous_id'),
            target_revision=target, invite=source)
        response = jsonify(invite=invitation)
        # Only the bare local entry follows the latest rehearsal. Existing personal
        # links and their scoped session cookies continue to address their own records.
        response.set_cookie(repeat_cookie, invitation, httponly=True, secure=request.is_secure,
                            samesite='Strict', path='/p/pilot/api/entry', max_age=60*60*24*30)
        return response

    @public.post('/p/<mode>/api/entry')
    def entry(mode):
        body = same_origin_json()
        invite = body.get('invite', '')
        header_invite = request.headers.get('X-Study-Invitation', '')
        if header_invite and header_invite != invite:
            raise StudyError('邀请上下文不一致，请重新打开完整邀请链接。', 403)
        options = {}
        if local_stage_one(mode):
            options['local_stage_one'] = True
            if live:
                options['local_live'] = True
            if study.local_picker:
                options['local_picker'] = True
            implicit = not invite or body.get('from_tab') is True
            if not invite:
                latest = request.cookies.get(repeat_cookie)
                if latest:
                    try:
                        if personal_scope(mode, latest):
                            invite = options['local_invite'] = latest
                    except StudyError:
                        pass  # An expired or disabled invitation must not block the bare URL.
            if implicit and body.get('continue_previous') is not True:
                try:
                    switch = study.access.local_upgrade(
                        request.cookies.get(participant_prefix + mode, ''), invite)
                except StudyError as error:
                    if error.status != 401:
                        raise
                else:
                    if switch:
                        return jsonify(**switch, **options)
        try:
            token = participant_token(mode, invite)
            if token:
                return jsonify(view=study.view(mode, token), **options)
        except StudyError as error:
            if error.status != 401:
                raise
        personal = personal_scope(mode, invite)
        token = study.access.claim(mode, invite) if personal else None
        if token:
            return session_cookie(jsonify(view=study.view(mode, token), **options), mode, token, invite)
        response = jsonify(landing=study.landing(mode, invite), **options)
        if formal and not browser_nonce():
            signed = admission_signer.sign(secrets.token_urlsafe(32)).decode('ascii')
            response.set_cookie(admission_cookie, signed, httponly=True, secure=True,
                                samesite='Lax', max_age=180*86400, path='/p/formal/')
        return response

    @public.post('/p/<mode>/api/local-test/join')
    def join_live(mode):
        if not (live or study.local_picker) or not local_stage_one(mode):
            raise StudyError('此入口仅限本机实测。', 404)
        body = same_origin_json()
        if online and not body.get('test_group'):
            raise StudyError('请选择测试组别。')
        return enroll(mode, body, test_group=body.get('test_group'))

    @public.post('/p/<mode>/api/join')
    def join(mode):
        if live and not online:
            raise StudyError('请刷新后从本机实测入口开始。', 409)
        if online and local_stage_one(mode):
            raise StudyError('请在测试入口选择分组。', 409)
        body = same_origin_json()
        if online and 'test_group' in body:
            raise StudyError('普通实验入口不接受指定分组。', 403)
        if online and not formal:
            raise StudyError('请从在线导航或研究后台复制完整内测链接，选择组别后开始。', 403)
        if formal:
            with study.store.lock:
                return enroll(mode, body)
        return enroll(mode, body)

    def enroll(mode, body, **options):
        context = request.headers.get('X-Study-Invitation')
        if context and context != body.get('invite'):
            raise StudyError('邀请上下文不一致，请重新打开完整邀请链接。', 403)
        existing_token = participant_token(mode, body.get('invite'))
        if existing_token:
            try:
                existing = study.view(mode, existing_token)
            except StudyError as error:
                if error.status != 401:
                    raise
            else:
                return jsonify(view=existing)
        if local_stage_one(mode) and body.get('invite') == '':
            # A fresh browser visiting the local URL has no invitation fragment.
            with study.store.lock:
                record = study.mode_status(study.store.db, mode)
                if record['revision'] and study.landing(mode)['pilot']:
                    body['invite'] = record['invite']
        if formal:
            # Joining twice in two tabs or retrying a lost response must not consume a second slot.
            body['nonce'] = browser_nonce()
            if not body['nonce']:
                raise StudyError('请允许此网站使用 Cookie，重新打开邀请链接后继续。', 409)
        pid, code, token = study.join(mode, body, **options)
        view = study.view(mode, token)
        if view.get('two_stage'):
            response = jsonify(view=view)
        else:
            response = jsonify(view=view, resume={'id': pid, 'code': code, 'participant_code': view['participant_code']})
        return session_cookie(response, mode, token, body.get('invite'))

    @public.post('/p/<mode>/api/resume')
    def resume(mode):
        token = study.resume(mode, same_origin_json(), request.headers.get('X-Study-Invitation'))
        return session_cookie(jsonify(view=study.view(mode, token)), mode, token, request.headers.get('X-Study-Invitation'))

    @public.get('/p/<mode>/api/state')
    def state(mode):
        return jsonify(study.view(mode, participant_token(mode)))

    def completion_image(view):
        if view.get('phase') != 'done' or not (view.get('pilot') and view.get('two_stage')):
            raise StudyError('本次实验尚未完成。', 403)
        return send_from_directory(REWARD_DIR, 'reward-wechat.png', mimetype='image/png', conditional=False)

    @public.get('/p/<mode>/api/reward.png')
    def reward_image(mode):
        return completion_image(study.view(mode, participant_token(mode)))

    @public.post('/p/<mode>/api/action')
    def action(mode):
        return jsonify(study.action(mode, participant_token(mode), same_origin_json()))

    @public.get('/p/<mode>/api/image/<filename>')
    def participant_image(mode, filename):
        if not (IMAGE_FILE.fullmatch(filename) or SAFE.fullmatch(filename)):
            raise StudyError('找不到此图片。', 404)
        token = participant_token(mode)
        with study.store.lock:
            row = study.authenticate(study.store.db, mode, token)
            state = json.loads(row['data'])
            allowed=state['phase']=='main_image' or state.get('pilot') and state['phase'] in ('advice','compose','generate','survey')
            if not allowed or not image_allowed(state) or state.get('pause') or filename not in [
                    item for candidate in state['image']['rounds'] for item in candidate['files']]:
                raise StudyError('找不到此图片。', 404)
            folder = study.store.participant_path(row) / 'images'
        return send_from_directory(folder, filename)

    @admin.get('/')
    def admin_home():
        return redirect(ADMIN_PATH, code=302)

    @admin.get('/research/')
    def admin_page():
        return send_from_directory(WEB, 'research.html')

    @admin.get('/research/assets/<name>')
    def admin_assets(name):
        if name not in ('common.js', 'research.js', 'designer.js', 'participant.js', 'style.css','pilot.js','pilot.css','placement1221.png','pilot_admin.js','pilot_ratings.js'):
            raise StudyError('找不到此资源。', 404)
        return send_from_directory(WEB, name)

    @admin.post('/research/api/login')
    def login():
        key = same_origin_json().get('key')
        if valid_signature(ticket,key,90):
            response = jsonify(ok=True)
            response.set_cookie(shared_cookie,dashboard_signer.sign(b'operator').decode('ascii'),
                                httponly=True,secure=True,samesite='Strict',path=ADMIN_PATH,
                                max_age=ADMIN_SESSION_SECONDS)
            return response
        if not isinstance(key, str) or not TOKEN_FORMAT.fullmatch(key) or not hmac.compare_digest(key, study.store.admin_key):
            raise StudyError('后台访问密钥有误。', 403)
        response = jsonify(ok=True)
        cookie = signer.sign(admin_signature()).decode('ascii') if admin_host else admin_signature()
        response.set_cookie(admin_cookie, cookie, httponly=True, secure=request.is_secure,
                            samesite='Strict', path=ADMIN_PATH,
                            max_age=ADMIN_SESSION_SECONDS if admin_host else None)
        return response

    @admin.post('/research/api/logout')
    def logout():
        same_origin_json()
        response = jsonify(ok=True)
        response.delete_cookie(admin_cookie, path=ADMIN_PATH)
        if dashboard_signer:
            response.delete_cookie(shared_cookie, path=ADMIN_PATH, secure=True, httponly=True,samesite='Strict')
        return response

    @admin.get('/research/api/health')
    def health():
        return jsonify(health_payload())

    def health_payload():
        visible = dict(network)
        visible.pop('_probe_id', None)
        return dict(network=visible, data_path=str(study.store.root),
                    tasks={key: {'label': value[0], 'instructions': value[1]} for key, value in TASKS.items()})

    @admin.get('/research/api/<mode>/dashboard')
    def dashboard(mode):
        page = request.args.get('page', 'overview')
        if page not in ('overview', 'people', 'protocol', 'analysis'):
            raise StudyError('后台页面无效。')
        with study.store.lock:
            revision, _ = research.select(mode, request.args.get('revision'))
            settings = study.settings(mode, include_editor=page == 'protocol')
            if online and page in ('overview', 'protocol'):
                from .catalog import online_entry
                # Never add the internal tester credential to public network or health payloads.
                settings['entry_path'] = online_entry(network['online_mode'],
                                                       settings['invite'] if formal else online_tester)
            if page != 'protocol':
                settings.pop('saved_draft', None)
                settings.pop('draft', None)
                if settings['active']:
                    settings['active'].pop('protocol', None)
            payload = {'health': health_payload(), 'settings': settings, 'revision': revision}
            if page in ('overview', 'people'):
                payload['overview'] = research.overview(mode, revision)
            if page == 'analysis':
                payload['analysis'] = research.analysis(mode, revision)
            if page == 'overview':
                payload['invitations'] = study.access.list(mode, settings['active']['id']) if settings['active'] else []
            return jsonify(payload)

    @admin.post('/research/api/<mode>/invitations')
    def create_invitation(mode):
        if online or formal:
            raise StudyError('请在运行概览使用当前环境的统一入口。', 409)
        body = same_origin_json()
        return jsonify(study.access.create(mode, body.get('revision')))

    @admin.post('/research/api/<mode>/flow-inspect')
    def inspect_flow(mode):
        body = same_origin_json()
        with study.store.lock:
            settings = study.settings(mode, False)
            return jsonify(study.inspect_protocol(body.get('protocol', {}), settings['active']['protocol'] if settings['active'] else None))

    @admin.post('/research/api/<mode>/previews')
    def create_preview(mode):
        return jsonify(study.previews.create(mode, same_origin_json()))

    @admin.get('/research/api/<mode>/previews')
    def list_previews(mode):
        with study.store.lock:
            study.mode_status(study.store.db, mode)
        return jsonify(previews=study.previews.list(mode))

    @admin.get('/research/preview/<mode>/<ident>/')
    def preview_page(mode, ident):
        with study.previews.lock:
            study.previews.get(mode, ident)
        with open(os.path.join(WEB, 'participant.html'), encoding='utf-8') as stream:
            html = stream.read().replace('/assets/', '/research/assets/')
        return Response(html, mimetype='text/html')

    @admin.post('/research/preview/<mode>/<ident>/api/entry')
    def preview_entry(mode, ident):
        same_origin_json()
        with study.previews.lock:
            item = study.previews.get(mode, ident)
            return jsonify(view=item.view(mode, item.preview_meta['token']))

    @admin.get('/research/preview/<mode>/<ident>/api/state')
    def preview_state(mode, ident):
        with study.previews.lock:
            item = study.previews.get(mode, ident)
            return jsonify(item.view(mode, item.preview_meta['token']))

    @admin.get('/research/preview/pilot/<ident>/api/reward.png')
    def preview_reward(ident):
        with study.previews.lock:
            item = study.previews.get('pilot', ident)
            return completion_image(item.view('pilot', item.preview_meta['token']))

    @admin.post('/research/preview/<mode>/<ident>/api/action')
    def preview_action(mode, ident):
        body = same_origin_json()
        with study.previews.lock:
            item = study.previews.get(mode, ident)
            return jsonify(item.action(mode, item.preview_meta['token'], body))

    @admin.get('/research/preview/<mode>/<ident>/api/image/<filename>')
    def preview_image(mode,ident,filename):
        with study.previews.lock:
            item=study.previews.get(mode,ident)
            view=item.view(mode,item.preview_meta['token'])
            files=[h.get('file') for h in view.get('history',[])]+[view.get('final')]
            if not SAFE.fullmatch(filename) or filename not in files:
                raise StudyError('找不到此图片。',404)
            row=Research(item).participant(mode,item.preview_meta['participant'])
            return send_from_directory(item.store.participant_path(row)/'images',filename)

    @admin.post('/research/api/formal/resolve/<ident>' if formal else '/research/api/pilot/resolve/<ident>')
    def pilot_resolve(ident):
        b=same_origin_json()
        return jsonify(study.jobs.resolve(ident,b.get('reason'),b.get('decision')))

    @admin.post('/research/api/pilot/trials')
    def create_trial():
        return jsonify(study.jobs.trial(same_origin_json()))

    @admin.post('/research/api/formal/release-hold' if formal else '/research/api/pilot/release-hold')
    def release_hold():
        return jsonify(study.jobs.release(same_origin_json().get('scope')))

    @admin.get('/research/api/pilot/trials')
    def trials():
        with study.store.lock:
            db=study.store.db
            return jsonify(items=study.jobs.entries(db,None)[-50:][::-1],used=study.jobs.total(db,None),
                          holds=[h for h in study.jobs.holds(db) if h['scope']=='trials'])

    @admin.get('/research/api/pilot/trials/<filename>')
    def trial_image(filename):
        if not SAFE.fullmatch(filename):
            raise StudyError('无效文件。',404)
        return send_from_directory(study.store.root/'_api_tests',filename)

    @admin.get('/research/api/<mode>/previews/<ident>/raw.zip')
    def preview_archive(mode, ident):
        with study.previews.lock:
            item = study.previews.get(mode, ident)
            return zip_response(Research(item).raw_zip(mode, pid=item.preview_meta['participant']), 'preview-' + ident + '.zip')

    @admin.get('/research/api/<mode>/invitations')
    def list_invitations(mode):
        with study.store.lock:
            revision, _ = research.select(mode, request.args.get('revision'))
            try:
                offset = int(request.args.get('offset', 0))
                if not 0 <= offset <= 1_000_000:
                    raise ValueError()
            except ValueError as error:
                raise StudyError('邀请列表页码无效。') from error
            return jsonify(invitations=study.access.list(mode, revision, offset))

    @admin.post('/research/api/<mode>/person/<pid>/recover')
    def recover_person(mode, pid):
        body = same_origin_json()
        result = study.recovery.restore(mode, pid, body.get('expected_serial'), body.get('reason'))
        result['person'] = research.detail(mode, pid)
        result['overview'] = research.overview(mode, result['person']['progress']['revision'])
        return jsonify(result)

    @admin.post('/research/api/<mode>/person/<pid>/continue-link')
    def continuation_link(mode, pid):
        same_origin_json()
        return jsonify(study.access.create(mode, participant=pid))

    @admin.get('/research/api/<mode>/settings')
    def settings(mode):
        return jsonify(study.settings(mode))

    @admin.post('/research/api/<mode>/settings')
    def set_settings(mode):
        body=same_origin_json()
        if network.get('api_lab') and body.get('op')!='save_draft':
            raise StudyError('独立联调不开放发布和招募。',409)
        return jsonify(study.change_settings(mode,body))

    @admin.get('/research/api/<mode>/overview')
    def overview(mode):
        return jsonify(research.overview(mode, request.args.get('revision')))

    @admin.get('/research/api/<mode>/analysis')
    def analysis(mode):
        with study.store.lock:
            revision,_=research.select(mode,request.args.get('revision'))
            return jsonify(research.analysis(mode,revision))

    @admin.get('/research/api/<mode>/analysis.csv')
    def analysis_csv(mode):
        with study.store.lock:
            revision, _ = research.select(mode, request.args.get('revision'))
            data = research.analysis_csv(mode, revision)
            batch_id = study.store.revision(study.store.db, revision)['batch_id']
        return Response(data, mimetype='text/csv',
                        headers={'Content-Disposition': f'attachment; filename="{batch_id}-analysis.csv"'})

    @admin.get('/research/api/<mode>/person/<pid>')
    def person(mode, pid):
        return jsonify(research.detail(mode, pid))

    @admin.get('/research/api/<mode>/person/<pid>/image/<filename>')
    def person_image(mode, pid, filename):
        if not (IMAGE_FILE.fullmatch(filename) or SAFE.fullmatch(filename)):
            raise StudyError('找不到此图片。', 404)
        with study.store.lock:
            row = research.participant(mode, pid)
            folder = study.store.participant_path(row) / 'images'
        return send_from_directory(folder, filename)

    @admin.post('/research/api/folder')
    def open_folder():
        body = same_origin_json()
        mode, pid = body.get('mode'), body.get('id')
        path = study.store.root
        if pid:
            if not isinstance(pid, str) or not PID_FORMAT.fullmatch(pid):
                raise StudyError('参与者编号无效。')
            with study.store.lock:
                row = research.participant(mode, pid)
                path = study.store.participant_path(row)
        try:
            if os.name == 'nt':
                os.startfile(str(path))
            elif os.uname().sysname == 'Darwin':
                subprocess.Popen(['open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(['xdg-open', str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise StudyError(f'请在文件管理器中打开：{path}', 409) from error
        return jsonify(path=str(path))

    @admin.post('/research/api/sync')
    def sync_data():
        same_origin_json()
        study.store.sync_pending()
        with study.store.lock:
            return jsonify(errors=list(study.store.mirror_errors))

    def zip_response(stream, filename):
        response = send_file(stream, mimetype='application/zip', download_name=filename, as_attachment=True)
        response.call_on_close(stream.close)
        return response

    @admin.get('/research/api/<mode>/raw.zip')
    def raw_zip(mode):
        pid = request.args.get('id')
        stream = research.raw_zip(mode, request.args.get('revision'), pid)
        with study.store.lock:
            if pid:
                filename = research.participant(mode, pid)['participant_code']
            else:
                revision, _ = research.select(mode, request.args.get('revision'))
                filename = study.store.revision(study.store.db, revision)['batch_id'] + '-raw'
        return zip_response(stream, filename + '.zip')

    @admin.get('/research/api/<mode>/packet/<task>')
    def packet(mode, task):
        with study.store.lock:
            revision, _ = research.select(mode, request.args.get('revision'))
            stream = research.packet(mode, revision, task)
            batch_id = study.store.revision(study.store.db, revision)['batch_id']
        return zip_response(stream, batch_id + '-' + task + '-blind-packet.zip')

    @admin.post('/research/api/<mode>/ratings')
    def ratings(mode):
        body = same_origin_json()
        return jsonify(research.import_ratings(mode, request.args.get('revision'), body))

    if admin_host:
        participant_wsgi = public.wsgi_app

        def route_public_request(environ, start_response):
            path = environ.get('PATH_INFO', '')
            if path == ADMIN_PATH.rstrip('/') or path.startswith(ADMIN_PATH):
                return admin(environ, start_response)
            return participant_wsgi(environ, start_response)

        public.wsgi_app = route_public_request
    from . import pilot_ratings
    pilot_ratings.install(public, admin, study, network, same_origin_json)
    return public, admin
