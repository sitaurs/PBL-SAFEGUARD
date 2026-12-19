#!/usr/bin/env python3
"""SGSM: SafeGuard Management System, the developer console on the STB (M0 + parts of M1).

Runs next to the Edge Gateway (relay.py) and only talks to local services
and, when the inference link is enabled, the sbx server's admin API:

  relay   http://127.0.0.1:8081   /stats, /api/nodes, POST /api/nodes/<id>/desired|alarm|cmd
  sbx     https://<SBX_URL host>  /health, /api/admin/models, POST /api/admin/profile
  system  /proc, /sys, systemctl, journalctl (allowlisted services only)

Security (docs/handoff/RENCANA_SYSTEM_MANAGEMENT.md section 3.9): HTTPS (self-signed),
login with scrypt passwords, HttpOnly/Secure/SameSite=Strict session cookie,
CSRF header on every change, 10 failed logins per IP per 10 min, roles
owner/developer, audit log for every change, requests from the camera
access point (SGSM_BLOCK_NETS, default 10.42.0.0/24) refused. Secrets are
never returned by the API and are masked in logs shown in the UI.

The sandbox is never woken up by SGSM: its URL is only contacted while the
gateway's inference link is enabled (a stopped sandbox auto-resumes on any
request to its URL).

  python3 app.py                      run (settings from the environment, see sgsm.env.example)
  python3 app.py adduser NAME ROLE    create/replace a user, password read from stdin
"""
import asyncio
import ipaddress
import json
import logging
import os
import re
import shutil
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, web

import pipeline
from monitor import Sampler
from store import ROLES, SESSION_TTL_S, Store

# engine/temporal.py (P8-P10): the settings preview runs the decision engine's own filter
ENGINE_DIR = Path(os.environ.get('SGSM_ENGINE_DIR', str(Path(__file__).resolve().parent.parent / 'engine')))
sys.path.insert(0, str(ENGINE_DIR))
try:
    import temporal
except ImportError:  # SGSM still runs; only the simulation is unavailable
    temporal = None

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get('SGSM_PORT', '8443'))
DB = os.environ.get('SGSM_DB', str(HERE / 'sgsm.db'))
CERT, KEY = os.environ.get('SGSM_CERT', ''), os.environ.get('SGSM_KEY', '')
RELAY = os.environ.get('SGSM_RELAY', 'http://127.0.0.1:8081')
RELAY_ENV = Path(os.environ.get('SGSM_RELAY_ENV', '/opt/relay/relay.env'))
RELAY_SERVICE = os.environ.get('SGSM_RELAY_SERVICE', 'flint-relay')
RELAY_RESTART = os.environ.get('SGSM_RELAY_RESTART', f'systemctl restart {RELAY_SERVICE}').split()
SBX_ADMIN_TOKEN = os.environ.get('SBX_ADMIN_TOKEN', '')
BLOCK_NETS = [ipaddress.ip_network(n.strip()) for n in os.environ.get('SGSM_BLOCK_NETS', '10.42.0.0/24').split(',')
              if n.strip()]
SERVICES = [s.strip() for s in os.environ.get(
    'SGSM_SERVICES', 'flint-relay,safeguard-engine,stb-status,avahi-daemon,NetworkManager,chrony,sgsm').split(',')
    if s.strip()]
ENGINE = os.environ.get('SGSM_ENGINE', 'http://127.0.0.1:8082')
ENGINE_SESSIONS = Path(os.environ.get('SGSM_ENGINE_SESSIONS', str(ENGINE_DIR / 'sessions')))
SESSION_RE = re.compile(r'^[0-9]{8}-[0-9]{6}-[a-z0-9_-]{0,40}\.jsonl$')
RESTARTABLE = set(SERVICES) - {'sgsm', 'NetworkManager'}
LOGIN_LIMIT, LOGIN_WINDOW_S = 10, 600
STB_STATUS = os.environ.get('SGSM_STB_STATUS', 'http://10.42.0.1:8090')
OLED_FILE = Path(os.environ.get('SGSM_OLED_LAYOUT', '/opt/sgsm/oled.json'))
PIPELINE_FILE = Path(os.environ.get('SGSM_PIPELINE_FILE', str(Path(__file__).resolve().parent / 'pipeline.json')))
SBX_NAME = os.environ.get('SGSM_SBX_NAME', 'safeguard-infer-1')
SBX_ID = os.environ.get('SGSM_SBX_ID', '')
LEVEL = {'operator': 1, 'developer': 2, 'owner': 3}
FW_DIR = HERE / 'static'

log = logging.getLogger('sgsm')
SECRET_RE = [
    (re.compile(r'(rtmps?://[^/\s]+/)[^\s"\']+'), r'\1***'),
    (re.compile(r'\b((?:\d+-)?[a-z0-9]{3})[a-z0-9]*(\.sbx\.sandboxes-cloud\.docker\.com)', re.I), r'\1***\2'),
    (re.compile(r'(Bearer\s+)[A-Za-z0-9._~+/=-]+'), r'\1***'),
    (re.compile(r'((?:token|key|secret|password|pass)["\']?\s*[=:]\s*["\']?)[^\s"\',}]+', re.I), r'\1***'),
    (re.compile(r'\b[0-9a-f]{40,}\b'), '***'),
]


def redact(text):
    for pattern, repl in SECRET_RE:
        text = pattern.sub(repl, text)
    return text


def client_ip(request):
    return request.remote or ''


