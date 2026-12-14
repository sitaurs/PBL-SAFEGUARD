// Insiden & APD: live decisions of the decision engine (engine/service.py) per camera, incident history,
// and recording of test sessions (raw results + decisions, for replay/tuning).
import { h, api, act, fmt, role, confirmBox, table, td, pill, since, clock, datetime, dur, held } from '../core.js';

const MODE = { normal: ['normal', ''], degraded: ['lambat', 'warn'], critical: ['kritis', 'warn'], stale: ['putus', 'bad'] };
const LABEL = { P: ['PAKAI', ''], M: ['TIDAK PAKAI', 'bad'], U: ['tidak bisa dinilai', 'dim'] };
const STATE = { unverified: ['belum dicek', 'dim'], compliant: ['aman', ''], suspected: ['dicurigai', 'warn'],
  violation: ['MELANGGAR', 'bad'], recovering: ['mulai pulih', 'warn'] };
const KIND = { helmet: 'helm', vest: 'rompi' };
const EVENT = { incident_open: 'insiden dibuka', incident_close: 'insiden ditutup', buzzer: 'buzzer', muted: 'dibisukan',
  mode: 'mode kamera', exited: 'pelanggar keluar', reset: 'riwayat direset', alarm_error: 'alarm gagal', violation: 'melanggar', resolved: 'pulih' };

