"""OLED page renderer for the STB monitor (SH1106 128x64, 8 rows x 25 chars of the 5x8 font).

The layout (pages, rows of widgets, timing, contrast, ...) is edited in SGSM
and saved to /opt/sgsm/oled.json. stb_status.py renders it here into plain
text rows and the ESP32 only draws them, so a layout change needs no
reflash and the SGSM preview is exactly what the OLED shows.

A "big" row (font 7x14) takes two rows and fits 18 characters.
Widgets with cam="*" repeat for every camera (online first).
"""
import copy
import time

COLS, ROWS, BIG_COLS = 25, 8, 18

DEFAULT = {
    'version': 1,
    'poll_ms': 2000,
    'contrast': 160,
    'flip': False,
    'alert_takeover': True,  # a high alert shows the ALERT page first, every cycle
    'pixel_shift': True,     # move everything by 1 px every minute (OLED burn-in)
    'dim': {'enabled': True, 'from': '22:00', 'to': '06:00', 'contrast': 20},
    'pages': [
        {'id': 'stb', 'title': 'STB {hhmm} up {uptime}', 'enabled': True, 'duration_s': 5, 'rows': [
            {'w': 'stb.cpu'}, {'w': 'stb.mem'}, {'w': 'stb.lan'}, {'w': 'stb.ap'},
            {'w': 'net.inet'}, {'w': 'svc.relay'}, {'w': 'sbx.link'}]},
        {'id': 'cams', 'title': 'KAMERA node>stb>hasil', 'enabled': True, 'duration_s': 6, 'rows': [
            {'w': 'cam.pipe', 'cam': '*'}, {'w': 'cam.lat', 'cam': '*'}, {'w': 'alerts.count'}]},
        {'id': 'net', 'title': 'JARINGAN', 'enabled': True, 'duration_s': 5, 'rows': [
            {'w': 'net.eth'}, {'w': 'net.wlan'}, {'w': 'net.inet'}, {'w': 'cam.net', 'cam': '*'}]},
        {'id': 'clock', 'title': 'SafeGuard APD', 'enabled': False, 'duration_s': 4, 'rows': [
            {'w': 'big.clock'}, {'w': 'big.cams'}, {'w': 'alerts.top'}]},
    ],
}

# id: (label, rows used, needs cam, description)
CATALOG = {
    'stb.host': ('Nama STB, jam, uptime', 1, False, 'armbian 14:02 up 3h05'),
    'stb.cpu': ('CPU, suhu, load', 1, False, 'CPU 12% 57C load 0.40'),
    'stb.mem': ('RAM dan disk', 1, False, 'RAM 380/794M disk 0.9G'),
    'stb.lan': ('IP LAN (eth1)', 1, False, 'LAN 192.168.2.105'),
    'stb.ap': ('AP STB-CAM dan klien', 1, False, 'AP 10.42.0.1 klien 2'),
    'net.inet': ('Internet, router, DNS (ms)', 1, False, 'inet OK 28ms gw 2ms'),
    'net.eth': ('Trafik eth1 (KB/s)', 1, False, 'eth1 rx 12 tx 210 KB/s'),
    'net.wlan': ('Trafik wlan0 AP (KB/s)', 1, False, 'wlan rx 180 tx 5 KB/s'),
    'svc.relay': ('Gateway relay + node', 1, False, 'relay OK node 3'),
    'svc.all': ('Semua service', 1, False, 'svc 6/6 aktif'),
    'sbx.link': ('Link sbx + model', 1, False, 'sbx aktif up v3'),
    'sbx.server': ('Server sbx: CPU, inferensi', 1, False, 'sbx cpu 45% inf 150ms'),
    'alerts.top': ('Peringatan teratas', 1, False, 'cam-1 offline'),
    'alerts.count': ('Jumlah peringatan', 1, False, 'peringatan 2 (1 tinggi)'),
    'cam.pipe': ('fps kamera > STB > hasil', 1, True, 'cam-3 15>14.6>13.9'),
    'cam.lat': ('Latensi STB>hasil', 1, True, 'cam-3 406/443ms s164'),
    'cam.net': ('Sinyal Wi-Fi node', 1, True, 'cam-3 -28dB ch3 Server'),
    'cam.apd': ('Deteksi orang/helm/rompi', 1, True, 'cam-3 org2 helm1 rompi2'),
    'cam.status': ('Status node', 1, True, 'cam-3 ON 2.0.3 up 45m'),
    'text': ('Teks bebas', 1, False, 'teks sendiri'),
    'blank': ('Baris kosong', 1, False, ''),
    'big.clock': ('Jam besar', 2, False, '14:02:33'),
    'big.cams': ('Jumlah kamera online (besar)', 2, False, '3/3 KAMERA'),
    'big.alert': ('Peringatan teratas (besar)', 2, False, 'cam-1 OFFLINE'),
    'big.text': ('Teks besar', 2, False, 'SAFEGUARD'),
}