# ---------------------------------------------------------------- relay / sbx access
def relay_env():
    values = {}
    try:
        for line in RELAY_ENV.read_text().splitlines():
            key, sep, value = line.partition('=')
            if sep and key.strip() and not key.strip().startswith('#'):
                values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def sbx_base(env=None):
    """https base of the sbx server while the link is enabled, else None (never wake a stopped sandbox)."""
    url = (env or relay_env()).get('SBX_URL', '')
    if not url:
        return None
    parts = urlsplit(url)
    return f'{"https" if parts.scheme == "wss" else "http"}://{parts.netloc}'


async def relay_get(app, path, **params):
    async with app['http'].get(RELAY + path, params=params) as r:
        if r.status != 200:
            raise web.HTTPBadGateway(text=f'relay {path}: HTTP {r.status}')
        return await r.json()


async def sbx_call(app, method, path, body=None):
    base = sbx_base()
    if not base:
        raise web.HTTPConflict(text='link inferensi sedang dijeda (sandbox tidak dihubungi)')
    headers = {'Authorization': f'Bearer {SBX_ADMIN_TOKEN}'} if path.startswith('/api/admin') else {}
    async with app['http'].request(method, base + path, json=body, headers=headers,
                                   timeout=ClientTimeout(total=10)) as r:
        text = await r.text()
        if r.status >= 400:
            raise web.HTTPBadGateway(text=f'sbx {path}: HTTP {r.status} {text[:200]}')
        return json.loads(text) if text else {}


# ---------------------------------------------------------------- system
class SystemStats:
    def __init__(self):
        self.cpu_pct, self.prev = None, self.read_cpu()

    @staticmethod
    def read_cpu():
        with open('/proc/stat') as f:
            fields = [int(v) for v in f.readline().split()[1:]]
        return sum(fields[:8]), fields[3] + fields[4]

    async def loop(self):
        while True:
            await asyncio.sleep(5)
            total, idle = self.read_cpu()
            dt, di = total - self.prev[0], idle - self.prev[1]
            self.prev = (total, idle)
            self.cpu_pct = round(100 * (1 - di / dt), 1) if dt else None

    def snapshot(self):
        mem = {}
        with open('/proc/meminfo') as f:
            for line in f:
                key, value = line.split(':', 1)
                mem[key] = int(value.split()[0]) // 1024
        temp = None
        try:
            temp = round(int(Path('/sys/class/thermal/thermal_zone0/temp').read_text()) / 1000, 1)
        except (OSError, ValueError):
            pass
        disk = shutil.disk_usage('/')
        load = os.getloadavg()
        uptime = float(Path('/proc/uptime').read_text().split()[0])
        return {'cpu_pct': self.cpu_pct, 'load': [round(x, 2) for x in load], 'temp_c': temp,
                'mem_mb': {'total': mem.get('MemTotal'), 'available': mem.get('MemAvailable')},
                'disk_mb': {'total': disk.total // 2 ** 20, 'free': disk.free // 2 ** 20},
                'uptime_s': round(uptime), 'time': round(time.time())}


async def run(*args, timeout=10):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return 124, 'timeout'
    return proc.returncode, out.decode('utf-8', 'replace')


async def network_info():
    _, addr = await run('ip', '-br', 'addr')
    _, neigh = await run('ip', 'neigh', 'show', 'dev', 'wlan0')
    _, ntp = await run('timedatectl', 'show', '-p', 'NTPSynchronized', '--value')
    clients = [line.split()[0] for line in neigh.splitlines() if 'REACHABLE' in line or 'STALE' in line]
    return {'addresses': [line.split() for line in addr.splitlines() if line and not line.startswith('lo ')],
            'ap_clients': clients, 'ntp_synced': ntp.strip() == 'yes'}


async def services_state():
    out = {}
    for name in SERVICES:
        code, text = await run('systemctl', 'is-active', name)
        out[name] = text.strip() or str(code)
    return out


# ---------------------------------------------------------------- auth middleware
def blocked(ip):
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return any(addr in net for net in BLOCK_NETS)


@web.middleware
async def guard(request, handler):
    if blocked(client_ip(request)):
        raise web.HTTPForbidden(text='SGSM tidak bisa dibuka dari jaringan kamera')
    path = request.path
    if path.startswith('/api/') and path not in ('/api/login',):
        sess = request.app['store'].session(request.cookies.get('sgsm', ''))
        if sess is None:
            raise web.HTTPUnauthorized(text='login dulu')
        if request.method not in ('GET', 'HEAD') and request.headers.get('X-CSRF') != sess['csrf']:
            raise web.HTTPForbidden(text='csrf')
        request['sess'] = sess
    response = await handler(request)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Content-Security-Policy',
                                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'")
    return response


def need(request, role='developer'):
    if LEVEL.get(request['sess']['role'], 0) < LEVEL[role]:
        raise web.HTTPForbidden(text=f'perlu peran {role}')


def audit(request, action, target=None, detail=None, ok=True):
    sess = request.get('sess') or {}
    request.app['store'].audit(sess.get('user'), client_ip(request), action, target, detail, ok)


async def body_json(request):
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='json expected')
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='json object expected')
    return body


# ---------------------------------------------------------------- handlers
async def index(request):
    return web.FileResponse(FW_DIR / 'index.html', headers={'Cache-Control': 'no-store'})


async def login(request):
    app, ip, now = request.app, client_ip(request), time.time()
    tries = [t for t in app['logins'].get(ip, []) if now - t < LOGIN_WINDOW_S]
    if len(tries) >= LOGIN_LIMIT:
        raise web.HTTPTooManyRequests(text='terlalu banyak percobaan, tunggu 10 menit')
    body = await body_json(request)
    name, password = str(body.get('user', '')), str(body.get('password', ''))
    role = await asyncio.get_running_loop().run_in_executor(None, app['store'].check_password, name, password)
    if role is None:
        app['logins'][ip] = tries + [now]
        app['store'].audit(name or None, ip, 'login', ok=False)
        raise web.HTTPUnauthorized(text='user atau password salah')
    token, csrf = app['store'].new_session(name, ip)
    app['store'].audit(name, ip, 'login')
    response = web.json_response({'user': name, 'role': role, 'csrf': csrf})
    response.set_cookie('sgsm', token, max_age=SESSION_TTL_S, httponly=True, secure=True, samesite='Strict')
    return response