export function render(view) {
  const can = role('developer');
  const top = h('div');
  const cams = h('div', { class: 'grid wide' });
  const hist = h('section', { class: 'card' }, h('h2', {}, 'Riwayat insiden'), h('p', { class: 'dim' }, 'memuat…'));
  view.append(h('h1', {}, 'Insiden & APD'),
    h('p', { class: 'subtitle' }, 'Keputusan APD, status filter waktu, insiden dan buzzer. Lokasi engine dan koneksi gateway ditampilkan di bawah.'),
    top, cams, hist);
  let labelInput = null;

  async function tick() {
    if (held()) return;
    let st;
    try { st = await api('/api/engine/state'); } catch (e) {
      top.replaceChildren(h('section', { class: 'card bad' }, h('h2', {}, 'Decision engine'), h('p', {}, e.message),
        h('p', { class: 'help' }, 'Service safeguard-engine. Status dan restart: halaman STB & service.')));
      cams.replaceChildren();
      return;
    }
    renderTop(st);
    cams.replaceChildren(...Object.values(st.cameras).map((c) => camCard(c, st.t)));
    if (!Object.keys(st.cameras).length) cams.replaceChildren(h('section', { class: 'card' }, h('p', { class: 'dim' }, 'Belum ada kamera dengan link inferensi aktif.')));
  }

  // built once (typing a session name must not be interrupted by the 1 s refresh); only the texts change
  const recBox = h('div');
  const engineDl = h('dl', { class: 'kv' });
  const recState = h('div');
  labelInput = h('input', { placeholder: 'nama sesi, mis. skenario-1-lepas-helm', maxlength: 40 });
  const startBtn = h('button', { class: 'primary', onclick: async () => {
    if (await act('Rekam', () => api('/api/engine/record', { on: true, label: labelInput.value || 'sesi' }))) { labelInput.value = ''; tick(); loadRecs(); }
  } }, 'Mulai rekam');
  const stopBtn = h('button', { class: 'danger', onclick: async () => {
    if (await act('Rekam', () => api('/api/engine/record', { on: false }))) { tick(); loadRecs(); }
  } }, 'Hentikan rekaman');
  const controls = can ? h('div', { class: 'row' }, labelInput, startBtn, stopBtn) : h('p', { class: 'help' }, 'Hanya developer/owner yang bisa merekam.');
  const topCard = h('section', { class: 'card' }, h('h2', {}, 'Decision engine', h('span', { class: 'right' }, pill('berjalan', 'ok'))),
    engineDl, h('h3', {}, 'Rekam sesi tes'), recState, controls,
    h('p', { class: 'help' }, 'Menyimpan kotak deteksi tiap frame + keputusan engine (bukan video), ±16 MB/jam per kamera di 15 fps. Bisa diputar ulang dengan setelan lain: python3 engine/replay.py FILE --set temporal.helmet.window_n=6. Berhenti sendiri di 150 MB atau kalau disk STB < 200 MB.'),
    recBox);

  function renderTop(st) {
    const rec = st.recording;
    if (!top.contains(topCard)) top.replaceChildren(topCard);
    engineDl.replaceChildren(
      h('dt', {}, 'Lokasi engine'), h('dd', {}, st.engine_location === 'sbx' ? 'SBX · STB sebagai gateway' : 'STB'),
      h('dt', {}, 'Berjalan'), h('dd', {}, dur(st.up_s)),
      h('dt', {}, 'Setelan'), h('dd', {}, `versi ${st.settings_version ?? 'bawaan'} (halaman Pre & post-processing)`),
      h('dt', {}, 'Buzzer'), h('dd', { class: st.alarms ? '' : 'warn' }, st.alarms ? 'kontrol node aktif' : st.cloud_connected === false ? 'gateway cloud terputus' : 'uji kering'),
      h('dt', {}, 'Gateway'), h('dd', { class: st.relay.ok === false ? 'bad' : '' }, st.relay.ok === false ? `error: ${st.relay.error}` : 'tersambung'));
    recState.replaceChildren(rec.on
      ? h('p', {}, h('b', { class: 'warn' }, '● merekam '), `${rec.file} · ${fmt(rec.mb, 1)} MB · ${rec.lines} baris · sejak ${since(rec.started)} lalu`)
      : h('p', { class: 'dim' }, rec.stopped ? `Tidak merekam. Terakhir: ${rec.file || '–'} (${rec.stopped}).` : 'Tidak merekam.'));
    labelInput.hidden = startBtn.hidden = rec.on;
    stopBtn.hidden = !rec.on;
  }
  async function loadRecs() {
    let list = [];
    try { list = await api('/api/engine/recordings'); } catch (e) { recBox.replaceChildren(); return; }
    recBox.replaceChildren(table(['Rekaman', 'Ukuran', 'Waktu', ''], list.slice(0, 10).map((f) => h('tr', {}, td(f.name), td(`${fmt(f.mb, 1)} MB`), td(datetime(f.t)),
      td(can ? h('a', { href: `/api/engine/recordings/${encodeURIComponent(f.name)}`, download: f.name }, 'unduh') : ''))), { compact: true, empty: 'belum ada rekaman' }));
  }

  function labelCell(p, kind) {
    const [text, cls] = LABEL[p.labels[kind]] || ['–', 'dim'];
    const f = p.filter[kind] || {};
    const [stText, stCls] = STATE[f.state] || ['–', 'dim'];
    return h('td', {}, h('b', { class: cls }, text), p.item[kind] !== undefined ? h('small', { class: 'dim' }, ` conf ${p.item[kind]}`) : null,
      p.why[kind] ? h('div', { class: 'small dim' }, p.why[kind]) : null,
      h('div', { class: `small ${stCls}` }, `filter: ${stText}${f.y !== null && f.y !== undefined ? ` · y ${fmt(f.y, 2)}` : ''}${f.valid !== null && f.valid !== undefined ? ` · ${f.valid} dtk valid` : ''}`));
  }

  function camCard(c, now) {
    const [modeText, modeCls] = MODE[c.mode] || [c.mode, ''];
    const inc = c.incident;
    const a = inc ? h('div', { class: 'incident' },
      h('div', { class: 'row' }, h('b', { class: 'bad' }, '● INSIDEN'), h('span', {}, inc.id), h('span', { class: 'dim' }, `sejak ${since(inc.opened)} lalu`)),
      h('dl', { class: 'kv' },
        h('dt', {}, 'APD'), h('dd', {}, (inc.kinds || []).map((k) => KIND[k] || k).join(' + ') || '–'),
        h('dt', {}, 'Pelanggar'), h('dd', {}, `${inc.violators_now} sekarang · maks ${inc.max_violators}`),
        h('dt', {}, 'Buzzer'), h('dd', {}, `${inc.cycles} kali${inc.muted ? ' · DIBISUKAN' : ''}`),
        inc.monitoring_lost && [h('dt', {}, 'Kamera'), h('dd', { class: 'bad' }, 'monitoring hilang (kamera putus)')],
        inc.alarm_error && [h('dt', {}, 'Alarm'), h('dd', { class: 'bad' }, inc.alarm_error)],
        inc.restored_until && inc.restored_until > now && [h('dt', {}, 'Catatan'), h('dd', {}, 'dilanjutkan setelah engine restart')]))
      : h('p', { class: 'dim' }, c.hold_s > 0 ? `Tidak ada insiden · jeda ${fmt(c.hold_s, 0)} dtk sebelum insiden baru boleh dibuka` : 'Tidak ada insiden');
    const rows = c.people.map((p) => h('tr', {}, td(`#${p.id}`), td(fmt(p.conf, 2)), labelCell(p, 'helmet'), labelCell(p, 'vest'),
      td(p.sharp === null || p.sharp === undefined ? '–' : fmt(p.sharp, 0)), td(`${fmt(p.age_s, 1)} dtk`)));
    const ev = (c.events || []).slice(-8).reverse().map((e) => h('li', { class: ['incident_open', 'buzzer', 'alarm_error'].includes(e.kind) ? 'high' : e.kind === 'mode' && e.new !== 'normal' ? 'med' : '' },
      h('span', { class: 't' }, `${EVENT[e.kind] || e.kind}${e.kind === 'mode' ? `: ${(MODE[e.new] || [e.new])[0]}` : ''}${e.ppe ? ` (${KIND[e.ppe]}, #${e.track})` : ''}${e.cycle ? ` ke-${e.cycle}` : ''}${e.reason ? `: ${e.reason}` : ''}${e.why ? `: ${e.why}` : ''}`),
      h('small', {}, clock(e.t))));
    return h('section', { class: `card ${inc ? 'bad' : c.mode === 'stale' ? 'warn' : ''}` },
      h('h2', {}, c.cam, pill(modeText, modeCls), h('span', { class: 'right small dim' }, `${fmt(c.fps, 1)} fps · hasil ${c.last_age_s === null ? '–' : `${fmt(c.last_age_s, 1)} dtk lalu`} · model ${c.profile || '–'}`)),
      a,
      h('h3', {}, `Orang terlihat (${c.people.length})`),
      table(['Orang', 'Conf', 'Helm', 'Rompi', 'Tajam', 'Dilihat'], rows, { empty: 'tidak ada orang terdeteksi' }),
      h('p', { class: 'help' }, `Frame dinilai ${c.counts.results} · dilewati sbx ${c.counts.skips} · terlalu tua ${c.counts.old} · terlambat ${c.counts.late}${c.pending_exit ? ` · ${c.pending_exit} pelanggar baru keluar (insiden ditahan)` : ''}`),
      ev.length ? [h('h3', {}, 'Kejadian terakhir'), h('ul', { class: 'alerts' }, ev)] : null);
  }

  async function loadHist() {
    let list;
    try { list = await api('/api/engine/incidents?limit=50'); } catch (e) { hist.replaceChildren(h('h2', {}, 'Riwayat insiden'), h('p', { class: 'dim' }, e.message)); return; }
    hist.replaceChildren(h('h2', {}, 'Riwayat insiden'),
      table(['Insiden', 'Kamera', 'Mulai', 'Lama', 'APD', 'Pelanggar maks', 'Buzzer', 'Mute', 'Selesai karena'], list.map((i) => h('tr', {},
        td(i.id), td(i.cam), td(datetime(i.opened)), td(i.closed ? dur(i.closed - i.opened) : h('b', { class: 'bad' }, 'masih terbuka')),
        td((i.kinds || []).map((k) => KIND[k] || k).join(' + ')), td(i.max_violators), td(i.cycles), td(i.muted ? 'ya' : '–'), h('td', { class: 'wrap' }, i.reason || '–'))),
      { empty: 'belum ada insiden', compact: true }));
  }

  tick();
  loadRecs();
  loadHist();
  const t1 = setInterval(tick, 1000);
  const t2 = setInterval(loadHist, 5000);
  return () => { clearInterval(t1); clearInterval(t2); };
}