def dur(s):
    s = int(s or 0)
    if s >= 86400:
        return f'{s // 86400}d{(s // 3600) % 24}h'
    if s >= 3600:
        return f'{s // 3600}h{(s // 60) % 60:02d}'
    if s >= 60:
        return f'{s // 60}m'
    return f'{s}s'


def num(v, d=0, dash='-'):
    if v is None:
        return dash
    return f'{v:.{d}f}'


def cams_for(data, spec):
    cams = data.get('cams') or []
    want = spec.get('cam', '*')
    if want in (None, '', '*'):
        return sorted(cams, key=lambda c: (not c.get('online'), c.get('id') or ''))
    return [c for c in cams if c.get('id') == want] or [{'id': want, 'online': False}]


def widget_lines(spec, data, now):
    """List of (text, inverted, big) rows for one widget spec."""
    w = spec.get('w', 'blank')
    s, n, inet = data.get('stb') or {}, data.get('net') or {}, (data.get('net') or {})
    alerts = data.get('alerts') or []
    high = [a for a in alerts if a.get('level') == 'high']
    sbx = data.get('sbx') or {}
    force = spec.get('inv')  # None/'auto' = automatic

    def row(text, auto_inv=False, big=False):
        inv = auto_inv if force in (None, 'auto') else bool(force)
        return (text[:BIG_COLS if big else COLS], inv, big)

    if w == 'stb.host':
        return [row(f'{s.get("host", "stb")} {time.strftime("%H:%M", time.localtime(now))} up {dur(s.get("uptime_s"))}')]
    if w == 'stb.cpu':
        temp, cpu = s.get('temp_c'), s.get('cpu_pct')
        return [row(f'CPU {num(cpu)}% {num(temp)}C load {num(s.get("load1"), 2)}',
                    (temp or 0) >= 75 or (cpu or 0) >= 90)]
    if w == 'stb.mem':
        free = s.get('disk_free_mb')
        return [row(f'RAM {num(s.get("ram_used_mb"))}/{num(s.get("ram_total_mb"))}M disk {num((free or 0) / 1024, 1)}G',
                    free is not None and free < 200)]
    if w == 'stb.lan':
        ip = s.get('lan_ip')
        return [row(f'LAN {ip or "tidak ada"}', not ip)]
    if w == 'stb.ap':
        return [row(f'AP {s.get("ap_ip") or "-"} klien {num(s.get("ap_clients"))}', not s.get('ap_ip'))]
    if w == 'net.inet':
        ok = inet.get('internet')
        return [row(f'inet {"?" if ok is None else "OK" if ok else "PUTUS"} {num(inet.get("internet_ms"))}ms '
                    f'gw {num(inet.get("gw_ms"))}ms', ok is False)]
    if w in ('net.eth', 'net.wlan'):
        name = 'eth1' if w == 'net.eth' else 'wlan0'
        i = (n.get('ifaces') or {}).get(name) or {}
        return [row(f'{"eth1" if name == "eth1" else "wlan"} rx {num(i.get("rx_kbps"))} tx {num(i.get("tx_kbps"))} KB/s')]
    if w == 'svc.relay':
        st = (data.get('svc') or {}).get('flint-relay', '?')
        online = sum(1 for c in data.get('cams') or [] if c.get('online'))
        return [row(f'relay {"OK" if st == "active" else st} node {online}', st != 'active')]
    if w == 'svc.all':
        svc = data.get('svc') or {}
        ok = sum(1 for v in svc.values() if v == 'active')
        return [row(f'svc {ok}/{len(svc)} aktif', ok < len(svc))]
    if w == 'sbx.link':
        link = sbx.get('link', '?')
        return [row(f'sbx {link} {sbx.get("state") or ""} {sbx.get("profile") or ""}'.rstrip(),
                    link == 'aktif' and sbx.get('state') not in ('up', None))]
    if w == 'sbx.server':
        srv = sbx.get('server') or {}
        return [row(f'sbx cpu {num(srv.get("cpu_pct"))}% inf {num(srv.get("infer_ms"))}ms')]
    if w == 'alerts.top':
        a = (high or alerts or [None])[0]
        return [row(a['text'] if a else 'tidak ada peringatan', bool(high))]
    if w == 'alerts.count':
        return [row(f'peringatan {len(alerts)} ({len(high)} tinggi)' if alerts else 'tidak ada peringatan', bool(high))]
    if w.startswith('cam.'):
        out = []
        for c in cams_for(data, spec):
            cid = (c.get('id') or '?')[:6]
            if not c.get('online'):
                out.append(row(f'{cid} OFFLINE', True))
                continue
            if w == 'cam.pipe':
                out.append(row(f'{cid} {num(c.get("node_fps"))}>{num(c.get("recv_fps"), 1)}>{num(c.get("result_fps"), 1)}',
                               (c.get('recv_fps') or 0) < 3))
            elif w == 'cam.lat':
                out.append(row(f'{cid} {num(c.get("e2e_p50"))}/{num(c.get("e2e_p95"))}ms s{num(c.get("server_ms"))}',
                               (c.get('e2e_p95') or 0) > 1500))
            elif w == 'cam.net':
                rssi = c.get('rssi')
                out.append(row(f'{cid} {num(rssi)}dB ch{num(c.get("ch"))} {c.get("ssid") or ""}', (rssi or 0) < -75))
            elif w == 'cam.apd':
                if c.get('alarm'):
                    out.append(row(f'{cid} ALARM BUNYI', True))
                else:
                    out.append(row(f'{cid} org{num(c.get("persons"))} helm{num(c.get("helmet"))} rompi{num(c.get("vest"))}'))
            elif w == 'cam.status':
                out.append(row(f'{cid} ON {c.get("fw") or ""} up {dur(c.get("up_s"))}'))
        return out or [row('belum ada kamera')]
    if w == 'text':
        return [row(str(spec.get('text', '')))]
    if w == 'big.clock':
        return [row(time.strftime('%H:%M:%S', time.localtime(now)), big=True)]
    if w == 'big.cams':
        cams = data.get('cams') or []
        on = sum(1 for c in cams if c.get('online'))
        return [row(f'{on}/{len(cams)} KAMERA', on < len(cams), big=True)]
    if w == 'big.alert':
        a = (high or alerts or [None])[0]
        return [row(a['text'] if a else 'AMAN', bool(high), big=True)]
    if w == 'big.text':
        return [row(str(spec.get('text', '')), big=True)]
    return [row('')]