async def logout(request):
    request.app['store'].end_session(request.cookies.get('sgsm', ''))
    audit(request, 'logout')
    response = web.json_response({'ok': True})
    response.del_cookie('sgsm')
    return response


async def me(request):
    s = request['sess']
    return web.json_response({'user': s['user'], 'role': s['role'], 'csrf': s['csrf']})


async def change_password(request):
    body = await body_json(request)
    s = request['sess']
    store = request.app['store']
    if store.check_password(s['user'], str(body.get('old', ''))) is None:
        audit(request, 'password', s['user'], ok=False)
        raise web.HTTPForbidden(text='password lama salah')
    try:
        store.set_user(s['user'], str(body.get('new', '')), s['role'])
    except ValueError as error:
        raise web.HTTPBadRequest(text=str(error))
    audit(request, 'password', s['user'])
    return web.json_response({'ok': True, 'note': 'login ulang'})


async def overview(request):
    app = request.app
    stats, nodes = await relay_get(app, '/stats'), await relay_get(app, '/api/nodes')
    env = relay_env()
    sbx = {'link': 'aktif' if sbx_base(env) else 'dijeda', 'mode': env.get('RELAY_MODE'),
           'host': redact(urlsplit(env.get('SBX_URL') or env.get('SBX_URL_PAUSED', '')).netloc)}
    if sbx_base(env):
        try:
            sbx['health'] = await sbx_call(app, 'GET', '/health')
        except web.HTTPException as error:
            sbx['error'] = error.text
    return web.json_response({'relay': stats, 'nodes': nodes, 'system': app['sys'].snapshot(),
                              'services': await services_state(), 'sbx': sbx})


async def node_action(request):
    what, node = request.match_info['what'], request.match_info['node']
    if what not in ('desired', 'alarm', 'cmd'):
        raise web.HTTPNotFound()
    need(request, 'operator' if what == 'alarm' else 'developer')
    body = await body_json(request)
    async with request.app['http'].post(f'{RELAY}/api/nodes/{node}/{what}', json=body) as r:
        text = await r.text()
        ok = r.status == 200
    audit(request, f'node.{what}', node, body, ok)
    if not ok:
        raise web.HTTPBadRequest(text=f'relay: {text[:300]}')
    return web.json_response(json.loads(text))


async def system(request):
    return web.json_response({'system': request.app['sys'].snapshot(), 'network': await network_info(),
                              'services': await services_state()})


async def service_logs(request):
    name = request.match_info['name']
    if name not in SERVICES:
        raise web.HTTPNotFound(text='service tidak ada di daftar')
    n = max(10, min(500, int(request.query.get('n', '120'))))
    _, text = await run('journalctl', '-u', name, '-n', str(n), '--no-pager', '-o', 'short-iso', timeout=15)
    return web.json_response({'service': name, 'lines': [redact(line) for line in text.splitlines()]})


async def service_restart(request):
    need(request, 'owner')
    name = request.match_info['name']
    if name not in RESTARTABLE:
        raise web.HTTPForbidden(text='service ini tidak boleh di-restart dari SGSM')
    code, text = await run('systemctl', 'restart', name, timeout=60)
    audit(request, 'service.restart', name, None, code == 0)
    if code != 0:
        raise web.HTTPBadGateway(text=redact(text[-300:]))
    return web.json_response({'ok': True})


async def inference(request):
    app = request.app
    env = relay_env()
    stats = await relay_get(app, '/stats')
    out = {'mode': env.get('RELAY_MODE'), 'link': 'aktif' if sbx_base(env) else 'dijeda',
           'host': redact(urlsplit(env.get('SBX_URL') or env.get('SBX_URL_PAUSED', '')).netloc),
           'links': stats.get('infer', {}), 'admin_token': bool(SBX_ADMIN_TOKEN)}
    if sbx_base(env):
        try:
            out['health'] = await sbx_call(app, 'GET', '/health')
            out['models'] = await sbx_call(app, 'GET', '/api/admin/models')
        except web.HTTPException as error:
            out['error'] = error.text
    return web.json_response(out)


async def inference_link(request):
    """Pause / resume the gateway's link to sbx (SBX_URL <-> SBX_URL_PAUSED in relay.env) and restart the relay."""
    need(request, 'owner')
    body = await body_json(request)
    enable = bool(body.get('enabled'))
    text = RELAY_ENV.read_text()
    if enable:
        new = re.sub(r'^SBX_URL_PAUSED=', 'SBX_URL=', text, flags=re.M)
    else:
        new = re.sub(r'^SBX_URL=', 'SBX_URL_PAUSED=', text, flags=re.M)
    if new != text:
        tmp = RELAY_ENV.with_suffix('.tmp')
        tmp.write_text(new)
        os.chmod(tmp, 0o600)
        os.replace(tmp, RELAY_ENV)
        code, out = await run(*RELAY_RESTART, timeout=60)
        if code != 0:  # put the old file back so the relay and the file agree
            tmp.write_text(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, RELAY_ENV)
            audit(request, 'inference.link', 'sbx', {'enabled': enable}, False)
            raise web.HTTPBadGateway(text='restart relay gagal: ' + redact(out[-300:]))
    audit(request, 'inference.link', 'sbx', {'enabled': enable})
    return web.json_response({'ok': True, 'link': 'aktif' if enable else 'dijeda', 'changed': new != text})


