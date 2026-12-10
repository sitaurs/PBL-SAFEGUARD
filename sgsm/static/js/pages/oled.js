// OLED STB: layout editor for the STB monitor (SH1106 128x64) with a live preview.
// The preview is rendered by the same code on the STB (stb_status.py) that feeds the real OLED.
import { h, api, act, role, confirmBox, since, toast, S } from '../core.js';

const SCALE = 4;

export function render(view) {
  let layout = null, saved = null, catalog = null, seen = null, preview = null, page = 0, auto = true, dirty = false;
  let timer = null, cycle = null, debounce = null;
  const can = role('developer');
  const editor = h('div');
  const canvas = h('canvas', { class: 'oled', width: 128 * SCALE, height: 64 * SCALE });
  const pageBtns = h('div', { class: 'seg' });
  const info = h('div', { class: 'small dim' });
  const seenBox = h('div');
  const saveBtn = h('button', { class: 'primary', disabled: true, onclick: () => save() }, 'Simpan ke OLED');
  const revertBtn = h('button', { disabled: true, onclick: () => { layout = clone(saved); setDirty(false); draw(); } }, 'Batalkan perubahan');
  const dirtyText = h('span', { class: 'dirty' });
  view.append(h('h1', {}, 'OLED STB'),
    h('p', { class: 'subtitle' }, 'Atur halaman yang tampil di monitor STB (ESP32 atau NodeMCU ESP8266 + SH1106 128×64). Pratinjau memakai data langsung dan renderer yang sama dengan layar asli.'),
    h('div', { class: 'grid two' },
      h('section', { class: 'card' }, h('h2', {}, 'Tata letak', h('span', { class: 'right row' }, revertBtn, saveBtn)), dirtyText, editor),
      h('section', { class: 'card sticky' }, h('h2', {}, 'Pratinjau'),
        h('div', { class: 'oled-wrap' }, canvas, h('div', { class: 'row' }, pageBtns,
          h('label', { class: 'right' }, h('input', { type: 'checkbox', checked: auto, onchange: (e) => { auto = e.target.checked; } }), 'ganti halaman otomatis')), info),
        h('h3', {}, 'Monitor STB'), seenBox,
        h('p', { class: 'help' }, 'NodeMCU firmware 2.0: klik tombol untuk halaman berikutnya (mode manual); tahan 2 detik untuk menu. Di menu, klik untuk pindah dan tahan untuk memilih/menyimpan. Aktifkan kembali pergantian otomatis melalui menu Mode halaman. Isi halaman, ukuran huruf per widget, rotasi, kontras, dan mode malam mengikuti pengaturan SGSM di sini.'))));

  const clone = (x) => JSON.parse(JSON.stringify(x));
  function setDirty(v) {
    dirty = v;
    saveBtn.disabled = !v || !can;
    revertBtn.disabled = !v;
    dirtyText.textContent = v ? '● ada perubahan belum disimpan (pratinjau sudah memakai perubahan ini)' : '';
  }
  function changed() { setDirty(true); clearTimeout(debounce); debounce = setTimeout(refresh, 250); }

  async function load() {
    let d;
    try { d = await api('/api/oled'); } catch (e) { editor.replaceChildren(h('p', { class: 'error' }, e.message)); return; }
    catalog = d.catalog; seen = d.seen;
    layout = clone(d.layout); saved = clone(d.layout);
    setDirty(false);
    draw();
    refresh();
  }

  async function refresh() {
    try { preview = await api('/api/oled/preview', layout); } catch (e) { info.textContent = `pratinjau gagal: ${e.message}`; return; }
    paint();
  }

  async function save() {
    if (!(await confirmBox({ title: 'Simpan tata letak?', text: 'Layar STB memakai tata letak baru pada pengambilan berikutnya (±2 dtk). Versi lama disimpan di riwayat.', ok: 'Simpan' }))) return;
    if (await act('Simpan OLED', () => api('/api/oled', layout))) { saved = clone(layout); setDirty(false); }
  }

  // ---------------------------------------------------------------- editor
  function draw() {
    if (!layout) return;
    const widgets = Object.entries(catalog.widgets);
    const camIds = (S.live?.cams || []).map((c) => c.id);
    const num = (label, obj, key, min, max, step, help) => h('label', {}, label, h('input', { type: 'number', min, max, step, value: obj[key], disabled: !can,
      oninput: (e) => { obj[key] = +e.target.value; changed(); } }), help && h('p', { class: 'help' }, help));
    const chk = (label, obj, key, help) => h('label', {}, h('input', { type: 'checkbox', checked: obj[key], disabled: !can,
      onchange: (e) => { obj[key] = e.target.checked; changed(); } }), label, help && h('p', { class: 'help' }, help));
    const contrastOut = h('b', {}, String(layout.contrast));
    const pages = layout.pages;
    editor.replaceChildren(
      h('fieldset', {}, h('legend', {}, 'Umum'), h('div', { class: 'form-grid' },
        h('label', {}, 'Kontras ', contrastOut, h('input', { type: 'range', min: 0, max: 255, value: layout.contrast, disabled: !can,
          oninput: (e) => { layout.contrast = +e.target.value; contrastOut.textContent = e.target.value; changed(); } })),
        num('Ambil data tiap (ms)', layout, 'poll_ms', 1000, 10000, 500, 'Lebih jarang = beban Wi-Fi lebih ringan.'),
        chk('Putar layar 180°', layout, 'flip'),
        chk('Peringatan tinggi tampil dulu', layout, 'alert_takeover', 'Halaman PERINGATAN muncul di awal setiap putaran selama ada peringatan tinggi.'),
        chk('Geser piksel tiap menit', layout, 'pixel_shift', 'Mengurangi burn-in OLED karena teks diam berjam-jam.'))),
      h('fieldset', {}, h('legend', {}, 'Mode malam (redup)'), h('div', { class: 'form-grid' },
        chk('Aktif', layout.dim, 'enabled'),
        h('label', {}, 'Dari', h('input', { type: 'time', value: layout.dim.from, disabled: !can, onchange: (e) => { layout.dim.from = e.target.value; changed(); } })),
        h('label', {}, 'Sampai', h('input', { type: 'time', value: layout.dim.to, disabled: !can, onchange: (e) => { layout.dim.to = e.target.value; changed(); } })),
        num('Kontras malam', layout.dim, 'contrast', 0, 255, 5, 'Saat ada peringatan tinggi, layar tetap terang.'))),
      ...pages.map((p, i) => pageCard(p, i, widgets, camIds)),
      can && h('div', { class: 'row' },
        h('button', { disabled: pages.length >= 8, onclick: () => { pages.push({ id: `p${Date.now() % 1e5}`, title: 'HALAMAN BARU', enabled: true, duration_s: 5, rows: [{ w: 'stb.cpu' }] }); changed(); draw(); } }, '+ Tambah halaman'),
        h('button', { class: 'right', onclick: async () => {
          if (!(await confirmBox({ title: 'Kembali ke tata letak bawaan?', text: 'Perubahan Anda di editor diganti bawaan (belum disimpan sampai Anda klik Simpan).', ok: 'Pakai bawaan' }))) return;
          layout = clone(catalog.default); changed(); draw();
        } }, 'Pakai bawaan')),
      h('p', { class: 'help' }, 'Token judul: {hhmm} jam, {uptime} lama STB menyala, {host} nama STB. Satu halaman = 1 baris judul + 7 baris (widget besar memakai 2 baris). Widget kamera "semua" diulang untuk tiap kamera.'));
  }

  function pageCard(p, i, widgets, camIds) {
    const pages = layout.pages;
    const used = p.rows.reduce((n, r) => n + (catalog.widgets[r.w]?.rows || 1) * (catalog.widgets[r.w]?.cam && (r.cam || '*') === '*' ? Math.max(1, camIds.length) : 1), 0);
    const move = (arr, a, b) => { if (b < 0 || b >= arr.length) return; [arr[a], arr[b]] = [arr[b], arr[a]]; changed(); draw(); };
    return h('div', { class: `page-card ${p.enabled ? '' : 'off'}` },
      h('div', { class: 'ph' },
        h('label', {}, h('input', { type: 'checkbox', checked: p.enabled, disabled: !can, onchange: (e) => { p.enabled = e.target.checked; changed(); draw(); } }), `Hal ${i + 1}`),
        h('input', { class: 'title', value: p.title, maxlength: 40, disabled: !can, placeholder: 'judul halaman', oninput: (e) => { p.title = e.target.value; changed(); } }),
        h('label', {}, h('input', { type: 'number', min: 1, max: 60, step: 1, value: p.duration_s, disabled: !can, oninput: (e) => { p.duration_s = +e.target.value; changed(); } }), ' dtk'),
        h('button', { class: 'small', title: 'ke atas', disabled: !can || i === 0, onclick: () => move(pages, i, i - 1) }, '↑'),
        h('button', { class: 'small', title: 'ke bawah', disabled: !can || i === pages.length - 1, onclick: () => move(pages, i, i + 1) }, '↓'),
        h('button', { class: 'small danger', title: 'hapus halaman', disabled: !can || pages.length <= 1, onclick: () => { pages.splice(i, 1); changed(); draw(); } }, '✕'),
        h('button', { class: 'small', onclick: () => { page = pageIndexFor(i); auto = false; paint(); } }, 'lihat')),
      h('div', { class: `small ${used > 7 ? 'warn' : 'dim'}` }, `${used} dari 7 baris terpakai${used > 7 ? ' — sisanya tidak tampil' : ''}`),
      ...p.rows.map((r, j) => {
        const meta = catalog.widgets[r.w] || {};
        return h('div', { class: 'wrow' },
          h('select', { disabled: !can, onchange: (e) => { r.w = e.target.value; if (!catalog.widgets[r.w].cam) delete r.cam; else r.cam ||= '*'; changed(); draw(); } },
            widgets.map(([id, w]) => h('option', { value: id, selected: id === r.w }, `${w.label}${w.rows > 1 && !/besar/i.test(w.label) ? ' (besar)' : ''}`))),
          meta.cam ? h('select', { disabled: !can, onchange: (e) => { r.cam = e.target.value; changed(); draw(); } },
            h('option', { value: '*', selected: (r.cam || '*') === '*' }, 'semua kamera'), camIds.map((c) => h('option', { value: c, selected: r.cam === c }, c)))
            : (r.w === 'text' || r.w === 'big.text') ? h('input', { value: r.text || '', maxlength: 25, disabled: !can, placeholder: 'teks', oninput: (e) => { r.text = e.target.value; changed(); } })
              : h('select', { disabled: !can, onchange: (e) => { if (e.target.value === 'auto') delete r.inv; else r.inv = e.target.value === '1'; changed(); } },
                h('option', { value: 'auto', selected: r.inv === undefined }, 'sorot otomatis'), h('option', { value: '1', selected: r.inv === true }, 'selalu sorot'),
                h('option', { value: '0', selected: r.inv === false }, 'tanpa sorot')),
          h('span', { class: 'row' },
            h('button', { class: 'small', disabled: !can || j === 0, onclick: () => move(p.rows, j, j - 1) }, '↑'),
            h('button', { class: 'small', disabled: !can || j === p.rows.length - 1, onclick: () => move(p.rows, j, j + 1) }, '↓'),
            h('button', { class: 'small danger', disabled: !can, onclick: () => { p.rows.splice(j, 1); changed(); draw(); } }, '✕')),
          h('div', { class: 'ex' }, `contoh: ${meta.example || '—'}`));
      }),
      can && h('button', { class: 'small', disabled: p.rows.length >= 12, onclick: () => { p.rows.push({ w: 'blank' }); changed(); draw(); } }, '+ baris'));
  }

  // index in the rendered pages (an alert page may come first)
  function pageIndexFor(i) {
    const enabled = layout.pages.map((p, k) => (p.enabled ? k : -1)).filter((k) => k >= 0);
    const pos = enabled.indexOf(i);
    const alertFirst = preview?.pages?.[0]?.alert ? 1 : 0;
    return pos < 0 ? 0 : pos + alertFirst;
  }

  // ---------------------------------------------------------------- preview canvas
  function paint() {
    if (!preview) return;
    const pages = preview.pages || [];
    if (page >= pages.length) page = 0;
    pageBtns.replaceChildren(...pages.map((p, i) => h('button', { class: i === page ? 'on' : '', onclick: () => { page = i; auto = false; paint(); } },
      p.alert ? '!' : String(i + 1 - (pages[0]?.alert ? 1 : 0)))));
    const ctx = canvas.getContext('2d');
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    if (preview.flip) { ctx.translate(canvas.width, canvas.height); ctx.rotate(Math.PI); }
    const [sx, sy] = preview.shift || [0, 0];
    ctx.globalAlpha = 0.35 + 0.65 * (preview.contrast / 255);
    const col = '#8fe3ff';
    let y = 0;
    for (const row of (pages[page] || { rows: [] }).rows) {
      const big = !!row.big, rh = (big ? 16 : 8) * SCALE, cols = big ? 18 : 25;
      const cw = (128 * SCALE) / cols;
      if (row.inv) { ctx.fillStyle = col; ctx.fillRect(0, y + sy * SCALE, canvas.width, rh); }
      ctx.fillStyle = row.inv ? '#000' : col;
      ctx.font = `bold ${big ? 13 * SCALE : 7.4 * SCALE}px ui-monospace, "DejaVu Sans Mono", monospace`;
      ctx.textBaseline = 'alphabetic';
      [...row.t].forEach((ch, k) => ctx.fillText(ch, sx * SCALE + k * cw + 1, y + sy * SCALE + rh - (big ? 3 : 1.6) * SCALE));
      y += rh;
    }
    ctx.globalAlpha = 1;
    const p = pages[page];
    info.textContent = `halaman ${page + 1}/${pages.length}${p?.alert ? ' (PERINGATAN)' : ''} · tampil ${(p?.ms || 0) / 1000} dtk · kontras ${preview.contrast}${preview.contrast !== layout.contrast ? ' (mode malam)' : ''} · geser ${preview.shift?.join(',')}`;
  }

  async function refreshSeen() {
    try { seen = (await api('/api/oled')).seen; } catch (e) { /* keep last */ }
    seenBox.replaceChildren(seen?.t
      ? h('p', { class: seen.ago_s > 10 ? 'warn' : 'ok' }, `Monitor terakhir mengambil tata letak ${since(seen.t)} lalu dari ${seen.ip} (${seen.count}× sejak STB-status menyala).`)
      : h('p', { class: 'warn' }, 'Belum ada monitor yang mengambil tata letak sejak layanan menyala. Pastikan monitor terhubung ke STB-CAM dan memakai firmware dengan dukungan OLED SGSM (NodeMCU 2.0 atau lebih baru).'));
  }

  load();
  refreshSeen();
  timer = setInterval(() => { if (!document.hidden) refresh(); }, 2000);
  const seenTimer = setInterval(refreshSeen, 10000);
  let tick = 0;
  cycle = setInterval(() => {
    if (!auto || !preview) return;
    tick += 500;
    const ms = preview.pages?.[page]?.ms || 5000;
    if (tick >= ms) { tick = 0; page = (page + 1) % (preview.pages?.length || 1); paint(); }
  }, 500);
  return () => { clearInterval(timer); clearInterval(cycle); clearInterval(seenTimer); clearTimeout(debounce); if (dirty) toast('Perubahan OLED belum disimpan', 'bad'); };
}