def title_text(title, data, now, page_no, pages):
    s = data.get('stb') or {}
    text = (title or '').replace('{host}', s.get('host', 'stb')).replace('{hhmm}', time.strftime('%H:%M', time.localtime(now)))
    text = text.replace('{uptime}', dur(s.get('uptime_s')))
    tag = f' {page_no}/{pages}'
    return text[:COLS - len(tag)].ljust(COLS - len(tag)) + tag


def fill_page(header, items):
    """Header + widget rows, cut to 8 rows (a big row counts double)."""
    rows, used = [(header, True, False)], 1
    for text, inv, big in items:
        need = 2 if big else 1
        if used + need > ROWS:
            break
        rows.append((text, inv, big))
        used += need
    return [{'t': t, 'inv': inv, 'big': big} for t, inv, big in rows]


def in_window(now, start, end):
    t = time.strftime('%H:%M', time.localtime(now))
    return start <= t < end if start <= end else (t >= start or t < end)


def validate(layout):
    """Clean copy of a layout, or ValueError with a short Indonesian message."""
    if not isinstance(layout, dict):
        raise ValueError('layout harus object')
    out = copy.deepcopy(DEFAULT)
    for key in ('poll_ms', 'contrast'):
        if key in layout:
            v = int(layout[key])
            low, high = (1000, 10000) if key == 'poll_ms' else (0, 255)
            if not low <= v <= high:
                raise ValueError(f'{key} {low}..{high}')
            out[key] = v
    for key in ('flip', 'alert_takeover', 'pixel_shift'):
        if key in layout:
            out[key] = bool(layout[key])
    if 'dim' in layout:
        d = layout['dim'] or {}
        for key in ('from', 'to'):
            v = str(d.get(key, out['dim'][key]))
            if len(v) != 5 or v[2] != ':' or not (v[:2].isdigit() and v[3:].isdigit()) or int(v[:2]) > 23 or int(v[3:]) > 59:
                raise ValueError('jam redup format HH:MM')
            out['dim'][key] = v
        out['dim']['enabled'] = bool(d.get('enabled', out['dim']['enabled']))
        c = int(d.get('contrast', out['dim']['contrast']))
        if not 0 <= c <= 255:
            raise ValueError('kontras redup 0..255')
        out['dim']['contrast'] = c
    if 'pages' in layout:
        pages = layout['pages']
        if not isinstance(pages, list) or not 1 <= len(pages) <= 8:
            raise ValueError('halaman 1..8')
        clean = []
        for p in pages:
            rows = p.get('rows') or []
            if not isinstance(rows, list) or len(rows) > 12:
                raise ValueError('baris per halaman maksimal 12')
            crow = []
            for r in rows:
                if r.get('w') not in CATALOG:
                    raise ValueError(f'widget tidak dikenal: {r.get("w")}')
                item = {'w': r['w']}
                if CATALOG[r['w']][2]:
                    item['cam'] = str(r.get('cam') or '*')[:16]
                if r['w'] in ('text', 'big.text'):
                    item['text'] = str(r.get('text', ''))[:COLS]
                if r.get('inv') in (True, False):
                    item['inv'] = r['inv']
                crow.append(item)
            duration = float(p.get('duration_s', 5))
            if not 1 <= duration <= 60:
                raise ValueError('durasi halaman 1..60 s')
            clean.append({'id': str(p.get('id') or f'p{len(clean) + 1}')[:16], 'title': str(p.get('title', ''))[:40],
                          'enabled': bool(p.get('enabled', True)), 'duration_s': duration, 'rows': crow})
        if not any(p['enabled'] for p in clean):
            raise ValueError('minimal satu halaman aktif')
        out['pages'] = clean
    return out