async def model_profile(request):
    need(request, 'developer')
    body = await body_json(request)
    camera, profile = str(body.get('camera') or ''), body.get('profile')
    try:
        result = await sbx_call(request.app, 'POST', '/api/admin/profile', {'camera': camera, 'profile': profile})
    except web.HTTPException as error:
        audit(request, 'model.profile', camera, {'profile': profile}, False)
        raise error
    audit(request, 'model.profile', camera, {'profile': profile})
    return web.json_response(result)


async def model_forget(request):
    need(request, 'developer')
    body = await body_json(request)
    camera = str(body.get('camera') or '')
    result = await sbx_call(request.app, 'POST', '/api/admin/forget', {'camera': camera})
    audit(request, 'model.forget', camera)
    return web.json_response(result)


# ---------------------------------------------------------------- live data
async def live(request):
    return web.json_response(request.app['sampler'].live)


async def camera_preview(request):
    """Authenticated copy of a cached STB JPEG; never contacts camera or sandbox."""
    camera = quote(request.match_info['camera'], safe='')
    headers = {}
    if request.headers.get('If-None-Match'):
        headers['If-None-Match'] = request.headers['If-None-Match']
    try:
        async with request.app['http'].get(f'{RELAY}/api/preview/{camera}', headers=headers,
                                          params={'raw': '1'} if request.query.get('raw') == '1' else {},
                                          timeout=ClientTimeout(total=3)) as r:
            out = {k: r.headers[k] for k in ('ETag', 'X-Frame-Received-At', 'X-Frame-Age',
                                           'X-Frame-Processing', 'X-Frame-Sensor') if k in r.headers}
            out['Cache-Control'] = 'no-store'
            if r.status == 304:
                return web.Response(status=304, headers=out)
            if r.status in (404, 503):
                return web.Response(status=r.status, text='kamera tidak tersambung' if r.status == 404
                                    else 'menunggu frame kamera', headers=out)
            if r.status != 200 or r.content_type != 'image/jpeg':
                raise web.HTTPBadGateway(text='preview STB tidak tersedia')
            body = bytearray()
            async for chunk in r.content.iter_chunked(65536):
                if len(body) + len(chunk) > 1 << 20:
                    raise web.HTTPBadGateway(text='ukuran preview STB tidak valid')
                body.extend(chunk)
            return web.Response(body=body, content_type='image/jpeg', headers=out)
    except (ClientError, OSError, asyncio.TimeoutError):
        raise web.HTTPBadGateway(text='preview STB tidak terjangkau')


async def stream(request):
    """Server-sent events: the live snapshot every second (plus a comment every 15 s as keep-alive)."""
    sampler = request.app['sampler']
    response = web.StreamResponse(headers={'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store',
                                           'X-Accel-Buffering': 'no'})
    await response.prepare(request)
    last_ping = time.monotonic()
    try:
        if sampler.live:
            await response.write(b'data: ' + json.dumps(sampler.live, separators=(',', ':')).encode() + b'\n\n')
        while True:
            event = sampler.changed
            try:
                await asyncio.wait_for(event.wait(), 15)
                await response.write(b'data: ' + json.dumps(sampler.live, separators=(',', ':')).encode() + b'\n\n')
            except asyncio.TimeoutError:
                pass
            if time.monotonic() - last_ping > 15:
                last_ping = time.monotonic()
                await response.write(b': ping\n\n')
            if request.app['store'].session(request.cookies.get('sgsm', '')) is None:
                break  # logged out / expired: stop streaming
    except (ConnectionResetError, asyncio.CancelledError, RuntimeError):
        pass
    return response


async def history(request):
    keys = [k for k in request.query.get('keys', '').split(',') if k][:40]
    seconds = max(60, min(7 * 86400, int(request.query.get('s', '900'))))
    data = request.app['sampler'].history(keys, seconds)
    return web.json_response({'seconds': seconds, 'step': 1 if seconds <= 900 else 60, 'series': data})


async def alarms_mute_all(request):
    need(request, 'operator')
    cams = [c for c in request.app['sampler'].live.get('cams', []) if c.get('online') and c.get('alarm')]
    done = []
    for c in cams:
        async with request.app['http'].post(f'{RELAY}/api/nodes/{c["mac"]}/alarm', json={'action': 'mute'}) as r:
            if r.status == 200:
                done.append(c['id'])
    audit(request, 'alarm.mute_all', ','.join(done) or '-')
    return web.json_response({'muted': done})


async def alarm_mode(request):
    if request.method == 'GET':
        try:
            return web.json_response(await relay_get(request.app, '/api/alarms/mode'))
        except (ClientError, OSError, asyncio.TimeoutError, ValueError):
            raise web.HTTPBadGateway(text='Gateway belum terhubung. Status silent belum dapat dipastikan.') from None
    need(request, 'operator')
    body = await body_json(request)
    if not isinstance(body, dict) or set(body) != {'silent'} or type(body['silent']) is not bool:
        raise web.HTTPBadRequest(text='silent harus boolean')
    try:
        async with request.app['http'].post(RELAY + '/api/alarms/mode', json=body) as response:
            if response.status != 200:
                raise web.HTTPBadGateway(text='Mode silent belum dapat disimpan di gateway.')
            result = await response.json()
    except (ClientError, OSError, asyncio.TimeoutError, ValueError):
        raise web.HTTPBadGateway(text='Gateway belum terhubung. Status silent belum dapat dipastikan.') from None
    audit(request, 'alarm.silent', 'all-cameras', body)
    return web.json_response(result)


