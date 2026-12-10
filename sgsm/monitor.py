"""SGSM sampler: one live snapshot per second for the UI (SSE), the STB OLED and history charts.

Per camera it follows a frame through every hop and turns counters into rates
(5 s window):

  node_fps    what the node says it sends (its own stats message)
  recv_fps    frames the STB received from the node
  sent_fps    frames the STB sent to sbx            drop_fps  dropped at the STB uplink
  result_fps  results that came back to the STB     skip_fps  frames sbx skipped (busy)
  server_fps  frames sbx analysed (sbx admin stats)
  e2e_p50/95  STB arrival -> result back (ms)       server_ms queue+inference in sbx
  net_ms      e2e - server = network to sbx and back
  persons/helmet/vest  in the newest result (person conf >= 0.5, PPE >= 0.45)

Network: router / internet / DNS round trips, eth1/wlan0 throughput, STB-CAM
clients and their signal. Alerts get a priority (high / med / low) and the time
they first appeared. History: 1 s samples for 15 min in memory, 1 min averages
in SQLite for 7 days.

The sandbox is only contacted while the gateway's link is enabled.
"""
import asyncio
import json
import os
import re
import socket
import time
from collections import deque
from pathlib import Path

LIVE_FILE = Path(os.environ.get('SGSM_LIVE', '/run/sgsm/live.json'))
WINDOW_S = 5.0
HIST_S = 900
PERSON_CONF, PPE_CONF = 0.5, 0.45
SERIES_CAM = ('node_fps', 'recv_fps', 'sent_fps', 'result_fps', 'skip_fps', 'drop_fps', 'server_fps',
              'e2e_p50', 'e2e_p95', 'server_ms', 'net_ms', 'rssi', 'kbps_in', 'kbps_up', 'persons')


async def run(*args, timeout=5):
    try:
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        return out.decode('utf-8', 'replace')
    except (OSError, asyncio.TimeoutError):
        try:
            proc.kill()
        except Exception:
            pass
        return ''


class Rate:
    """Counter -> per-second rate over the last WINDOW_S seconds."""

    def __init__(self):
        self.samples = deque()

    def add(self, t, value):
        if value is None:
            return None
        if self.samples and value < self.samples[-1][1]:
            self.samples.clear()  # counter reset (relay restart)
        self.samples.append((t, value))
        while len(self.samples) > 2 and t - self.samples[0][0] > WINDOW_S:
            self.samples.popleft()
        if len(self.samples) < 2:
            return None
        (t0, v0), (t1, v1) = self.samples[0], self.samples[-1]
        return round((v1 - v0) / (t1 - t0), 2) if t1 > t0 else None


