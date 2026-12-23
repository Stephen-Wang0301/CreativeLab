"""Private DashScope transports. Never persist authorization headers or signed image URLs in study records."""

import ctypes
import json
import os
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

REFERENCE = 'cn-beijing.maas.qianwenaiapi.com'
SECRET = Path(__file__).resolve().parents[1] / 'private' / 'creative-pilot.dpapi'


def endpoint():
    # Local encrypted credentials are scoped to the endpoint supplied with them.
    ws = os.getenv('CREATIVELAB_WORKSPACE', '').strip()
    if ws:
        if not re.fullmatch(r'[a-z0-9-]{1,63}', ws):
            return '', 'async'
        return ws + '.cn-beijing.maas.aliyuncs.com', 'async'
    return REFERENCE, 'sync'


def credential():
    if os.getenv('CREATIVELAB_WORKSPACE'):
        return os.getenv('DASHSCOPE_API_KEY', '').strip()
    explicit = os.getenv('CREATIVELAB_REFERENCE_KEY', '').strip()
    if explicit:
        return explicit
    if os.name != 'nt':
        return ''
    # Windows DPAPI is per account. A desktop launch may have a different
    # profile from the account that first configured this computer.
    for path in (SECRET, SECRET.with_name('creative-pilot-local.dpapi')):
        if path.is_file():
            key = _unprotect(path)
            if key:
                return key
    return ''


def _unprotect(path):
    class Blob(ctypes.Structure):
        _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.c_void_p)]

    try:
        raw = path.read_bytes()
        buf = ctypes.create_string_buffer(raw)
        source, dest = Blob(len(raw), ctypes.addressof(buf)), Blob()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)
        ):
            return ''
        try:
            return ctypes.string_at(dest.data, dest.size).decode('ascii').strip()
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.data))
    except (OSError, ValueError):
        return ''