# ---------------------------------------------------------------- sandbox identity
async def sandbox(request):
    env = relay_env()
    url = env.get('SBX_URL') or env.get('SBX_URL_PAUSED', '')
    host = urlsplit(url).netloc
    sid = SBX_ID or (('sbx_' + host.split('-', 1)[1].split('.')[0]) if host.startswith('8080-') else '')
    return web.json_response({'name': SBX_NAME, 'id': (sid[:10] + '***') if sid else None,  # the ID spells the URL
                              'link': 'aktif' if env.get('SBX_URL') else 'dijeda', 'host_masked': redact(host),
                              'why_masked': 'URL sandbox bisa membangunkan sandbox yang berhenti (dan ditagih) '
                                            'kalau dibuka siapa saja, jadi hanya owner yang bisa melihatnya.'})


async def sandbox_url(request):
    need(request, 'owner')
    env = relay_env()
    url = env.get('SBX_URL') or env.get('SBX_URL_PAUSED', '')
    host = urlsplit(url).netloc
    audit(request, 'sandbox.url', SBX_NAME)
    sid = SBX_ID or (('sbx_' + host.split('-', 1)[1].split('.')[0]) if host.startswith('8080-') else None)
    return web.json_response({'viewer': f'https://{host}/' if host else None, 'camera_ws': url or None, 'id': sid})


# ---------------------------------------------------------------- STB OLED layout
async def stb_status(app, method, path, body=None):
    try:
        async with app['http'].request(method, STB_STATUS + path, json=body, timeout=ClientTimeout(total=5)) as r:
            data = await r.json(content_type=None)
            if r.status != 200:
                raise web.HTTPBadRequest(text=data.get('error', f'stb-status HTTP {r.status}'))
            return data
    except (OSError, asyncio.TimeoutError, ValueError) as error:
        raise web.HTTPBadGateway(text=f'stb-status tidak menjawab ({type(error).__name__})')


async def oled_get(request):
    app = request.app
    catalog = await stb_status(app, 'GET', '/oled/catalog')
    try:
        layout = json.loads(OLED_FILE.read_text())
        saved = True
    except (OSError, ValueError):
        layout, saved = catalog['default'], False
    seen = await stb_status(app, 'GET', '/oled/seen')
    return web.json_response({'layout': layout, 'saved': saved, 'catalog': catalog, 'seen': seen,
                              'history': app['store'].kv_get('oled.history', [])})


async def oled_preview(request):
    body = await body_json(request)
    return web.json_response(await stb_status(request.app, 'POST', '/oled/preview', body))


async def oled_save(request):
    need(request, 'developer')
    body = await body_json(request)
    await stb_status(request.app, 'POST', '/oled/preview', body)  # validates (400 with the reason)
    store = request.app['store']
    old = None
    try:
        old = json.loads(OLED_FILE.read_text())
    except (OSError, ValueError):
        pass
    if old:
        hist = store.kv_get('oled.history', [])
        hist.insert(0, {'t': time.time(), 'user': request['sess']['user'], 'layout': old})
        store.kv_set('oled.history', hist[:10])
    tmp = OLED_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps(body, indent=1))
    os.replace(tmp, OLED_FILE)
    audit(request, 'oled.save', 'stb-monitor', {'pages': len(body.get('pages', []))})
    return web.json_response({'ok': True})


async def oled_reset(request):
    need(request, 'developer')
    try:
        OLED_FILE.unlink()
    except FileNotFoundError:
        pass
    audit(request, 'oled.reset', 'stb-monitor')
    return web.json_response({'ok': True})


async def audit_list(request):
    return web.json_response(request.app['store'].audit_list(int(request.query.get('limit', '200'))))


async def users(request):
    need(request, 'owner')
    return web.json_response(request.app['store'].users())


async def user_set(request):
    need(request, 'owner')
    body = await body_json(request)
    name, role = str(body.get('name', '')).strip(), str(body.get('role', ''))
    if not re.fullmatch(r'[a-z0-9_.-]{3,32}', name):
        raise web.HTTPBadRequest(text='nama: 3-32 huruf kecil/angka/_.-')
    try:
        request.app['store'].set_user(name, str(body.get('password', '')), role)
    except ValueError as error:
        raise web.HTTPBadRequest(text=str(error))
    audit(request, 'user.set', name, {'role': role})
    return web.json_response({'ok': True})


# ---------------------------------------------------------------- decision engine (engine/service.py)
async def engine_call(app, method, path, body=None, params=None):
    try:
        async with app['http'].request(method, ENGINE + path, json=body, params=params,
                                       timeout=ClientTimeout(total=3)) as r:
            text = await r.text()
            if r.status >= 400:
                raise web.HTTPBadGateway(text=f'engine {path}: HTTP {r.status} {text[:200]}')
            return json.loads(text) if text else {}
    except (OSError, asyncio.TimeoutError) as error:
        raise web.HTTPServiceUnavailable(text=f'decision engine tidak berjalan ({type(error).__name__})')


async def engine_state(request):
    return web.json_response(await engine_call(request.app, 'GET', '/state'))


async def engine_incidents(request):
    limit = max(1, min(500, int(request.query.get('limit', '50'))))
    return web.json_response(await engine_call(request.app, 'GET', '/incidents', params={'limit': limit}))


async def engine_record(request):
    need(request, 'developer')
    body = await body_json(request)
    on, label = bool(body.get('on')), str(body.get('label') or 'sesi')[:40]
    result = await engine_call(request.app, 'POST', '/record', {'on': on, 'label': label})
    audit(request, 'engine.record', label if on else result.get('file'), {'on': on})
    return web.json_response(result)


