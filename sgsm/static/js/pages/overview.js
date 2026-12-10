// Ringkasan: everything an operator needs at a glance, updated every second.
import { h, fmt, dur, onLive, held, pill } from '../core.js';
import { alertList, camStatus, pipeMini, nodeCommands } from './common.js';

export function render(view) {
  const body = h('div');
  view.append(h('h1', {}, 'Ringkasan'), h('p', { class: 'subtitle' }, 'Kondisi kamera, STB, sbx dan jaringan secara langsung.'), body);
  return onLive((live) => {
    if (held()) return;
    const cams = live.cams || [];
    const online = cams.filter((c) => c.online);
    const alerts = live.alerts || [];
    const high = alerts.filter((a) => a.level === 'high').length;
    const analysed = online.reduce((s, c) => s + (c.result_fps || 0), 0);
    const worst = Math.max(0, ...online.map((c) => c.e2e_p95 || 0));
    const stb = live.stb || {}, net = live.net || {}, sbx = live.sbx || {};
    body.replaceChildren(
      h('div', { class: 'kpis' },
        kpi('Kamera online', `${online.length}/${cams.length}`, online.length < cams.length ? 'bad' : '', online.length ? `${online.filter((c) => c.alarm).length} alarm` : 'belum ada'),
        kpi('Frame dianalisis', fmt(analysed, 1, ' fps'), sbx.link !== 'aktif' ? 'warn' : '', sbx.link === 'aktif' ? `model ${sbx.profile || '–'}` : 'link sbx dijeda'),
        kpi('Latensi terburuk p95', worst ? fmt(worst, 0, ' ms') : '–', worst > 1500 ? 'warn' : '', 'frame tiba di STB → hasil'),
        kpi('Peringatan', String(alerts.length), high ? 'bad' : alerts.length ? 'warn' : '', `${high} tinggi`),
        kpi('STB', `${fmt(stb.cpu_pct)} % · ${fmt(stb.temp_c)} °C`, (stb.temp_c || 0) >= 75 ? 'warn' : '', `RAM bebas ${fmt(stb.ram_free_mb)} MB`),
        kpi('Internet', net.internet === false ? 'PUTUS' : fmt(net.internet_ms, 0, ' ms'), net.internet === false ? 'bad' : '', `router ${fmt(net.gw_ms, 1, ' ms')}`)),
      h('div', { class: 'grid wide' },
        h('section', { class: `card ${high ? 'bad' : ''}` }, h('h2', {}, 'Peringatan aktif', h('a', { class: 'right small', href: '#jaringan' }, 'jaringan →')), alertList(alerts, 8)),
        ...cams.map(camCard)),
      h('div', { class: 'grid' },
        h('section', { class: 'card' }, h('h2', {}, 'STB (Edge Gateway)', h('a', { class: 'right small', href: '#stb' }, 'detail →')),
          h('dl', { class: 'kv' },
            h('dt', {}, 'CPU / load'), h('dd', {}, `${fmt(stb.cpu_pct)} % · ${(stb.load || []).join(' ')}`),
            h('dt', {}, 'Suhu'), h('dd', {}, fmt(stb.temp_c, 0, ' °C')),
            h('dt', {}, 'RAM terpakai'), h('dd', {}, `${fmt(stb.ram_used_mb)} / ${fmt(stb.ram_total_mb)} MB`),
            h('dt', {}, 'Disk bebas'), h('dd', {}, fmt(stb.disk_free_mb, 0, ' MB')),
            h('dt', {}, 'Uptime'), h('dd', {}, dur(stb.uptime_s)),
            h('dt', {}, 'Gateway'), h('dd', {}, `${live.relay?.mode || '–'} · ${live.relay?.connects ?? 0} koneksi node`)),
          h('div', { class: 'row' }, Object.entries(live.svc || {}).map(([n, s]) => pill(`${s === 'active' ? '●' : '○'} ${n}`, s === 'active' ? 'ok' : 'warn')))),
        h('section', { class: 'card' }, h('h2', {}, 'Inferensi sbx', h('a', { class: 'right small', href: '#inferensi' }, 'kelola →')),
          h('dl', { class: 'kv' },
            h('dt', {}, 'Link'), h('dd', {}, pill(sbx.link || '–', sbx.link === 'aktif' ? 'ok' : 'warn')),
            h('dt', {}, 'Server'), h('dd', {}, sbx.link !== 'aktif' ? 'tidak dihubungi' : sbx.ok ? `siap · ${sbx.server?.workers ?? '–'} worker` : (sbx.error || '–')),
            h('dt', {}, 'Model default'), h('dd', {}, sbx.profile || '–'),
            h('dt', {}, 'CPU server'), h('dd', {}, fmt(sbx.server?.cpu_pct, 0, ' %')),
            h('dt', {}, 'Inferensi p50'), h('dd', {}, fmt(sbx.server?.infer_ms, 0, ' ms')),
            h('dt', {}, 'Kapasitas'), h('dd', {}, fmt(sbx.server?.capacity_fps, 1, ' fps total')))),
        h('section', { class: 'card' }, h('h2', {}, 'Jaringan', h('a', { class: 'right small', href: '#jaringan' }, 'monitor →')),
          h('dl', { class: 'kv' },
            h('dt', {}, 'Uplink'), h('dd', {}, `${net.uplink || '–'} → ${net.gw_ip || '–'}`),
            h('dt', {}, 'Router'), h('dd', {}, fmt(net.gw_ms, 1, ' ms')),
            h('dt', {}, 'Internet'), h('dd', { class: net.internet === false ? 'bad' : '' }, net.internet === false ? 'PUTUS' : fmt(net.internet_ms, 0, ' ms')),
            h('dt', {}, 'DNS'), h('dd', {}, net.dns === false ? 'gagal' : fmt(net.dns_ms, 0, ' ms')),
            h('dt', {}, 'Jam (NTP)'), h('dd', {}, net.ntp ? 'tersinkron' : 'tidak sinkron'),
            h('dt', {}, 'eth1 rx / tx'), h('dd', {}, `${fmt(net.ifaces?.eth1?.rx_kbps, 0)} / ${fmt(net.ifaces?.eth1?.tx_kbps, 0)} KB/s`),
            h('dt', {}, 'Klien STB-CAM'), h('dd', {}, String((live.wifi?.clients || []).length))))));
  });
}

