#!/usr/bin/env python3
"""STB status for the ESP32 OLED monitor (stb-monitor/firmware).

Serves GET /status as JSON on the STB's own Wi-Fi access point address
(STB-CAM, 10.42.0.1), so only devices on that Wi-Fi can read it. Python
standard library only. Values are refreshed in a background thread; a request
just returns the latest snapshot.

  STATUS_BIND=10.42.0.1 STATUS_PORT=8090 python3 stb_status.py

Version 2 (OLED layout from SGSM, see oled_layout.py):
  GET  /status          snapshot for monitor firmware 1.x (unchanged)
  GET  /oled            rendered pages of the saved layout (/opt/sgsm/oled.json) for firmware 2.x
  GET  /oled/catalog    widget list for the SGSM editor
  POST /oled/preview    render an unsaved layout (only from the STB itself)
  GET  /oled/seen       when / from where the monitor last fetched /oled (only from the STB)
Data: SGSM's live snapshot (/run/sgsm/live.json, written every second) when it is
fresh, otherwise this service's own basic snapshot, so the OLED keeps working
when SGSM is stopped.
"""
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import oled_layout

BIND = os.environ.get('STATUS_BIND', '10.42.0.1')
PORT = int(os.environ.get('STATUS_PORT', '8090'))
RELAY_ENV = os.environ.get('RELAY_ENV', '/opt/relay/relay.env')
RELAY_PORT = 8081
LAN_IF, AP_IF = 'eth1', 'wlan0'

LIVE_FILE = os.environ.get('SGSM_LIVE', '/run/sgsm/live.json')
LAYOUT_FILE = os.environ.get('OLED_LAYOUT', '/opt/sgsm/oled.json')
state = {}
lock = threading.Lock()
seen = {'t': None, 'ip': None, 'count': 0}
_layout_cache = {'mtime': None, 'layout': None}


def layout():
    try:
        mtime = os.path.getmtime(LAYOUT_FILE)
    except OSError:
        return oled_layout.DEFAULT
    if mtime != _layout_cache['mtime']:
        try:
            with open(LAYOUT_FILE) as f:
                _layout_cache['layout'] = oled_layout.validate(json.load(f))
        except (OSError, ValueError, TypeError):
            _layout_cache['layout'] = oled_layout.DEFAULT
        _layout_cache['mtime'] = mtime
    return _layout_cache['layout']


def live_data():
    """SGSM's snapshot when fresh (< 5 s), else a reduced one from this service."""
    try:
        if time.time() - os.path.getmtime(LIVE_FILE) < 5:
            with open(LIVE_FILE) as f:
                return json.load(f)
    except (OSError, ValueError):
        pass
    with lock:
        st = dict(state)
    rl = st.get('rl') or {}
    return {
        'stb': {k: st.get(k) for k in ('host', 'uptime_s', 'cpu_pct', 'load1', 'temp_c', 'ram_used_mb',
                                        'ram_total_mb', 'disk_free_mb', 'lan_ip', 'ap_ip', 'ap_clients')},
        'net': {'internet': st.get('internet')},
        'svc': {'flint-relay': st.get('relay')},
        'sbx': {'link': '?'},
        'cams': [{'id': c.get('id'), 'online': c.get('state') == 'up', 'recv_fps': c.get('fps'), 'rssi': c.get('rssi')}
                 for c in rl.get('cams') or []],
        'alerts': [{'level': 'low', 'text': 'SGSM mati: data terbatas'}],
    }


def read(path, default=''):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def cpu_times():
    fields = [int(x) for x in read('/proc/stat').split('\n', 1)[0].split()[1:]]
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    return sum(fields), idle


def ipv4(ifname):
    for line in run('ip', '-4', '-o', 'addr', 'show', 'dev', ifname).splitlines():
        parts = line.split()
        if 'inet' in parts:
            return parts[parts.index('inet') + 1].split('/')[0]
    return ''


def relay_cameras():
    """Established TCP connections to the relay's listening port (one per camera)."""
    count = 0
    for path in ('/proc/net/tcp', '/proc/net/tcp6'):
        for line in read(path).splitlines()[1:]:
            parts = line.split()
            if len(parts) > 3 and parts[3] == '01' and parts[1].rsplit(':', 1)[1] == f'{RELAY_PORT:04X}':
                count += 1
    return count


def relay_upstream():
    for line in read(RELAY_ENV).splitlines():
        if line.startswith('RELAY_UPSTREAM='):
            url = line.split('=', 1)[1].strip()
            return url.replace('wss://', 'https://', 1).split('/ws/')[0]
    return ''