class Sampler:
    def __init__(self, store, system, relay_url, relay_env_fn, sbx_call_fn, services):
        self.store, self.system, self.relay_url = store, system, relay_url
        self.relay_env, self.sbx_call, self.services_list = relay_env_fn, sbx_call_fn, services
        self.http = None
        self.live = {}
        self.version = 0
        self.changed = asyncio.Event()
        self.rates = {}
        self.result_t = {}
        self.det = {}
        self.hist = {}
        self.minute = {}
        self.minute_at = int(time.time() // 60)
        self.alert_since = {}
        self.slow = {'net': {}, 'wifi': {}, 'svc': {}, 'sbx': {}, 'nodes': {}}
        self.slow_at = {}
        self.prev_if = {}
        self.errors = {}

    # ---------- helpers ----------
    def rate(self, key, t, value):
        return self.rates.setdefault(key, Rate()).add(t, value)

    def due(self, name, every):
        now = time.monotonic()
        if now - self.slow_at.get(name, 0) >= every:
            self.slow_at[name] = now
            return True
        return False

    async def get(self, path, **params):
        async with self.http.get(self.relay_url + path, params=params) as r:
            if r.status != 200:
                raise RuntimeError(f'relay {path} HTTP {r.status}')
            return await r.json()

    # ---------- slow collectors ----------
    async def connectivity(self):
        out = {}
        route = await run('ip', 'route', 'show', 'default')
        m = re.search(r'default via (\S+) dev (\S+)', route)
        out['gw_ip'], out['uplink'] = (m.group(1), m.group(2)) if m else (None, None)
        if out['gw_ip']:
            ping = await run('ping', '-c', '1', '-W', '1', out['gw_ip'], timeout=3)
            m = re.search(r'time=([\d.]+)', ping)
            out['gw_ms'] = float(m.group(1)) if m else None
        t0 = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection('1.1.1.1', 443), 3)
            out['internet_ms'] = round((time.monotonic() - t0) * 1000, 1)
            out['internet'] = True
            writer.close()
        except (OSError, asyncio.TimeoutError):
            out['internet'], out['internet_ms'] = False, None
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo('pypi.org', 443, type=socket.SOCK_STREAM), 3)
            out['dns_ms'] = round((time.monotonic() - t0) * 1000, 1)
            out['dns'] = True
        except (OSError, asyncio.TimeoutError):
            out['dns'], out['dns_ms'] = False, None
        ntp = await run('timedatectl', 'show', '-p', 'NTPSynchronized', '--value')
        out['ntp'] = ntp.strip() == 'yes'
        return out

    async def wifi(self):
        info = await run('iw', 'dev', 'wlan0', 'info')
        ap = {'ssid': None, 'channel': None, 'txpower': None, 'type': None}
        for key, pattern in (('ssid', r'ssid (.+)'), ('channel', r'channel (\d+)'), ('txpower', r'txpower ([\d.]+)'),
                             ('type', r'type (\S+)')):
            m = re.search(pattern, info)
            ap[key] = m.group(1).strip() if m else None
        clients = []
        dump = await run('iw', 'dev', 'wlan0', 'station', 'dump')
        for block in dump.split('Station ')[1:]:
            mac = block.split()[0].upper()
            get = lambda p: (re.search(p, block) or [None, None])[1]
            clients.append({'mac': mac, 'signal': int(get(r'signal:\s*(-?\d+)') or 0) or None,
                            'tx_mbps': float(get(r'tx bitrate:\s*([\d.]+)') or 0) or None,
                            'rx_mbps': float(get(r'rx bitrate:\s*([\d.]+)') or 0) or None,
                            'inactive_ms': int(get(r'inactive time:\s*(\d+)') or 0),
                            'connected_s': int(get(r'connected time:\s*(\d+)') or 0)})
        return {'ap': ap, 'clients': clients}

    async def services(self):
        out = {}
        for name in self.services_list:
            out[name] = (await run('systemctl', 'is-active', name)).strip() or 'unknown'
        return out

    def ifaces(self, t):
        out = {}
        try:
            lines = Path('/proc/net/dev').read_text().splitlines()[2:]
        except OSError:
            return out
        for line in lines:
            name, _, rest = line.partition(':')
            name = name.strip()
            if name == 'lo' or name.startswith(('sit', 'ip6tnl')):
                continue
            f = [int(x) for x in rest.split()]
            cur = {'rx': f[0], 'tx': f[8], 'rx_err': f[2], 'tx_err': f[10], 'rx_drop': f[3], 'tx_drop': f[11]}
            prev = self.prev_if.get(name)
            self.prev_if[name] = (t, cur)
            item = {k: cur[k] for k in ('rx_err', 'tx_err', 'rx_drop', 'tx_drop')}
            if prev and t > prev[0] and cur['rx'] >= prev[1]['rx']:
                dt = t - prev[0]
                item['rx_kbps'] = round((cur['rx'] - prev[1]['rx']) / dt / 1024, 1)
                item['tx_kbps'] = round((cur['tx'] - prev[1]['tx']) / dt / 1024, 1)
            out[name] = item
        return out

    # ---------- main step ----------
    async def step(self):
        t = time.time()
        env = self.relay_env()
        link_on = bool(env.get('SBX_URL'))
        relay_ok = True
        try:
            stats = await self.get('/stats')
        except Exception as error:
            stats, relay_ok = {'cameras': []}, False
            self.errors['relay'] = str(error)[:120]
        if self.due('nodes', 5) or not self.slow['nodes']:
            try:
                self.slow['nodes'] = await self.get('/api/nodes')
            except Exception:
                pass
        if self.due('net', 10):
            self.slow['net'] = await self.connectivity()
        if self.due('wifi', 5):
            self.slow['wifi'] = await self.wifi()
        if self.due('svc', 10):
            self.slow['svc'] = await self.services()
        if link_on and self.due('sbx', 2):
            try:
                self.slow['sbx'] = await self.sbx_call('GET', '/api/admin/stats')
                self.slow['sbx']['ok'] = True
            except Exception as error:
                self.slow['sbx'] = {'ok': False, 'error': getattr(error, 'text', str(error))[:160]}
        elif not link_on:
            self.slow['sbx'] = {}
        sbx = self.slow['sbx']
        sbx_cams = {c['id']: c for c in sbx.get('cameras', [])} if sbx.get('ok') else {}

        cams, nodes = [], self.slow['nodes'] or {}
        online_macs = set()
        for c in stats.get('cameras', []):
            cid = c.get('id') or c.get('ip')
            online_macs.add(c.get('mac'))
            inf = c.get('infer') or {}
            key = f'cam.{cid}'
            item = {
                'id': cid, 'online': True, 'mac': c.get('mac'), 'ip': c.get('ip'), 'fw': c.get('fw'), 'sensor': c.get('sensor'),
                'proto': c.get('proto'), 'up_s': c.get('up_s'), 'node_up_s': c.get('node_up_s'),
                'node_fps': c.get('esp_fps'), 'target_fps': c.get('target_fps'), 'recv_fps': c.get('fps'),
                'kbps_in': c.get('kbps'), 'rssi': c.get('rssi'), 'ssid': c.get('ssid'), 'ch': c.get('ch'),
                'heap': c.get('heap'), 'cam_ok': c.get('cam_ok'), 'alarm': c.get('alarm'), 'muted': c.get('muted'),
                'safe_mode': c.get('safe_mode'), 'reset_reason': c.get('reset_reason'),
                'send_ms': c.get('send_ms'), 'skipped': c.get('skipped'), 'cam_errors': c.get('cam_errors'),
                'send_errors': c.get('send_errors'), 'node_connects': c.get('node_connects'),
                'link_state': inf.get('state'), 'link_error': inf.get('error'),
                'sent_fps': self.rate(key + '.sent', t, inf.get('sent')),
                'result_fps': self.rate(key + '.results', t, inf.get('results')),
                'skip_fps': self.rate(key + '.skips', t, inf.get('skips')),
                'drop_fps': self.rate(key + '.drop', t, inf.get('dropped_uplink')),
                'kbps_up': None, 'e2e_p50': inf.get('e2e_ms_p50'), 'e2e_p95': inf.get('e2e_ms_p95'),
                'server_ms': inf.get('server_ms_p50'), 'totals': {k: inf.get(k) for k in ('sent', 'results', 'skips', 'dropped_uplink')},
            }
            up = self.rate(key + '.bytes_up', t, inf.get('bytes_sent'))
            item['kbps_up'] = round(up / 1024, 1) if up is not None else None
            if item['e2e_p50'] is not None and item['server_ms'] is not None:
                item['net_ms'] = round(item['e2e_p50'] - item['server_ms'])
            sc = sbx_cams.get(cid)
            if sc:
                w = sc.get('window') or {}
                item.update(server_fps=w.get('done_fps'), server_rx_fps=w.get('rx_fps'),
                            server_drop_pct=w.get('drop_pct'), profile=sc.get('active_profile'))
            if link_on and inf:
                await self.detections(cid, item)
            cams.append(item)
        for mac, n in nodes.items():
            if mac not in online_macs:
                cams.append({'id': n.get('id') or mac, 'online': False, 'mac': mac, 'fw': n.get('fw'),
                             'seen': n.get('seen')})

        sysnap = self.system.snapshot()
        if self.due('addr', 30) or 'addr' not in self.slow:
            self.slow['addr'] = await self.addr()
        addr = self.slow.get('addr') or {}
        stb = {'host': socket.gethostname(), 'uptime_s': sysnap['uptime_s'], 'cpu_pct': sysnap['cpu_pct'],
               'load1': sysnap['load'][0], 'load': sysnap['load'], 'temp_c': sysnap['temp_c'],
               'ram_total_mb': sysnap['mem_mb']['total'],
               'ram_used_mb': (sysnap['mem_mb']['total'] or 0) - (sysnap['mem_mb']['available'] or 0),
               'ram_free_mb': sysnap['mem_mb']['available'], 'disk_free_mb': sysnap['disk_mb']['free'],
               'disk_total_mb': sysnap['disk_mb']['total'], 'lan_ip': addr.get('eth1'), 'ap_ip': addr.get('wlan0'),
               'ap_clients': len((self.slow['wifi'] or {}).get('clients', []))}
        net = dict(self.slow['net'] or {})
        net['ifaces'] = self.ifaces(t)
        wifi = self.slow['wifi'] or {}
        known = {mac: n.get('id') for mac, n in nodes.items()}
        for cl in wifi.get('clients', []):
            cl['node'] = known.get(cl['mac'])
        server = (sbx.get('server') or {}) if sbx.get('ok') else {}
        live = {
            't': round(t, 2), 'stb': stb, 'net': net, 'wifi': wifi, 'svc': self.slow['svc'] or {},
            'relay': {'ok': relay_ok, 'mode': stats.get('mode'), 'uptime_s': stats.get('uptime_s'),
                      'connects': stats.get('connects'), 'last_error': stats.get('last_error')},
            'sbx': {'link': 'aktif' if link_on else 'dijeda', 'ok': sbx.get('ok'), 'error': sbx.get('error'),
                    'state': next((c['link_state'] for c in cams if c.get('link_state')), None),
                    'profile': server.get('default_profile'), 'profiles': server.get('profiles_loaded'),
                    'server': {'cpu_pct': server.get('cpu_busy_pct'), 'infer_ms': server.get('infer_ms_p50'),
                               'capacity_fps': server.get('capacity_fps'), 'workers': server.get('workers'),
                               'pool_ready': server.get('pool_ready')} if server else {}},
            'cams': sorted(cams, key=lambda c: (not c['online'], str(c['id']))),
        }
        live['alerts'] = self.alerts(live, link_on)
        self.live = live
        self.version += 1
        self.record(live)
        self.write_live(live)
        self.changed.set()
        self.changed = asyncio.Event()

    async def addr(self):
        out = {}
        text = await run('ip', '-4', '-o', 'addr')
        for line in text.splitlines():
            parts = line.split()
            if len(parts) > 3 and parts[2] == 'inet':
                out[parts[1]] = parts[3].split('/')[0]
        return out

    async def detections(self, cid, item):
        since = self.result_t.get(cid, time.time() - 2)
        try:
            data = await self.get('/api/results', cam=cid, since=str(since))
        except Exception:
            return
        results = [r for r in data.get('results', []) if r.get('type') == 'result']
        if data.get('results'):
            self.result_t[cid] = data['results'][-1]['t_recv']
        if results:
            objs = results[-1].get('objects') or []
            self.det[cid] = {
                'persons': sum(1 for o in objs if o[0] == 'person' and o[1] >= PERSON_CONF),
                'helmet': sum(1 for o in objs if o[0] == 'helmet' and o[1] >= PPE_CONF),
                'vest': sum(1 for o in objs if o[0] == 'vest' and o[1] >= PPE_CONF),
                'weak': sum(1 for o in objs if o[1] < (PERSON_CONF if o[0] == 'person' else PPE_CONF)),
                'profile': results[-1].get('profile')}
        item.update(self.det.get(cid, {}))
        with_person = sum(1 for r in results if any(o[0] == 'person' and o[1] >= PERSON_CONF for o in r.get('objects') or []))
        item['person_frames'] = with_person

    # ---------- alerts ----------
    def alerts(self, live, link_on):
        found = []

        def add(level, key, text):
            found.append({'level': level, 'key': key, 'text': text})
        stb, net, svc = live['stb'], live['net'], live['svc']
        if not live['relay']['ok']:
            add('high', 'relay', 'Gateway relay tidak menjawab')
        for c in live['cams']:
            cid = c['id']
            if not c['online']:
                add('high', f'off.{cid}', f'{cid} offline')
                continue
            if c.get('alarm'):
                add('high', f'alarm.{cid}', f'{cid} ALARM berbunyi')
            if c.get('safe_mode'):
                add('high', f'safe.{cid}', f'{cid} SAFE MODE (crash berulang)')
            if c.get('cam_ok') is False:
                add('high', f'cam.{cid}', f'{cid} kamera error')
            if link_on and c.get('link_state') not in (None, 'up'):
                add('high', f'link.{cid}', f'{cid} link sbx {c.get("link_state")}')
            target = c.get('target_fps') or 0
            if target and (c.get('recv_fps') or 0) < 0.5 * target:
                add('med', f'fps.{cid}', f'{cid} fps rendah {c.get("recv_fps")} dari {target:g}')
            if (c.get('e2e_p95') or 0) > 1500:
                add('med', f'lat.{cid}', f'{cid} latensi p95 {c["e2e_p95"]} ms')
            if (c.get('rssi') or 0) and c['rssi'] < -75:
                add('med', f'rssi.{cid}', f'{cid} sinyal lemah {c["rssi"]} dBm')
            if c.get('result_fps') and c.get('skip_fps') and c['skip_fps'] > 0.1 * c['result_fps']:
                add('low', f'skip.{cid}', f'{cid} sbx melewati {c["skip_fps"]:.1f} frame/s')
        if (stb.get('disk_free_mb') or 1e9) < 200:
            add('high', 'disk', f'Disk STB tinggal {stb["disk_free_mb"]} MB')
        if (stb.get('temp_c') or 0) >= 80:
            add('high', 'temp', f'Suhu STB {stb["temp_c"]} °C')
        elif (stb.get('temp_c') or 0) >= 75:
            add('med', 'temp', f'Suhu STB {stb["temp_c"]} °C')
        for name, st in svc.items():
            if st != 'active':
                add('high' if name == 'flint-relay' else 'med', f'svc.{name}', f'Service {name}: {st}')
        if net.get('internet') is False:
            add('high' if link_on else 'med', 'inet', 'Internet STB putus')
        if net.get('dns') is False and net.get('internet'):
            add('med', 'dns', 'DNS STB gagal')
        if net.get('ntp') is False:
            add('low', 'ntp', 'Jam STB tidak tersinkron NTP')
        if link_on and live['sbx'].get('ok') is False:
            add('high', 'sbx', f'Server sbx tidak menjawab: {live["sbx"].get("error") or ""}'[:80])
        if not link_on:
            add('low', 'paused', 'Link inferensi dijeda: kamera tidak dianalisis')
        now = time.time()
        keys = {a['key'] for a in found}
        for k in list(self.alert_since):
            if k not in keys:
                del self.alert_since[k]
        for a in found:
            a['since'] = self.alert_since.setdefault(a['key'], now)
        order = {'high': 0, 'med': 1, 'low': 2}
        return sorted(found, key=lambda a: (order[a['level']], a['since']))

    # ---------- history ----------
    def series(self, live):
        out = {'stb.cpu': live['stb'].get('cpu_pct'), 'stb.temp': live['stb'].get('temp_c'),
               'stb.ram_free': live['stb'].get('ram_free_mb'), 'net.gw_ms': live['net'].get('gw_ms'),
               'net.inet_ms': live['net'].get('internet_ms'), 'net.dns_ms': live['net'].get('dns_ms'),
               'sbx.cpu': live['sbx']['server'].get('cpu_pct'), 'sbx.infer_ms': live['sbx']['server'].get('infer_ms')}
        for name, i in live['net'].get('ifaces', {}).items():
            out[f'if.{name}.rx'], out[f'if.{name}.tx'] = i.get('rx_kbps'), i.get('tx_kbps')
        for c in live['cams']:
            if c['online']:
                for k in SERIES_CAM:
                    out[f'cam.{c["id"]}.{k}'] = c.get(k)
        return out

    def record(self, live):
        t = live['t']
        values = self.series(live)
        for k, v in values.items():
            if v is None:
                continue
            self.hist.setdefault(k, deque(maxlen=HIST_S)).append((round(t, 1), v))
            acc = self.minute.setdefault(k, [0.0, 0, None])
            acc[0] += v
            acc[1] += 1
            acc[2] = v if acc[2] is None else max(acc[2], v)
        minute = int(t // 60)
        if minute != self.minute_at:
            rows = [(self.minute_at * 60, k, round(a[0] / a[1], 3), a[2]) for k, a in self.minute.items() if a[1]]
            self.store.metrics_add(rows)
            self.minute, self.minute_at = {}, minute
            if minute % 60 == 0:
                self.store.metrics_trim(time.time() - 7 * 86400)

    def history(self, keys, seconds):
        if seconds <= HIST_S:
            cut = time.time() - seconds
            return {k: [p for p in self.hist.get(k, ()) if p[0] >= cut] for k in keys}
        return self.store.metrics_get(keys, time.time() - seconds)

    def write_live(self, live):
        try:
            LIVE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = LIVE_FILE.with_suffix('.tmp')
            tmp.write_text(json.dumps(live, separators=(',', ':')))
            os.replace(tmp, LIVE_FILE)
        except OSError:
            pass

    async def loop(self, http):
        self.http = http
        while True:
            started = time.monotonic()
            try:
                await self.step()
            except Exception as error:  # one bad step must not stop monitoring
                self.errors['step'] = repr(error)[:200]
            await asyncio.sleep(max(0.2, 1.0 - (time.monotonic() - started)))