def render(layout, data, now=None):
    """What the ESP32 draws: {v, poll_ms, contrast, flip, shift, pages: [{ms, rows: [{t, inv, big}]}]}."""
    now = now or time.time()
    layout = layout or DEFAULT
    pages = [p for p in layout['pages'] if p.get('enabled', True)]
    alerts = data.get('alerts') or []
    high = [a for a in alerts if a.get('level') == 'high']
    out_pages = []
    if layout.get('alert_takeover') and high:
        items = [(a['text'], True, False) for a in high[:4]] + [(a['text'], False, False) for a in alerts if a not in high]
        out_pages.append({'id': '__alert__', 'ms': 4000, 'alert': True,
                          'rows': fill_page(f'! PERINGATAN {len(high)}'.ljust(COLS), items)})
    for i, p in enumerate(pages):
        items = [line for spec in p['rows'] for line in widget_lines(spec, data, now)]
        out_pages.append({'id': p.get('id') or f'p{i + 1}', 'ms': int(p.get('duration_s', 5) * 1000),
                          'rows': fill_page(title_text(p.get('title'), data, now, i + 1, len(pages)), items)})
    dim = layout.get('dim') or {}
    contrast = layout.get('contrast', 160)
    if dim.get('enabled') and not high and in_window(now, dim.get('from', '22:00'), dim.get('to', '06:00')):
        contrast = dim.get('contrast', 20)
    shift = [0, 0]
    if layout.get('pixel_shift'):
        m = int(now // 60) % 4
        shift = [[0, 0], [1, 0], [1, 1], [0, 1]][m]
    return {'v': 2, 'poll_ms': layout.get('poll_ms', 2000), 'contrast': contrast, 'flip': bool(layout.get('flip')),
            'shift': shift, 'pages': out_pages, 'generated': round(now, 1)}