def relay_stats():
    """Compact /stats from the local relay (relay/relay.py) for the OLED's relay page."""
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{RELAY_PORT}/stats', timeout=1) as r:
            s = json.load(r)
    except Exception:
        return None
    err = s.get('last_error') or {}
    close = s.get('last_close') or {}
    return {
        'up_s': s.get('uptime_s'), 'active': s.get('active'), 'conn': s.get('connects'),
        'fail': s.get('upstream_fail'), 'kbps': s.get('kbps'),
        'err': err.get('text'), 'err_cam': err.get('camera'), 'err_ago': err.get('ago_s'),
        'close_cam': close.get('camera'), 'close_ago': close.get('ago_s'),
        'cams': [{k: c.get(k) for k in ('id', 'state', 'up_s', 'fps', 'kbps', 'rssi', 'send_ms', 'target_fps',
                                         'framesize', 'persons', 'violations', 'det_age_s')}
                 for c in s.get('cameras', [])[:6]],
    }


def internet_ok():
    try:
        with socket.create_connection(('1.1.1.1', 443), timeout=3):
            return True
    except OSError:
        return False


def sbx_health(base):
    if not base:
        return None
    try:
        with urllib.request.urlopen(base + '/health', timeout=8, context=ssl.create_default_context()) as r:
            return json.load(r)
    except Exception:
        return None


def collect():
    prev = cpu_times()
    slow_at = 0.0
    slow = {'internet': None, 'sbx': None, 'sbx_cams': None}
    while True:
        time.sleep(2)
        now = time.monotonic()
        total, idle = cpu_times()
        dt, di = total - prev[0], idle - prev[1]
        prev = (total, idle)
        mem = {}
        for line in read('/proc/meminfo').splitlines():
            key, _, rest = line.partition(':')
            mem[key] = int(rest.split()[0]) // 1024 if rest.split() else 0
        disk = shutil.disk_usage('/')
        if now - slow_at > 30:  # network checks every 30 s
            slow_at = now
            health = sbx_health(relay_upstream())
            slow = {'internet': internet_ok(), 'sbx': bool(health and health.get('ok')),
                    'sbx_cams': health.get('cameras_online') if health else None}
        snapshot = {
            'host': socket.gethostname(),
            'time': time.strftime('%H:%M:%S'),
            'uptime_s': int(float(read('/proc/uptime', '0').split()[0])),
            'cpu_pct': round(100 * (1 - di / dt)) if dt else None,
            'load1': float(read('/proc/loadavg', '0').split()[0]),
            'temp_c': round(int(read('/sys/class/thermal/thermal_zone0/temp', '0') or 0) / 1000),
            'ram_used_mb': mem.get('MemTotal', 0) - mem.get('MemAvailable', 0),
            'ram_total_mb': mem.get('MemTotal', 0),
            'disk_free_mb': disk.free // (1024 * 1024),
            'lan_ip': ipv4(LAN_IF),
            'ap_ip': ipv4(AP_IF),
            'ap_clients': run('iw', 'dev', AP_IF, 'station', 'dump').count('Station '),
            'relay': run('systemctl', 'is-active', 'flint-relay').strip() or 'unknown',
            'relay_cams': relay_cameras(),
            'rl': relay_stats(),
            **slow,
        }
        with lock:
            state.clear()
            state.update(snapshot)


class Handler(BaseHTTPRequestHandler):
    def local(self):
        return self.client_address[0] in ('127.0.0.1', BIND)

    def reply(self, obj, code=200):
        body = json.dumps(obj, separators=(',', ':')).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.split('?')[0] != '/oled/preview' or not self.local():
            self.send_error(404)
            return
        try:
            n = int(self.headers.get('Content-Length', '0'))
            lay = oled_layout.validate(json.loads(self.rfile.read(min(n, 65536))))
        except (ValueError, TypeError) as error:
            self.reply({'error': str(error)}, 400)
            return
        self.reply(oled_layout.render(lay, live_data()))

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/oled':
            if not self.local():  # the monitor, not SGSM/self-tests on the STB itself
                seen.update(t=time.time(), ip=self.client_address[0], count=seen['count'] + 1)
            self.reply(oled_layout.render(layout(), live_data()))
            return
        if path == '/oled/catalog':
            self.reply({'widgets': {k: {'label': v[0], 'rows': v[1], 'cam': v[2], 'example': v[3]}
                                    for k, v in oled_layout.CATALOG.items()}, 'default': oled_layout.DEFAULT,
                        'cols': oled_layout.COLS, 'rows': oled_layout.ROWS, 'big_cols': oled_layout.BIG_COLS})
            return
        if path == '/oled/seen' and self.local():
            self.reply(dict(seen, ago_s=round(time.time() - seen['t'], 1) if seen['t'] else None))
            return
        if path != '/status':
            self.send_error(404)
            return
        with lock:
            body = json.dumps(state, separators=(',', ':')).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # one request every 2 s from the OLED: keep the journal quiet


if __name__ == '__main__':
    threading.Thread(target=collect, daemon=True).start()
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()
