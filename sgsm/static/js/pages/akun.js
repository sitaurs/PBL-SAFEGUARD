// Akun: own password; owner manages SGSM users and roles.
import { h, api, act, S, role, table, td, datetime, pill } from '../core.js';

const ROLE_INFO = {
  owner: 'semua, termasuk link sbx, restart service, pengguna',
  developer: 'setelan node, model, OLED; tanpa link sbx, service, pengguna',
  operator: 'lihat semua + tes alarm, stop, mute',
};

export function render(view) {
  const cards = h('div', { class: 'grid wide' });
  view.append(h('h1', {}, 'Akun'), h('p', { class: 'subtitle' }, `Masuk sebagai ${S.me.user} (${S.me.role}).`), cards);
  async function load() {
    const pw = h('form', { onsubmit: async (ev) => {
      ev.preventDefault();
      const f = new FormData(ev.target);
      if (f.get('new') !== f.get('new2')) { act('Ganti password', () => Promise.reject(new Error('password baru tidak sama'))); return; }
      if (await act('Ganti password', () => api('/api/me/password', { old: f.get('old'), new: f.get('new') }))) window.dispatchEvent(new Event('sgsm-logout'));
    } },
    h('label', {}, 'Password lama', h('input', { name: 'old', type: 'password', autocomplete: 'current-password', required: true })),
    h('label', {}, 'Password baru (min. 10 karakter)', h('input', { name: 'new', type: 'password', minlength: 10, autocomplete: 'new-password', required: true })),
    h('label', {}, 'Ulangi password baru', h('input', { name: 'new2', type: 'password', minlength: 10, autocomplete: 'new-password', required: true })),
    h('div', { class: 'row' }, h('button', { class: 'primary', type: 'submit' }, 'Ganti password')));
    const list = [h('section', { class: 'card' }, h('h2', {}, 'Password saya'), pw,
      h('h3', {}, 'Peran'), table(['Peran', 'Boleh'], Object.entries(ROLE_INFO).map(([r, t]) => h('tr', {}, td(pill(r, r === S.me.role ? 'ok' : '')), h('td', { class: 'wrap' }, t)))))];
    if (role('owner')) {
      const users = await api('/api/users').catch(() => []);
      list.push(h('section', { class: 'card' }, h('h2', {}, 'Pengguna SGSM'),
        table(['Nama', 'Peran', 'Password diubah'], users.map((u) => h('tr', {}, td(u.name), td(u.role), td(datetime(u.changed))))),
        h('h3', {}, 'Tambah / ubah pengguna'),
        h('form', { onsubmit: async (ev) => {
          ev.preventDefault();
          const f = new FormData(ev.target);
          if (await act('Simpan pengguna', () => api('/api/users', { name: f.get('name'), role: f.get('role'), password: f.get('password') }))) load();
        } }, h('div', { class: 'form-grid' },
          h('label', {}, 'Nama', h('input', { name: 'name', pattern: '[a-z0-9_.-]{3,32}', required: true, placeholder: 'huruf kecil' })),
          h('label', {}, 'Peran', h('select', { name: 'role' }, Object.keys(ROLE_INFO).map((r) => h('option', { value: r, selected: r === 'operator' }, r)))),
          h('label', {}, 'Password (min. 10)', h('input', { name: 'password', type: 'password', minlength: 10, required: true, autocomplete: 'new-password' }))),
        h('div', { class: 'row' }, h('button', { type: 'submit' }, 'Simpan pengguna')),
        h('p', { class: 'help' }, 'Mengubah password/peran pengguna yang sudah ada juga memutus sesinya.'))));
    }
    cards.replaceChildren(...list);
  }
  load();
}
