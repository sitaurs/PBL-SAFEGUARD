// Audit: who changed what, with a quick filter.
import { h, api, datetime, table, td } from '../core.js';

export function render(view) {
  let rows = [], filter = '';
  const box = h('div');
  view.append(h('h1', {}, 'Audit'), h('p', { class: 'subtitle' }, 'Setiap login dan perubahan tercatat (300 terakhir).'),
    h('section', { class: 'card' }, h('div', { class: 'row' }, h('input', { placeholder: 'saring: user, aksi, target…', oninput: (e) => { filter = e.target.value.toLowerCase(); paint(); } }),
      h('button', { class: 'right', onclick: load }, 'Muat ulang')), box));
  function paint() {
    const shown = rows.filter((r) => !filter || `${r.user} ${r.action} ${r.target} ${r.detail} ${r.ip}`.toLowerCase().includes(filter));
    box.replaceChildren(table(['Waktu', 'User', 'IP', 'Aksi', 'Target', 'Detail', 'Hasil'], shown.map((r) => h('tr', {},
      td(datetime(r.t)), td(r.user || '–'), td(r.ip), td(r.action), td(r.target || ''), h('td', { class: 'wrap small' }, r.detail || ''),
      h('td', { class: r.ok ? 'ok' : 'bad' }, r.ok ? 'berhasil' : 'gagal')))));
  }
  async function load() { rows = await api('/api/audit?limit=300').catch(() => []); paint(); }
  load();
}