async def engine_recordings(request):
    return web.json_response(await engine_call(request.app, 'GET', '/recordings'))


async def engine_recording_file(request):
    need(request, 'developer')
    name = request.match_info['name']
    if os.environ.get('SGSM_ENGINE_LOCATION') == 'sbx':
        if not SESSION_RE.fullmatch(name):
            raise web.HTTPNotFound()
        async with request.app['http'].get(ENGINE + '/recordings/' + name,
                timeout=ClientTimeout(total=None, sock_read=15)) as upstream:
            if upstream.status != 200:
                raise web.HTTPNotFound()
            response = web.StreamResponse(headers={'Content-Type': 'application/x-ndjson',
                'Content-Disposition': f'attachment; filename="{name}"'})
            await response.prepare(request)
            async for chunk in upstream.content.iter_chunked(65536):
                await response.write(chunk)
            return response
    path = ENGINE_SESSIONS / name
    if not SESSION_RE.match(name) or not path.is_file():
        raise web.HTTPNotFound(text='rekaman tidak ada')
    audit(request, 'engine.download', name)
    return web.FileResponse(path, headers={'Content-Disposition': f'attachment; filename="{name}"'})


# ---------------------------------------------------------------- pre & post-processing settings
SENSOR_KEYS = ('banding', 'ae_level', 'gainceiling', 'aec2', 'wb_mode', 'lenc')  # pipeline 'sensor.*' = firmware names


def fw_at_least(fw, want=(2, 1)):
    try:
        return tuple(int(x) for x in str(fw).split('.')[:2]) >= want
    except ValueError:
        return False


def nodes_by_id(app):
    return {n.get('id'): {**n, 'mac': mac} for mac, n in (app['sampler'].slow.get('nodes') or {}).items() if n.get('id')}


def known_cameras(app):
    live = {c['id']: c for c in (app['sampler'].live.get('cams') or []) if c.get('id')}
    nodes = nodes_by_id(app)
    sbx = {c['id']: c for c in ((app['sampler'].slow.get('sbx') or {}).get('cameras') or []) if c.get('id')}
    ids = sorted(set(live) | set(sbx) | set(app['pipeline'].data()['cameras']))
    out = []
    for cam in ids:
        l, s = live.get(cam, {}), sbx.get(cam)
        n = nodes.get(cam, {})
        out.append({'id': cam, 'online': bool(l.get('online')), 'fw': l.get('fw') or n.get('fw'),
                    'sensor': l.get('sensor') or n.get('sensor'), 'applied': n.get('applied'),
                    'sensor_sent': (n.get('desired') or {}).get('sensor'), 'sensor_pending': bool(n.get('pending')),
                    'reported': None if not s else {
                        'framesize': s.get('framesize'), 'quality': s.get('quality'), 'mode': s.get('mode'),
                        'fps': s.get('manual_fps') if s.get('mode') == 'manual' else s.get('auto_max'),
                        'now_fps': s.get('fps'), 'online': s.get('online')}})
    return out


async def pipeline_get(request):
    app = request.app
    pipe = app['pipeline']
    stats = app['sampler'].slow.get('sbx') or {}
    engine = {'running': False, 'file': str(PIPELINE_FILE)}
    try:
        st = await engine_call(app, 'GET', '/state')
        engine.update(running=True, settings_version=st.get('settings_version'), alarms=st.get('alarms'))
    except web.HTTPException:
        pass
    return web.json_response({
        'schema': pipeline.schema(), 'data': pipe.data(), 'cameras': known_cameras(app),
        'detect_reported': (stats.get('server') or {}).get('detect'), 'link': 'aktif' if sbx_base() else 'dijeda',
        'sync': app['pipeline_sync'], 'nodes_sync': app.get('pipeline_nodes') or {}, 'history': pipe.history(),
        'simulation': temporal is not None,
        'scenarios': {k: v['label'] for k, v in (temporal.SCENARIOS if temporal else {}).items()},
        'engine': engine,
    })


async def pipeline_save(request):
    need(request, 'developer')
    body = await body_json(request)
    scope = str(body.get('scope') or 'global')
    set_, unset = body.get('set') or {}, body.get('unset') or []
    if not isinstance(set_, dict) or not isinstance(unset, list):
        raise web.HTTPBadRequest(text='set: object, unset: list')
    cams = [c['id'] for c in known_cameras(request.app)]
    try:
        _, changed = request.app['pipeline'].change(scope, set_, unset, request['sess']['user'], cams)
    except pipeline.Invalid as error:
        raise web.HTTPBadRequest(text=str(error))
    audit(request, 'pipeline.save', scope, {'keys': changed})
    request.app['pipeline_kick'].set()
    now = sorted({pipeline.FIELDS[k]['applies'] for k in changed})
    return web.json_response({'ok': True, 'changed': changed, 'applies': now})


async def pipeline_preset(request):
    need(request, 'developer')
    body = await body_json(request)
    scope, name = str(body.get('scope') or 'global'), str(body.get('preset') or '')
    preset = pipeline.PRESETS.get(name)
    if preset is None:
        raise web.HTTPBadRequest(text='preset tidak dikenal')
    cams = [c['id'] for c in known_cameras(request.app)]
    if name == 'standar':  # back to the defaults / the global values
        set_, unset = {}, list(pipeline.PRESET_KEYS)
    else:
        set_, unset = {k: v for k, v in pipeline.schema()['presets'][name]['values'].items()}, []
    try:
        _, changed = request.app['pipeline'].change(scope, set_, unset, request['sess']['user'], cams)
    except pipeline.Invalid as error:
        raise web.HTTPBadRequest(text=str(error))
    audit(request, 'pipeline.preset', scope, {'preset': name, 'keys': len(changed)})
    return web.json_response({'ok': True, 'changed': changed})