def request_body(model, prompt, seed, size):
    params = dict(prompt_extend=False, n=1, seed=seed, size=size, watermark=False)
    if model.startswith('qwen-image-'):
        params['enable_thinking'] = False
    return {
        'model': model,
        'input': {'messages': [{'role': 'user', 'content': [{'text': prompt}]}]},
        'parameters': params,
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Rejected(Exception):
    """Provider explicitly rejected the request."""


def error_kind(code, fallback):
    code = str(code).lower()
    if (
        'inappropriate' in code
        or 'datainspection' in code
        or 'data_inspection' in code
        or 'contentfilter' in code
    ):
        return 'content_review'
    if 'arrearage' in code or 'insufficient' in code or 'balance' in code:
        return 'account_balance'
    if 'throttl' in code or 'ratelimit' in code:
        return 'http_429'
    return fallback


def call(job):
    host, transport = endpoint()
    if host != job['host'] or not host or not credential():
        raise RuntimeError('configuration')
    headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + credential()}
    base = 'https://' + host + '/api/v1/'
    if job.get('external'):
        url = base + 'tasks/' + job['external']
        data = None
    else:
        path = 'multimodal-generation'
        if transport == 'async':
            path = 'image-generation'
            headers['X-DashScope-Async'] = 'enable'
        url = base + 'services/aigc/' + path + '/generation'
        data = json.dumps(job['body'], ensure_ascii=False).encode()
    try:
        req = urllib.request.Request(url, data, headers)
        with urllib.request.build_opener(NoRedirect).open(req, timeout=180 if data else 20) as response:
            result = json.loads(response.read(1024 * 1024))
    except urllib.error.HTTPError as exc:
        if data and exc.code in (400, 401, 402, 403, 404, 413, 422, 429):
            try:
                cause = json.loads(exc.read(65536)).get('code')
            except (ValueError, TypeError, AttributeError):
                cause = ''
            raise Rejected(error_kind(cause, 'http_' + str(exc.code))) from None
        raise
    out = result.get('output', {})
    request_id = str(result.get('request_id', ''))
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', request_id):
        request_id = ''
    if out.get('task_status') in ('FAILED', 'CANCELED'):
        raise Rejected(error_kind(out.get('code'), 'task_failed'))
    if out.get('task_status') in ('PENDING', 'RUNNING', 'QUEUED'):
        external = out.get('task_id', job.get('external'))
        if not isinstance(external, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', external):
            raise RuntimeError('task')
        return dict(request_id=request_id, external=external)
    for c in out.get('choices', []):
        for part in c.get('message', {}).get('content', []):
            if part.get('image'):
                rewritten = part.get('revised_prompt', out.get('revised_prompt'))
                return dict(
                    request_id=request_id,
                    url=part['image'],
                    revised_prompt=rewritten if isinstance(rewritten, str) else None,
                )
    for c in out.get('results', []):
        if c.get('url'):
            return dict(request_id=request_id, url=c['url'], revised_prompt=c.get('revised_prompt'))
    raise RuntimeError('missing_result')


def download(url):
    u = urllib.parse.urlsplit(url)
    if (
        u.scheme != 'https'
        or u.username
        or u.password
        or u.port not in (None, 443)
        or not re.fullmatch(
            r'[a-z0-9.-]+\.(?:aliyuncs\.com|alicdn\.com|qianwenaiapi\.com|dashscope\.com)', u.hostname or ''
        )
    ):
        raise ValueError('image_host')
    with urllib.request.build_opener(NoRedirect).open(url, timeout=40) as response:
        raw = response.read(20 * 1024 * 1024 + 1)
    if len(raw) > 20 * 1024 * 1024 or len(raw) < 64:
        raise ValueError('image_size')
    if raw.startswith(b'\x89PNG\r\n\x1a\n') and raw[12:16] == b'IHDR':
        w, h = struct.unpack('>II', raw[16:24])
        if not (0 < w <= 4096 and 0 < h <= 4096):
            raise ValueError('dimensions')
        p = 8
        dec = zlib.decompressobj()
        remaining = 135000000
        while p + 12 <= len(raw):
            n = struct.unpack('>I', raw[p : p + 4])[0]
            chunk = raw[p + 4 : p + 8 + n]
            if (
                p + 12 + n > len(raw)
                or zlib.crc32(chunk) != struct.unpack('>I', raw[p + 8 + n : p + 12 + n])[0]
            ):
                raise ValueError('image_crc')
            p += n + 12
            if chunk[:4] == b'IDAT':
                remaining -= len(dec.decompress(chunk[4:], remaining))
                if remaining <= 0:
                    raise ValueError('expanded_size')
            if chunk == b'IEND' and p == len(raw) and dec.eof:
                return 'png', raw
    if raw.startswith(b'\xff\xd8\xff') and raw.endswith(b'\xff\xd9') and b'\xff\xda' in raw:
        return 'jpg', raw
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP' and int.from_bytes(raw[4:8], 'little') + 8 == len(raw):
        return 'webp', raw
    raise ValueError('image_format')


def illustration(n):
    # No participant text, executable content, external references or provider calls.
    bg, pack, accent = [
        ('#f6dfbd', '#37594b', '#dd9d62'),
        ('#dfebe2', '#954932', '#d6a059'),
        ('#eed6c9', '#343d5d', '#ebb164'),
    ][n - 1]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 720" width="720" height="720">
    <defs><linearGradient id="l" x2=".9" y2=".8"><stop stop-color="#fff" stop-opacity=".7"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient></defs>
    <path fill="{bg}" d="M0 0h720v720H0z"/><path fill="{accent}" opacity=".4" d="M0 435h720v285H0z"/>
    <path fill="url(#l)" d="M0 0h500L0 615z"/><path fill="#fff" opacity=".25" d="M630 0h90v220L250 720H60z"/>
    <ellipse cx="379" cy="554" rx="270" ry="42" fill="#512d17" opacity=".14"/>
    <g transform="translate({(n-2)*34} 0)"><path fill="{pack}" d="M306 124h242l-7 42 28 347-20 33H303l-14-29 25-352z"/>
    <path fill="#fff" opacity=".23" d="M310 139h236v6H310zM308 162h234v3H308z"/>
    <path fill="#000" opacity=".12" d="M541 166l28 347-20 33-17-14z"/>
    <circle cx="428" cy="302" r="73" fill="{accent}"/><path fill="{pack}" d="M350 336l66-65 38 37 24-20 42 48z"/>
    <text x="428" y="422" text-anchor="middle" fill="white" font-family="serif" font-size="31" letter-spacing="5">COFFEE</text>
    <path d="M387 454h82" stroke="white" stroke-width="2"/></g>
    <ellipse cx="215" cy="551" rx="133" ry="36" fill="#fffaf3"/><ellipse cx="121" cy="485" rx="43" ry="33" stroke="#fffaf3" stroke-width="18" fill="none"/>
    <path fill="#f8f0df" d="M109 431q10 132 101 128t105-128z"/><ellipse cx="212" cy="431" rx="103" ry="30" fill="#fff"/>
    <ellipse cx="212" cy="433" rx="91" ry="22" fill="#854420"/><ellipse cx="214" cy="435" rx="79" ry="19" fill="#4d2d1f"/>
    <rect y="655" width="720" height="65" fill="#30291f" opacity=".8"/><text x="360" y="697" text-anchor="middle" font-size="23" fill="white">演示图 X{n} · 未调用生图服务</text></svg>'''.encode()
