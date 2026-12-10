// Inferensi & model: sandbox identity, STB→sbx link, server load, model profile (global / per camera).
import { h, api, act, fmt, onLive, held, role, confirmBox, table, td, pill } from '../core.js';

export function render(view) {
  const top = h('div', { class: 'grid' });
  const liveBox = h('div');
  const models = h('section', { class: 'card' }, h('h2', {}, 'Model'), h('p', { class: 'dim' }, 'memuat…'));
  view.append(h('h1', {}, 'Inferensi & model'),
    h('p', { class: 'subtitle' }, 'Server YOLO di Docker sandbox (sbx). STB meneruskan frame lewat satu link per kamera dan menerima hasil per frame.'),
    top, liveBox, h('div', { class: 'grid wide' }, models));

  async function loadTop() {
    let sb;
    try { sb = await api('/api/sandbox'); } catch (e) { top.replaceChildren(h('p', { class: 'error' }, e.message)); return; }
    const urlBox = h('dd', {}, sb.host_masked || '–');
    const idBox = h('dd', { class: 'small' }, sb.id || '–');
    const on = sb.link === 'aktif';
    top.replaceChildren(
      h('section', { class: 'card' }, h('h2', {}, 'Sandbox'),
        h('dl', { class: 'kv' },
          h('dt', {}, 'Nama'), h('dd', {}, sb.name || '–'), h('dt', {}, 'ID'), idBox,
          h('dt', {}, 'Alamat'), urlBox),
        h('p', { class: 'help' }, sb.why_masked),
        role('owner') && h('div', { class: 'row' }, h('button', { class: 'small', onclick: async () => {
          if (!(await confirmBox({ title: 'Tampilkan alamat sandbox?', text: 'Alamat ini dicatat di audit. Membukanya saat sandbox berhenti akan menyalakannya (dan ditagih).', ok: 'Tampilkan' }))) return;
          const r = await act('Alamat sandbox', () => api('/api/sandbox/url'));
          if (r && r.id) idBox.textContent = r.id;
          if (r && r.viewer) urlBox.replaceChildren(h('a', { href: r.viewer, target: '_blank', rel: 'noopener noreferrer' }, r.viewer), h('div', { class: 'small dim' }, `kamera: ${r.camera_ws}`));
        } }, 'Tampilkan alamat'))),
      h('section', { class: `card ${on ? '' : 'warn'}` }, h('h2', {}, 'Link STB → sbx', pill(on ? 'aktif' : 'dijeda', on ? 'ok' : 'warn')),
        h('p', {}, on ? 'Frame setiap kamera dikirim ke sbx dan hasilnya kembali ke STB.' : 'STB tidak menghubungi sandbox sama sekali: kamera tidak dianalisis, sandbox yang berhenti tidak terbangun dan tidak ditagih.'),
        h('p', { class: 'help' }, 'Menyalakan/mematikan sandbox dari sini (dengan Docker PAT) menyusul. Sekarang: sandbox dinyalakan lewat laptop, lalu link diaktifkan di sini.'),
        role('owner') ? h('div', { class: 'row' }, h('button', { class: on ? 'danger' : 'primary', onclick: async () => {
          const ok = await confirmBox(on
            ? { title: 'Jeda link?', text: 'Kamera tetap mengirim ke STB, tapi tidak dianalisis sampai link diaktifkan lagi.', ok: 'Jeda', danger: true }
            : { title: 'Aktifkan link?', text: 'STB akan menghubungi sandbox. Kalau sandbox sedang berhenti, sandbox menyala dan mulai ditagih.', ok: 'Aktifkan' });
          if (!ok) return;
          if (await act('Link', () => api('/api/inference/link', { enabled: !on }))) setTimeout(() => { loadTop(); loadModels(); }, 2500);
        } }, on ? 'Jeda link' : 'Aktifkan link')) : h('p', { class: 'help' }, 'Hanya owner yang bisa mengubah link.')));
  }

  async function loadModels() {
    let o;
    try { o = await api('/api/inference'); } catch (e) { models.replaceChildren(h('h2', {}, 'Model'), h('p', { class: 'error' }, e.message)); return; }
    const m = o.models;
    if (!m) {
      models.replaceChildren(h('h2', {}, 'Model'), h('p', { class: 'dim' }, o.link === 'aktif' ? (o.error || 'server belum menjawab') : 'Aktifkan link untuk melihat dan mengganti model.'));
      return;
    }
    const can = role('developer');
    const sel = (camera, current, allowNull) => h('select', { disabled: !can, onchange: async (ev) => {
      const profile = ev.target.value === '' ? null : ev.target.value;
      if (await act(`Model ${camera === '*' ? 'global' : camera}`, () => api('/api/models/profile', { camera, profile }))) loadModels();
    } }, allowNull && h('option', { value: '', selected: current === null }, '— ikut global —'),
    m.loaded.map((p) => h('option', { value: p, selected: p === current }, `${p} · ${PROFILE_INFO[p] || ''}`)));
    models.replaceChildren(h('h2', {}, 'Model'),
      h('div', { class: 'form-grid' }, h('label', {}, 'Model global (default semua kamera)', sel('*', m.default, false),
        h('p', { class: 'help' }, 'Ganti model tanpa restart: semua profil sudah dimuat di tiap worker.'))),
      h('h3', {}, 'Per kamera (override)'),
      table(['Kamera', 'Status', 'Dipakai', 'Override', ''], Object.entries(m.cameras).map(([cam, c]) => h('tr', {},
        td(cam), td(c.online ? pill('online', 'ok') : pill('offline')), td(c.active), td(sel(cam, c.override, true)),
        td(!c.online && can ? h('button', { class: 'small', onclick: async () => {
          if (!(await confirmBox({ title: `Hapus ${cam} dari daftar sbx?`, text: 'Hanya menghapus catatan kamera offline di server sbx. Kalau kamera tersambung lagi, ia muncul lagi.', ok: 'Hapus' }))) return;
          if (await act('Hapus kamera', () => api('/api/models/forget', { camera: cam }))) loadModels();
        } }, 'Hapus') : ''))), { empty: 'belum ada kamera di sbx' }),
      h('h3', {}, 'File model'),
      table(['Profil', 'File', 'SHA-256', 'Keterangan'], Object.entries(m.files).map(([p, f]) =>
        h('tr', {}, td(p), td(f.models.join(' + ')), td(f.sha256.join(' · ')), h('td', { class: 'wrap' }, PROFILE_INFO[p] || '')))));
  }

  loadTop();
  loadModels();
  return onLive((live) => {
    if (held()) return;
    const s = live.sbx || {}, srv = s.server || {};
    const cams = (live.cams || []).filter((c) => c.online);
    liveBox.replaceChildren(h('div', { class: 'kpis' },
      h('div', { class: 'kpi' }, h('span', {}, 'CPU server sbx'), h('b', {}, fmt(srv.cpu_pct, 0, ' %')), h('small', {}, `${srv.workers ?? '–'} worker`)),
      h('div', { class: 'kpi' }, h('span', {}, 'Inferensi p50'), h('b', {}, fmt(srv.infer_ms, 0, ' ms')), h('small', {}, 'antrean + YOLO')),
      h('div', { class: 'kpi' }, h('span', {}, 'Kapasitas'), h('b', {}, fmt(srv.capacity_fps, 1, ' fps')), h('small', {}, 'semua kamera')),
      h('div', { class: 'kpi' }, h('span', {}, 'Hasil diterima STB'), h('b', {}, fmt(cams.reduce((a, c) => a + (c.result_fps || 0), 0), 1, ' fps')), h('small', {}, `${cams.length} kamera`))),
    h('section', { class: 'card' }, h('h2', {}, 'Link per kamera'),
      table(['Kamera', 'Status', 'Ke sbx', 'Hasil', 'Dilewati sbx', 'Drop di STB', 'STB→hasil p50/p95', 'Server', 'Jaringan', 'Error'],
        cams.map((c) => h('tr', {}, td(c.id), td(pill(c.link_state || '–', c.link_state === 'up' ? 'ok' : 'warn')), td(fmt(c.sent_fps, 1)),
          td(fmt(c.result_fps, 1)), td(fmt(c.skip_fps, 1)), td(fmt(c.drop_fps, 1)), td(`${fmt(c.e2e_p50)} / ${fmt(c.e2e_p95)} ms`),
          td(fmt(c.server_ms, 0, ' ms')), td(fmt(c.net_ms, 0, ' ms')), h('td', { class: 'wrap small' }, c.link_error || '–'))),
        { empty: 'tidak ada kamera online' })));
  });
}

const PROFILE_INFO = {
  v3: 'YOLO11s pbl26-mralb/3, dataset gabungan, mAP50 93,96',
  v1: 'YOLO11s pbl26-mralb/1, dataset asli (fine-tune v3), mAP50 97,44',
  pbl: 'repo pbl-ppe: YOLOv8n helm/rompi + YOLOv8n orang',
};