async def pipeline_restore(request):
    need(request, 'developer')
    body = await body_json(request)
    try:
        request.app['pipeline'].restore(int(body.get('index', -1)), request['sess']['user'],
                                        [c['id'] for c in known_cameras(request.app)])
    except (pipeline.Invalid, TypeError, ValueError) as error:
        raise web.HTTPBadRequest(text=str(error))
    audit(request, 'pipeline.restore', 'global', {'index': body.get('index')})
    request.app['pipeline_kick'].set()
    return web.json_response({'ok': True})


async def pipeline_simulate(request):
    """Runs the engine's temporal filter (engine/temporal.py) on a synthetic stream with the given settings."""
    if temporal is None:
        raise web.HTTPServiceUnavailable(text='modul engine/temporal.py tidak ditemukan di STB')
    body = await body_json(request)
    scope = str(body.get('scope') or 'global')
    pipe = request.app['pipeline']
    eff = pipe.effective(None if scope == 'global' else scope)
    fallback = pipeline.DEFAULTS if scope == 'global' else pipe.effective()  # a removed value: default / global
    try:
        values = body.get('values') or {}
        if not isinstance(values, dict):
            raise pipeline.Invalid('values: object')
        for key, value in values.items():  # unsaved values from the form
            v = pipeline.coerce(key, value)
            eff[key] = fallback[key] if v is None else v
        kind = body.get('kind') if body.get('kind') in temporal.KINDS else 'helmet'
        scenario = body.get('scenario') if body.get('scenario') in temporal.SCENARIOS else 'lepas'
        fps = min(20.0, max(0.2, float(body.get('fps', 15))))
        error_pct = min(40.0, max(0.0, float(body.get('error_pct', 5))))
        unknown_pct = min(40.0, max(0.0, float(body.get('unknown_pct', 5))))
        seed = int(body.get('seed', 1)) % 10000
    except pipeline.Invalid as error:
        raise web.HTTPBadRequest(text=str(error))
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text='angka simulasi tidak valid')
    problems = pipeline.cross_check(eff)
    cfg = pipeline.nested(eff)['temporal']
    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(None, lambda: temporal.simulate(cfg, kind, fps, scenario, error_pct,
                                                                        unknown_pct, seed))
    result['estimate'] = {k: temporal.estimate(cfg, k) for k in temporal.KINDS}
    result['problems'] = problems
    return web.json_response(result)


async def sync_node_sensors(app, now, last):
    """Camera sensor settings (pipeline 'sensor.*') -> gateway desired of every node on firmware 2.1+.

    The gateway keeps the desired settings and pushes them when the node (re)connects; this only has to
    set them when they differ. Nodes on 2.0.x are skipped (they ignore the settings)."""
    pipe, sent, old = app['pipeline'], [], []
    for cam, node in nodes_by_id(app).items():
        if not fw_at_least(node.get('fw')):
            old.append(cam)
            continue
        eff = pipe.effective(cam)
        want = {k: eff[f'sensor.{k}'] for k in SENSOR_KEYS}
        have = (node.get('desired') or {}).get('sensor') or {}
        if any(have.get(k) != v for k, v in want.items()) and now - last.get('node:' + cam, 0) > 15:
            last['node:' + cam] = now
            async with app['http'].post(f'{RELAY}/api/nodes/{node["mac"]}/desired', json={'sensor': want}) as r:
                if r.status != 200:
                    raise RuntimeError(f'{cam}: HTTP {r.status} {(await r.text())[:120]}')
            sent.append(cam)
            log.info('sensor settings -> %s: %s', cam, want)
    parts = []
    if sent:
        parts.append('dikirim ke ' + ', '.join(sent))
    if old:
        parts.append('firmware lama (belum 2.1): ' + ', '.join(old))
    return '; '.join(parts) or 'node sesuai setelan'


async def pipeline_sync_loop(app):
    """Desired (SGSM) vs reported (sbx admin stats): push detection options and camera frame settings."""
    state = app['pipeline_sync']
    last = {}
    while True:
        try:
            await asyncio.wait_for(app['pipeline_kick'].wait(), 5)
            last.clear()  # a fresh save is pushed right away
        except asyncio.TimeoutError:
            pass
        app['pipeline_kick'].clear()
        now = time.time()
        try:
            node_note = await sync_node_sensors(app, now, last)
            app['pipeline_nodes'] = {'t': now, 'msg': node_note}
        except Exception as error:  # noqa: BLE001
            app['pipeline_nodes'] = {'t': now, 'msg': 'gagal kirim ke node: ' + redact(str(error))[:160]}
        try:
            if not sbx_base():
                state.update(t=now, ok=None, msg='link dijeda: sbx tidak dihubungi, setelan dikirim saat link aktif')
                continue
            stats = app['sampler'].slow.get('sbx') or {}
            if not stats.get('ok'):
                state.update(t=now, ok=False, msg='menunggu statistik sbx')
                continue
            have = (stats.get('server') or {}).get('detect')
            if have is None:
                state.update(t=now, ok=False, msg='server sbx versi lama: belum punya /api/admin/detect')
                continue
            pipe, pushed = app['pipeline'], []
            eff = pipe.effective()
            want = {'conf': eff['sbx.conf'], 'iou': eff['sbx.iou'], 'sharp': eff['sbx.sharp']}
            if any(have.get(k) != v for k, v in want.items()) and now - last.get('*', 0) > 15:
                last['*'] = now
                await sbx_call(app, 'POST', '/api/admin/detect', want)
                pushed.append('deteksi')
            for cam in stats.get('cameras') or []:
                if not cam.get('online'):
                    continue
                ce = pipe.effective(cam['id'])
                desired = {k: ce[f'frame.{k}'] for k in ('framesize', 'quality', 'mode', 'fps')
                           if ce[f'frame.{k}'] is not None}
                if not desired:
                    continue
                mode = desired.get('mode', cam.get('mode'))
                current = {'framesize': cam.get('framesize'), 'quality': cam.get('quality'), 'mode': cam.get('mode'),
                           'fps': cam.get('manual_fps') if mode == 'manual' else cam.get('auto_max')}
                if any(current.get(k) != v for k, v in desired.items()) and now - last.get(cam['id'], 0) > 15:
                    last[cam['id']] = now
                    await sbx_call(app, 'POST', '/api/admin/camera', {'camera': cam['id'], **desired})
                    pushed.append(cam['id'])
            state.update(t=now, ok=True, msg=('dikirim ke sbx: ' + ', '.join(pushed)) if pushed else 'sbx sesuai setelan')
            if pushed:
                log.info('pipeline pushed to sbx: %s', pushed)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - report, keep looping
            state.update(t=now, ok=False, msg=redact(getattr(error, 'text', None) or str(error))[:200])


