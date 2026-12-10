// Node: list + one node's settings (desired / reported) and commands.
import { h, api, act, fmt, dur, datetime, onLive, held, role, table, td, pill } from '../core.js';
import { camStatus, nodeCommands } from './common.js';

const HELP = {
  dur_s: 'Lama satu siklus bunyi. Keputusan Anda: 3 dtk, diulang tiap 30 dtk, maksimal 2 siklus per insiden (diatur engine).',
  on_ms: '10–3000 ms, langkah 10 ms (firmware 2.1.1). Di bawah ±100 ms relay mekanis bisa tidak sempat menutup penuh, '
    + 'bunyinya terdengar seperti bunyi terus, dan kontak relay lebih cepat aus. Untuk pola cepat lebih awet pakai transistor/MOSFET.',
  off_ms: '0 = bunyi terus tanpa kedip. Selain 0: 10–3000 ms (catatan sama dengan "Nyala").',
  font: 'Lima ukuran. Semua ukuran menampilkan info yang sama; yang tidak muat digulir otomatis.',
  id: 'Huruf, angka, - atau _ (maks 16). Mengubah ID juga mengubah nama kamera di sbx.',
};

export function render(view, args) {
  let selMac = args[0] || null;
  let dirty = false;
  const list = h('div');
  const detail = h('div');
  view.append(h('h1', {}, 'Node'), h('p', { class: 'subtitle' }, 'Setelan disimpan di gateway dan dikirim ke node (kalau node offline: dikirim saat tersambung lagi).'),
    h('div', { class: 'grid two' }, h('section', { class: 'card' }, h('h2', {}, 'Daftar node'), list), detail));
  let nodes = {};

  async function loadDetail() {
    try { nodes = (await api('/api/overview')).nodes; } catch (e) { detail.replaceChildren(h('p', { class: 'error' }, e.message)); return; }
    const macs = Object.keys(nodes);
    if (!selMac || !nodes[selMac]) selMac = macs[0];
    if (!selMac) { detail.replaceChildren(h('section', { class: 'card' }, h('p', { class: 'empty' }, 'Belum ada node terdaftar. Provision node lewat USB (tools/esp_config.py).'))); return; }
    drawDetail();
  }

  function drawDetail() {
    const n = nodes[selMac];
    const d = n.desired || {}, al = d.alarm || {}, ol = d.oled || {}, cm = d.cam || {};
    const can = role('developer');
    const status = h('span', { class: 'dirty' });
    const save = h('button', { class: 'primary', type: 'submit', disabled: true }, 'Simpan setelan');
    const markDirty = () => { dirty = true; save.disabled = !can; status.textContent = '● ada perubahan belum disimpan'; };
    const field = (label, name, value, attrs, help) => h('label', {}, label, h('input', { name, value, oninput: (ev) => { markDirty(); fastNote(); }, disabled: !can, ...attrs }), help && h('p', { class: 'help' }, help));
    const fastWarn = h('p', { class: 'help warn' });
    const fastNote = () => {
      const on = +form.querySelector('[name=on_ms]')?.value, off = +form.querySelector('[name=off_ms]')?.value;
      const fast = on < 100 || (off > 0 && off < 100);
      fastWarn.hidden = !fast;
      fastWarn.textContent = fast ? `Kedip cepat (${on}/${off} ms): relay mekanis bisa tidak mengikuti dan kontaknya lebih cepat aus.` : '';
    };
    const select = (label, name, value, options, help) => h('label', {}, label,
      h('select', { name, onchange: markDirty, disabled: !can }, options.map(([v, t]) => h('option', { value: v, selected: String(v) === String(value) }, t))), help && h('p', { class: 'help' }, help));
    const form = h('form', { onsubmit: async (ev) => {
      ev.preventDefault();
      const f = new FormData(ev.target);
      const cfg = { alarm: { enabled: f.get('enabled') === '1', dur_s: +f.get('dur_s'), on_ms: +f.get('on_ms'), off_ms: +f.get('off_ms') },
        oled: { rot: +f.get('orot'), font: +f.get('font') }, cam: { rot: +f.get('crot') } };
      if (f.get('id') && f.get('id') !== n.id) cfg.id = f.get('id');
      const r = await act('Simpan setelan', () => api(`/api/nodes/${encodeURIComponent(selMac)}/desired`, cfg));
      if (r) { dirty = false; if (!r.sent) status.textContent = 'tersimpan · node offline, dikirim saat tersambung'; loadDetail(); }
    } },
    h('fieldset', {}, h('legend', {}, 'Alarm buzzer'), h('div', { class: 'form-grid' },
      select('Alarm', 'enabled', al.enabled === false ? 0 : 1, [[1, 'aktif'], [0, 'nonaktif']]),
      field('Durasi satu siklus (detik)', 'dur_s', al.dur_s ?? 3, { type: 'number', min: 1, max: 120, required: true }, HELP.dur_s),
      field('Nyala (ms)', 'on_ms', al.on_ms ?? 500, { type: 'number', min: 10, max: 3000, step: 10, required: true }, HELP.on_ms),
      field('Mati (ms)', 'off_ms', al.off_ms ?? 500, { type: 'number', min: 0, max: 3000, step: 10, required: true }, HELP.off_ms)), fastWarn),
    h('fieldset', {}, h('legend', {}, 'Layar OLED & kamera'), h('div', { class: 'form-grid' },
      select('Ukuran huruf OLED', 'font', ol.font ?? 0, [[0, '1 · kecil'], [1, '2 · kecil sedang'], [2, '3 · sedang'], [3, '4 · sedang besar'], [4, '5 · besar']], HELP.font),
      select('Rotasi OLED', 'orot', ol.rot ?? 0, [[0, '0°'], [1, '180°']]),
      select('Rotasi kamera', 'crot', cm.rot ?? 0, [[0, '0°'], [1, '180°']]),
      field('ID kamera', 'id', n.id || '', { pattern: '[A-Za-z0-9_-]{1,16}' }, HELP.id))),
    h('div', { class: 'row' }, save, status, !can && h('span', { class: 'help' }, 'Peran Anda hanya bisa melihat.')));
    fastNote();
    const live = (S_live().cams || []).find((c) => c.mac === selMac) || { id: n.id, mac: selMac, online: false };
    const [text, cls] = camStatus(live);
    detail.replaceChildren(h('section', { class: 'card' },
      h('h2', {}, n.id || selMac, h('span', { class: `pill ${cls}` }, text), h('span', { class: 'right' }, nodeCommands(live, { full: true }))),
      h('dl', { class: 'kv' },
        h('dt', {}, 'MAC'), h('dd', {}, selMac), h('dt', {}, 'Firmware'), h('dd', {}, n.fw || '–'),
        h('dt', {}, 'Terakhir terlihat'), h('dd', {}, n.seen ? datetime(n.seen) : '–'),
        h('dt', {}, 'Sinkron setelan'), h('dd', {}, n.pending ? pill(`menunggu node (v${n.ver})`, 'warn') : pill(`sinkron v${n.reported_ver ?? n.ver}`, 'ok'))),
      h('h3', {}, 'Setelan'), form,
      h('p', { class: 'help' }, 'Portal Wi-Fi dan factory reset hanya lewat tombol di node (supaya node tidak hilang dari jaringan karena perintah jarak jauh).')));
  }

  function drawList(live) {
    const cams = live.cams || [];
    list.replaceChildren(table(['Node', 'Status', 'fps', 'RSSI', 'Uptime'], cams.map((c) => {
      const [text, cls] = camStatus(c);
      return h('tr', { class: c.mac === selMac ? 'sel' : '' },
        td(h('a', { href: `#node/${encodeURIComponent(c.mac || '')}` }, c.id)), td(h('span', { class: `pill ${cls}` }, text)),
        td(fmt(c.recv_fps, 1)), td(fmt(c.rssi, 0, ' dBm')), td(dur(c.up_s)));
    }), { empty: 'belum ada node' }));
  }
  let S_cache = {};
  const S_live = () => S_cache;
  loadDetail();
  return onLive((live) => { S_cache = live; if (!held()) drawList(live); });
}
