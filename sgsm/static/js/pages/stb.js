// STB & service: system, services (restart for owner) and a log viewer with search and auto-follow.
import { h, api, act, fmt, dur, onLive, held, role, confirmBox, table, td, pill } from '../core.js';

const SERVICE_INFO = {
  'flint-relay': 'Edge Gateway: node, link sbx, perintah alarm',
  'stb-status': 'data + tata letak untuk OLED monitor STB',
  'avahi-daemon': 'mDNS: node menemukan STB (armbian.local, _safeguard._tcp)',
  NetworkManager: 'eth1, AP STB-CAM',
  chrony: 'sinkron jam (NTP)',
  sgsm: 'konsol ini',
};

export function render(view) {
  const sys = h('div', { class: 'grid' });
  const svc = h('section', { class: 'card' }, h('h2', {}, 'Service'));
  const logPre = h('pre', { class: 'log' }, 'Pilih "Log" pada service.');
  let logName = null, follow = false, lines = [], filter = '';
  const logTitle = h('span', {}, 'Log');
  const search = h('input', { placeholder: 'cari di log…', oninput: (e) => { filter = e.target.value.toLowerCase(); paintLog(); } });
  const followBox = h('label', {}, h('input', { type: 'checkbox', onchange: (e) => { follow = e.target.checked; } }), 'ikuti (5 dtk)');
  view.append(h('h1', {}, 'STB & service'), h('p', { class: 'subtitle' }, 'Kondisi STB HG680P dan service yang berjalan.'), sys,
    h('div', { class: 'grid wide' }, svc, h('section', { class: 'card' }, h('h2', {}, logTitle, h('span', { class: 'right row' }, search, followBox)), logPre)));

  function paintLog() {
    const shown = filter ? lines.filter((l) => l.toLowerCase().includes(filter)) : lines;
    logPre.textContent = shown.join('\n') || '(kosong)';
    logPre.scrollTop = logPre.scrollHeight;
  }
  async function loadLog(name) {
    logName = name;
    logTitle.textContent = `Log · ${name}`;
    const r = await api(`/api/services/${name}/logs?n=300`).catch((e) => ({ lines: [e.message] }));
    lines = r.lines;
    paintLog();
  }
  const logTimer = setInterval(() => { if (follow && logName && !document.hidden) loadLog(logName); }, 5000);

  const off = onLive((live) => {
    if (held()) return;
    const s = live.stb || {};
    sys.replaceChildren(
      h('section', { class: 'card' }, h('h2', {}, 'Sistem'), h('dl', { class: 'kv' },
        h('dt', {}, 'Host'), h('dd', {}, s.host || '–'), h('dt', {}, 'CPU'), h('dd', {}, `${fmt(s.cpu_pct)} % · load ${(s.load || []).join(' ')}`),
        h('dt', {}, 'Suhu'), h('dd', { class: (s.temp_c || 0) >= 75 ? 'warn' : '' }, fmt(s.temp_c, 0, ' °C')),
        h('dt', {}, 'RAM'), h('dd', {}, `${fmt(s.ram_used_mb)} / ${fmt(s.ram_total_mb)} MB terpakai`),
        h('dt', {}, 'Disk bebas'), h('dd', { class: (s.disk_free_mb || 1e9) < 200 ? 'bad' : '' }, `${fmt(s.disk_free_mb)} / ${fmt(s.disk_total_mb)} MB`),
        h('dt', {}, 'Uptime'), h('dd', {}, dur(s.uptime_s)),
        h('dt', {}, 'IP LAN / AP'), h('dd', {}, `${s.lan_ip || '–'} / ${s.ap_ip || '–'}`))),
      h('section', { class: 'card' }, h('h2', {}, 'Gateway'), h('dl', { class: 'kv' },
        h('dt', {}, 'Mode'), h('dd', {}, live.relay?.mode || '–'), h('dt', {}, 'Uptime relay'), h('dd', {}, dur(live.relay?.uptime_s)),
        h('dt', {}, 'Koneksi node (total)'), h('dd', {}, fmt(live.relay?.connects)),
        h('dt', {}, 'Error terakhir'), h('dd', {}, live.relay?.last_error ? `${live.relay.last_error.text} (${live.relay.last_error.camera}, ${dur(live.relay.last_error.ago_s)} lalu)` : '–'))));
    svc.replaceChildren(h('h2', {}, 'Service'), table(['Service', 'Status', 'Fungsi', ''], Object.entries(live.svc || {}).map(([n, st]) => h('tr', {},
      td(n), td(pill(st, st === 'active' ? 'ok' : 'bad')), h('td', { class: 'wrap small dim' }, SERVICE_INFO[n] || ''),
      td(h('span', { class: 'row' }, h('button', { class: 'small', onclick: () => loadLog(n) }, 'Log'),
        role('owner') && !['sgsm', 'NetworkManager'].includes(n) && h('button', { class: 'small danger', onclick: async () => {
          if (!(await confirmBox({ title: `Restart ${n}?`, text: n === 'flint-relay' ? 'Semua node putus beberapa detik lalu tersambung lagi.' : 'Service berhenti sebentar lalu jalan lagi.', ok: 'Restart', danger: true }))) return;
          await act(`Restart ${n}`, () => api(`/api/services/${n}/restart`, {}));
        } }, 'Restart')))))));
  });
  return () => { off(); clearInterval(logTimer); };
}