# ---------------------------------------------------------------- app
async def on_startup(app):
    app['http'] = ClientSession(timeout=ClientTimeout(total=10))
    app['sampler'] = Sampler(app['store'], app['sys'], RELAY, relay_env,
                             lambda method, path, body=None: sbx_call(app, method, path, body), SERVICES)
    loop = asyncio.get_running_loop()
    app['pipeline_kick'] = asyncio.Event()
    try:
        app['pipeline'].write()
    except OSError as error:
        log.warning('pipeline file not written: %s', error)
    app['tasks'] = [loop.create_task(app['sys'].loop()), loop.create_task(app['sampler'].loop(app['http'])),
                    loop.create_task(pipeline_sync_loop(app))]


async def on_cleanup(app):
    for task in app['tasks']:
        task.cancel()
    await app['http'].close()


def make_app(store=None):
    app = web.Application(middlewares=[guard], client_max_size=1 << 20)
    app['store'] = store or Store(DB)
    app['sys'] = SystemStats()
    app['logins'] = {}
    app['pipeline'] = pipeline.Pipeline(app['store'], PIPELINE_FILE)
    app['pipeline_sync'] = {'t': None, 'ok': None, 'msg': 'belum dicek'}
    app.add_routes([
        web.get('/', index), web.static('/static', FW_DIR),
        web.get('/favicon.ico', lambda _: web.Response(status=204)),
        web.post('/api/login', login), web.post('/api/logout', logout), web.get('/api/me', me),
        web.post('/api/me/password', change_password),
        web.get('/api/overview', overview), web.post('/api/nodes/{node}/{what}', node_action),
        web.get('/api/system', system), web.get('/api/services/{name}/logs', service_logs),
        web.post('/api/services/{name}/restart', service_restart),
        web.get('/api/inference', inference), web.post('/api/inference/link', inference_link),
        web.post('/api/models/profile', model_profile), web.post('/api/models/forget', model_forget),
        web.get('/api/live', live), web.get('/api/stream', stream), web.get('/api/history', history),
        web.get('/api/preview/{camera}', camera_preview),
        web.post('/api/alarms/mute-all', alarms_mute_all),
        web.get('/api/alarms/mode', alarm_mode), web.post('/api/alarms/mode', alarm_mode),
        web.get('/api/sandbox', sandbox), web.get('/api/sandbox/url', sandbox_url),
        web.get('/api/oled', oled_get), web.post('/api/oled/preview', oled_preview), web.post('/api/oled', oled_save),
        web.post('/api/oled/reset', oled_reset),
        web.get('/api/pipeline', pipeline_get), web.post('/api/pipeline', pipeline_save),
        web.post('/api/pipeline/preset', pipeline_preset), web.post('/api/pipeline/restore', pipeline_restore),
        web.post('/api/pipeline/simulate', pipeline_simulate),
        web.get('/api/engine/state', engine_state), web.get('/api/engine/incidents', engine_incidents),
        web.post('/api/engine/record', engine_record), web.get('/api/engine/recordings', engine_recordings),
        web.get('/api/engine/recordings/{name}', engine_recording_file),
        web.get('/api/audit', audit_list), web.get('/api/users', users), web.post('/api/users', user_set),
    ])
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if len(sys.argv) >= 2 and sys.argv[1] == 'adduser':
        if len(sys.argv) != 4 or sys.argv[3] not in ROLES:
            sys.exit(f'usage: app.py adduser NAME {"|".join(ROLES)}   (password on stdin)')
        password = sys.stdin.readline().rstrip('\n')
        Store(DB).set_user(sys.argv[2], password, sys.argv[3])
        print(f'user {sys.argv[2]} ({sys.argv[3]}) saved')
        return
    ctx = None
    if CERT and KEY:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(CERT, KEY)
    elif os.environ.get('SGSM_INSECURE_HTTP') != '1':
        sys.exit('SGSM_CERT/SGSM_KEY not set (SGSM_INSECURE_HTTP=1 only for local tests)')
    log.info('SGSM on :%d (%s), blocked nets %s', PORT, 'https' if ctx else 'http', BLOCK_NETS)
    web.run_app(make_app(), host='0.0.0.0', port=PORT, ssl_context=ctx, access_log=None, print=None)


if __name__ == '__main__':
    main()