function kpi(label, value, cls, sub) {
  return h('div', { class: `kpi ${cls || ''}` }, h('span', {}, label), h('b', {}, value), h('small', {}, sub || ''));
}

function camCard(c) {
  const [text, cls] = camStatus(c);
  if (!c.online) {
    return h('section', { class: 'card cam-card bad' }, h('div', { class: 'head' }, h('b', {}, c.id), h('span', { class: `pill ${cls}` }, text)),
      h('p', { class: 'dim' }, `Terakhir terlihat ${c.seen ? new Date(c.seen * 1000).toLocaleString('id-ID') : '–'} · fw ${c.fw || '–'}`),
      h('p', { class: 'help' }, 'Cek daya node, Wi-Fi tersimpan, dan jarak ke AP. Node mencari gateway sendiri lewat mDNS.'));
  }
  return h('section', { class: `card cam-card ${cls === 'bad' ? 'bad' : cls === 'warn' ? 'warn' : ''}` },
    h('div', { class: 'head' }, h('a', { href: `#kamera/${encodeURIComponent(c.id)}` }, h('b', {}, c.id)), h('span', { class: `pill ${cls}` }, text),
      h('span', { class: 'right small dim' }, `${c.ssid || '–'} · ${fmt(c.rssi, 0, ' dBm')}`)),
    pipeMini(c),
    h('div', { class: 'row small dim' },
      h('span', {}, `latensi ${fmt(c.e2e_p50)} / ${fmt(c.e2e_p95)} ms`), h('span', {}, `model ${c.profile || '–'}`),
      h('span', {}, `orang ${fmt(c.persons)} · helm ${fmt(c.helmet)} · rompi ${fmt(c.vest)}`)),
    nodeCommands(c));
}
