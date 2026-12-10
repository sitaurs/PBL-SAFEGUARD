// Pre & post-processing: the settings of sgsm/pipeline.py one step at a time, in processing order.
// Left: the steps (camera -> image for the AI -> detection -> judging PPE -> time confirmation -> alarm).
// Right: only the selected step: a short explanation, the main settings, the rest folded under "Lanjutan".
// Changes collect in one list (bottom bar) until "Simpan"; the "Uji setelan" tool runs the decision
// engine's own filter (engine/temporal.py) on the values on screen, saved or not.
import { h, svg, api, act, fmt, role, confirmBox, table, td, datetime } from '../core.js';

const PART = { pre: 'Pre-processing', post: 'Post-processing', tool: 'Alat' };
const WHERE = { node: 'di node kamera', sbx: 'di sbx', 'sbx + STB': 'di sbx dan STB', STB: 'di STB' };
const TOOLS = [{ id: 'uji', part: 'tool', title: 'Uji setelan', where: 'simulasi' },
  { id: 'riwayat', part: 'tool', title: 'Riwayat perubahan', where: '' }];
const SCENARIO_TEXT = { lepas: 'Helm dilepas 30 detik', pakai: 'Helm selalu dipakai (3 menit)', singkat: 'Helm dilepas 3 detik' };
const ERR_LEVELS = [[5, 'Jarang (5 %)'], [10, 'Kadang (10 %)'], [20, 'Sering (20 %)']];

export function render(view, args = []) {
  const can = role('developer');
  let info = null;
  let fields = {};
  let scope = 'global';
  let edits = {}; // key -> new value in this scope; null = remove the value of this scope
  let current = args[0] || 'kamera';
  const openAdv = new Set();
  const sim = { kind: 'helmet', fps: 15, scenario: 'lepas', error_pct: 5, unknown_pct: 5, seed: 1 };
  let simTimer = null;
  let simSeq = 0;
  let live = () => {}; // redraws the parts of the open step that follow typed values

  const head = h('section', { class: 'card pp-head' });
  const nav = h('nav', { class: 'pp-nav', 'aria-label': 'Langkah pengolahan' });
  const body = h('section', { class: 'card pp-body' });
  const bar = h('div', { class: 'savebar' });
  bar.hidden = true;
  view.append(h('h1', {}, 'Pre & post-processing'),
    h('p', { class: 'subtitle' }, 'Urutan pengolahan dari foto kamera sampai keputusan alarm. Pilih langkah untuk melihat atau mengubah setelannya.'),
    head, h('div', { class: 'pp' }, nav, body), bar);

  // ---------------------------------------------------------------- values
  const steps = () => [...info.schema.steps, ...TOOLS];
  const stored = () => (scope === 'global' ? info.data.global : info.data.cameras[scope] || {});
  const base = (k) => (scope === 'global' ? fields[k].default : (info.data.global[k] ?? fields[k].default));
  const own = (k) => (k in edits ? edits[k] : (stored()[k] ?? null));
  const eff = (k) => own(k) ?? base(k);
  const cam = () => info.cameras.find((c) => c.id === scope);
  const stepFields = (s) => (s.sections || []).flatMap((x) => x.fields);

  function show(f, v) {
    if (v === null || v === undefined) return 'tidak diubah';
    if (f.type === 'bool') return v ? 'Ya' : 'Tidak';
    if (f.type === 'enum') return (f.options.find((o) => o[0] === String(v)) || [v, v])[1];
    if (f.pct) return `${Math.round(v * 100)} %`;
    return `${String(v).replace('.', ',')}${f.unit ? ` ${f.unit}` : ''}`;
  }

  function setEdit(k, v) {
    const before = stored()[k] ?? null;
    if (v === before || (v === null && before === null)) delete edits[k];
    else edits[k] = v;
    updateBar();
    renderNav();
    live();
    if (k.startsWith('temporal.') || k === 'det.ppe_conf') scheduleSim();
  }

  // ---------------------------------------------------------------- load
  async function load() {
    try { info = await api('/api/pipeline'); } catch (e) { body.replaceChildren(h('p', { class: 'error' }, e.message)); return; }
    fields = Object.fromEntries(info.schema.steps.flatMap(stepFields).map((f) => [f.key, f]));
    if (scope !== 'global' && !info.cameras.some((c) => c.id === scope)) scope = 'global';
    if (!steps().some((s) => s.id === current)) current = 'kamera';
    edits = {};
    renderHead();
    renderNav();
    renderStep();
    updateBar();
  }

  function renderHead() {
    const sel = h('select', { 'aria-label': 'Atur untuk', onchange: async (ev) => {
      const next = ev.target.value;
      if (Object.keys(edits).length && !(await confirmBox({ title: 'Buang perubahan yang belum disimpan?', ok: 'Buang',
        text: `${Object.keys(edits).length} perubahan untuk ${scope === 'global' ? 'semua kamera' : scope} akan hilang.` }))) { ev.target.value = scope; return; }
      scope = next;
      edits = {};
      renderHead(); renderNav(); renderStep(); updateBar();
    } }, h('option', { value: 'global', selected: scope === 'global' }, 'Semua kamera'),
    info.cameras.map((c) => h('option', { value: c.id, selected: scope === c.id },
      `${c.id}${c.sensor ? ` · ${c.sensor}` : ''}${c.online ? '' : ' · offline'}`)));
    const sync = info.sync || {};
    const ver = info.data.ver ? `versi ${info.data.ver}, ${datetime(info.data.updated)} oleh ${info.data.by || '–'}` : 'masih nilai bawaan';
    head.replaceChildren(h('div', { class: 'pp-scope' }, h('label', {}, 'Atur untuk', sel),
      h('p', { class: 'hint' }, scope === 'global' ? 'Berlaku untuk semua kamera, kecuali kamera yang punya nilai sendiri.'
        : `Hanya untuk ${scope}. Setelan yang kosong mengikuti "Semua kamera".`)),
    h('dl', { class: 'pp-status' },
      h('dt', {}, 'Setelan'), h('dd', {}, ver),
      h('dt', {}, 'sbx'), h('dd', { class: sync.ok === false ? 'warn' : '' }, info.link === 'aktif' ? (sync.msg || '–') : 'link dijeda, setelan dikirim saat link aktif'),
      h('dt', {}, 'Decision engine'), info.engine.running ? h('dd', {}, 'berjalan') : h('dd', { class: 'warn' }, 'tidak berjalan')));
  }

  function renderNav() {
    let part = null;
    const items = [];
    steps().forEach((s, i) => {
      if (s.part !== part) { part = s.part; items.push(h('div', { class: 'part' }, PART[part])); }
      const keys = stepFields(s).map((f) => f.key);
      const unsaved = keys.some((k) => k in edits);
      const ovr = scope === 'global' ? 0 : keys.filter((k) => own(k) !== null).length;
      items.push(h('a', { href: `#pemrosesan/${s.id}`, class: s.id === current ? 'on' : '', onclick: (ev) => { ev.preventDefault(); go(s.id); } },
        h('span', { class: 'n' }, s.part === 'tool' ? (s.id === 'uji' ? '▷' : '↺') : String(i + 1)),
        h('span', { class: 't' }, s.title, s.where ? h('small', {}, WHERE[s.where] || s.where) : null),
        unsaved ? h('i', { class: 'dot', title: 'ada perubahan belum disimpan' }) : ovr ? h('span', { class: 'cnt', title: `${ovr} setelan khusus ${scope}` }, ovr) : null));
    });
    nav.replaceChildren(...items);
    const on = nav.querySelector('a.on');
    if (on && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = on.offsetLeft - (nav.clientWidth - on.clientWidth) / 2;
  }

  function go(id) {
    current = id;
    history.replaceState(null, '', `#pemrosesan/${id}`);
    renderNav();
    renderStep();
    if (window.innerWidth < 900) body.scrollIntoView({ block: 'start' });
  }

  // ---------------------------------------------------------------- one setting
  function control(f, opts = {}) {
    const disabled = !can || (scope !== 'global' && f.scope === 'global');
    const value = scope === 'global' ? eff(f.key) : own(f.key);
    const inh = base(f.key);
    const id = `pp-${f.key.replace(/\./g, '-')}`;
    if (f.type === 'enum' || f.type === 'bool') {
      const opt = f.type === 'bool' ? [['true', 'Ya'], ['false', 'Tidak']] : f.options;
      const blank = scope !== 'global' ? `Ikut semua kamera (${show(f, inh)})` : f.default === null ? 'Tidak diubah' : null;
      return h('select', { id, disabled, onchange: (ev) => {
        const v = ev.target.value;
        setEdit(f.key, v === '' ? null : f.type === 'bool' ? v === 'true' : v);
        renderStep();
      } }, blank && h('option', { value: '', selected: value === null }, blank),
      opt.map(([v, t]) => h('option', { value: v, selected: value !== null && String(value) === v }, t)));
    }
    const mul = f.pct ? 100 : 1;
    const range = scope !== 'global' && f.sensor_range && cam()?.sensor && f.sensor_range[cam().sensor];
    const lo = range ? range[0] : f.min;
    const hi = range ? range[1] : f.max;
    return h('input', { id, type: 'number', inputmode: 'decimal', disabled, class: opts.compact ? 'compact' : '',
      min: lo === null ? undefined : lo * mul, max: hi === null ? undefined : hi * mul, step: f.step ? +(f.step * mul).toFixed(4) : 'any',
      value: value === null ? '' : +(value * mul).toFixed(4),
      placeholder: scope !== 'global' ? show(f, inh) : value === null ? 'tidak diubah' : '',
      oninput: (ev) => {
        const raw = ev.target.value;
        if (raw === '') { setEdit(f.key, null); return; }
        const n = parseFloat(raw);
        setEdit(f.key, Number.isNaN(n) ? NaN : f.type === 'int' ? Math.round(n) : +(n / mul).toFixed(4));
      } });
  }

  function resetLinks(f, compact = false) {
    if (!can || (scope !== 'global' && f.scope === 'global')) return null;
    const text = scope !== 'global' && own(f.key) !== null ? 'ikut semua kamera'
      : scope === 'global' && f.default !== null && eff(f.key) !== f.default ? `kembalikan ke ${show(f, f.default)}` : null;
    if (!text) return null;
    return h('button', { type: 'button', class: compact ? 'link icon-reset' : 'link', title: text, 'aria-label': text,
      onclick: () => { setEdit(f.key, null); renderStep(); } }, compact ? '↺' : text);
  }

  function row(f) {
    const more = f.more ? h('p', { class: 'more', hidden: true }, f.more) : null;
    const sensorNote = f.sensor_range && scope !== 'global' && cam()?.sensor && f.sensor_range[cam().sensor]
      ? h('p', { class: 'hint' }, `${cam().sensor}: ${f.sensor_range[cam().sensor].join(' sampai ')}`) : null;
    return h('div', { class: `frow${f.key in edits ? ' edited' : ''}${scope !== 'global' && own(f.key) !== null ? ' ovr' : ''}` },
      h('div', { class: 'fl' },
        h('label', { for: `pp-${f.key.replace(/\./g, '-')}` }, f.label,
          scope !== 'global' && own(f.key) !== null ? h('span', { class: 'tag' }, `khusus ${scope}`) : null),
        f.hint || f.more ? h('p', { class: 'hint' }, f.hint || '', more && h('button', { type: 'button', class: 'link', onclick: (ev) => {
          more.hidden = !more.hidden; ev.target.textContent = more.hidden ? ' Selengkapnya' : ' Tutup';
        } }, ' Selengkapnya')) : null,
        more, sensorNote),
      h('div', { class: 'fc' }, control(f), f.pct ? h('span', { class: 'unit' }, '%') : f.unit ? h('span', { class: 'unit' }, f.unit) : null,
        scope !== 'global' && f.scope === 'global' ? h('span', { class: 'hint' }, 'hanya bisa diatur untuk semua kamera') : resetLinks(f)));
  }

  // ---------------------------------------------------------------- the open step
  function renderStep() {
    live = () => {};
    const s = steps().find((x) => x.id === current);
    const n = info.schema.steps.indexOf(s);
    const crumb = s.part === 'tool' ? 'Alat' : `Langkah ${n + 1} dari ${info.schema.steps.length} · ${PART[s.part]} · ${WHERE[s.where] || s.where}`;
    const content = s.id === 'uji' ? toolSim() : s.id === 'riwayat' ? toolHistory() : stepContent(s);
    const all = steps();
    const i = all.indexOf(s);
    body.replaceChildren(h('div', {}, h('p', { class: 'crumb' }, crumb), h('h2', {}, s.title), s.lead ? h('p', { class: 'lead' }, s.lead) : null,
      content,
      h('div', { class: 'pp-foot' },
        i > 0 ? h('button', { onclick: () => go(all[i - 1].id) }, `‹ ${all[i - 1].title}`) : h('span'),
        i < all.length - 1 ? h('button', { onclick: () => go(all[i + 1].id) }, `${all[i + 1].title} ›`) : h('span'))));
    live();
  }

  function stepContent(s) {
    const out = [];
    if (s.id === 'kamera') out.push(cameraList());
    if (s.id === 'gambar') out.push(imageChain(s));
    if (s.figure === 'regions') out.push(regionFigure());
    if (s.special === 'temporal') out.push(temporalMain(s));
    const adv = [];
    for (const sec of s.sections) {
      if (sec.table) continue;
      const main = sec.fields.filter((f) => f.level === 'main');
      const rest = sec.fields.filter((f) => f.level !== 'main');
      if (main.length) out.push(section(sec, main));
      if (rest.length) adv.push(section(sec, rest, true));
    }
    if (s.special === 'temporal') {
      const sec = s.sections.find((x) => x.table);
      adv.unshift(h('div', { class: 'pp-sec' }, h('h3', {}, 'Detail jendela'), tTable(sec, 'adv')));
    }
    if (adv.length) {
      const d = h('details', { class: 'adv', open: openAdv.has(s.id), ontoggle: (ev) => (ev.target.open ? openAdv.add(s.id) : openAdv.delete(s.id)) },
        h('summary', {}, `Pengaturan lanjutan`), ...adv);
      out.push(d);
    }
    if (s.terms) out.push(h('details', { class: 'terms' }, h('summary', {}, 'Istilah untuk laporan'), h('p', {}, s.terms)));
    return out;
  }

  function section(sec, list, inAdv = false) {
    const applies = info.schema.applies[sec.applies];
    const notes = [sec.note, sec.sensor ? sensorText() : null].filter(Boolean);
    return h('div', { class: 'pp-sec' }, h('h3', {}, sec.title),
      !inAdv && sec.applies === 'fw21' ? h('p', { class: 'note warn' }, `${applies}.`) : null,
      !inAdv && notes.length ? h('p', { class: 'note' }, notes.join(' ')) : null,
      list.map(row));
  }

  function sensorText() {
    if (scope !== 'global') return cam()?.sensor ? `${scope} memakai ${cam().sensor}.` : `Sensor ${scope} belum diketahui.`;
    const seen = info.cameras.filter((c) => c.sensor).map((c) => `${c.id}: ${c.sensor}`);
    const hot = info.cameras.some((c) => c.sensor === 'OV5640') ? ' OV5640 lebih panas dari OV2640, perhatikan ventilasi kotak node.' : '';
    return (seen.length ? `Terdeteksi: ${seen.join(', ')}.` : '') + hot;
  }

  const fw21 = (fw) => { const [a, b] = String(fw || '').split('.').map(Number); return a > 2 || (a === 2 && b >= 1); };
  const BAND = { 50: 'anti-kedip 50 Hz', 60: 'anti-kedip 60 Hz', auto: 'anti-kedip otomatis', off: 'anti-kedip mati' };

  function sensorUsed(c) {
    if (!c.fw) return '–';
    if (!fw21(c.fw)) return 'belum (perlu firmware 2.1)';
    const a = c.applied;
    if (!a || a.banding === undefined) return a?.note || 'menunggu laporan node';
    const gain = a.gainceiling || (a.gainceiling_raw !== undefined ? `${String(Math.round(a.gainceiling_raw / 1.6) / 10).replace('.', ',')}x` : '–');
    const parts = [BAND[a.banding] || `anti-kedip ${a.banding}`, `kecerahan ${a.ae_level}`, `gain maks ${gain}`,
      `warna ${(fields['sensor.wb_mode'].options.find((o) => o[0] === a.wb_mode) || [0, a.wb_mode])[1]}`];
    if (a.aec2) parts.push('mode redup');
    if (!a.lenc) parts.push('koreksi pinggir mati');
    return h('span', {}, parts.join(' · '), a.note ? h('div', { class: 'hint warn' }, a.note) : null,
      c.sensor_pending ? h('div', { class: 'hint' }, 'setelan baru sedang dikirim') : null);
  }

  function cameraList() {
    const rows = info.cameras.map((c) => h('tr', {}, td(c.id), td(c.sensor || 'belum diketahui'), td(c.fw || '–'),
      td(c.reported ? `${c.reported.framesize || '–'} · kualitas ${fmt(c.reported.quality)} · ${c.reported.mode === 'manual' ? `tetap ${fmt(c.reported.fps, 1)} fps` : `otomatis maks. ${fmt(c.reported.fps, 1)} fps`}` : (c.online ? 'menunggu data sbx' : 'offline')),
      h('td', { class: 'wrap' }, sensorUsed(c))));
    const ns = info.nodes_sync || {};
    return h('div', { class: 'pp-sec first' }, h('h3', {}, 'Kamera yang terdeteksi'),
      table(['Kamera', 'Sensor', 'Firmware', 'Gambar (dari sbx)', 'Setelan sensor yang dipakai'], rows, { compact: true, empty: 'belum ada kamera' }),
      ns.msg ? h('p', { class: 'hint' }, `Kirim setelan sensor ke node: ${ns.msg}`) : null);
  }

  function imageChain(s) {
    const sq = svg('svg', { viewBox: '0 0 180 200', class: 'pp-fig', role: 'img', 'aria-label': 'letterbox 640 kali 640' },
      svg('rect', { x: 10, y: 10, width: 160, height: 160, class: 'pad' }),
      svg('rect', { x: 10, y: 30, width: 160, height: 120, class: 'img' }),
      svg('text', { x: 90, y: 94, class: 'lbl', 'text-anchor': 'middle' }, 'foto 640×480'),
      svg('text', { x: 90, y: 24, class: 'lbl dark', 'text-anchor': 'middle' }, 'abu-abu 80 px'),
      svg('text', { x: 90, y: 164, class: 'lbl dark', 'text-anchor': 'middle' }, 'abu-abu 80 px'),
      svg('text', { x: 90, y: 190, class: 'lbl', 'text-anchor': 'middle' }, 'masuk YOLO: 640×640'));
    return [h('div', { class: 'pp-sec first figure-row' }, sq,
      h('ol', { class: 'chain' }, s.chain.map(([t, d]) => h('li', {}, h('b', {}, t), h('span', {}, d))))),
    h('div', { class: 'pp-sec' }, h('h3', {}, 'Sengaja tidak dipakai'),
      h('ul', { class: 'plain' }, s.not_used.map(([t, d]) => h('li', {}, h('b', {}, t), h('span', {}, d)))))];
  }

  function regionFigure() {
    const box = h('div', { class: 'figure-row pp-sec first' });
    const fig = h('div');
    box.append(fig, h('p', { class: 'hint' }, 'Kotak putus-putus = kotak orang dari YOLO. Helm hanya dihitung di area biru, rompi di area hijau. Gambar ikut berubah saat angka di "Letak helm dan rompi" (lanjutan) diubah.'));
    const draw = () => {
      const H = 240, X = 50, Y = 40, W = 100;
      const hf = eff('det.head_frac'), bf = eff('det.body_from'), bt = eff('det.body_to');
      fig.replaceChildren(svg('svg', { viewBox: '0 0 200 300', class: 'pp-fig regions', role: 'img', 'aria-label': 'area helm dan rompi' },
        svg('rect', { x: X - 10, y: Y - 24, width: W + 20, height: 24 + hf * H, class: 'rh' }),
        svg('rect', { x: X, y: Y + bf * H, width: W, height: Math.max(0, (bt - bf) * H), class: 'rb' }),
        svg('circle', { cx: X + W / 2, cy: Y + 22, r: 16, class: 'body' }),
        svg('path', { d: `M${X + 18},${Y + 48} h${W - 36} l14,${H * 0.45} h-${W - 8} z`, class: 'body' }),
        svg('rect', { x: X + 24, y: Y + H * 0.55, width: 18, height: H * 0.45 - 2, class: 'body' }),
        svg('rect', { x: X + W - 42, y: Y + H * 0.55, width: 18, height: H * 0.45 - 2, class: 'body' }),
        svg('rect', { x: X, y: Y, width: W, height: H, class: 'pbox' }),
        svg('text', { x: X + W + 14, y: Y + 6, class: 'lbl' }, 'helm'),
        svg('text', { x: X + W + 6, y: Y + ((bf + bt) / 2) * H + 4, class: 'lbl' }, 'rompi')));
    };
    const prev = live;
    live = () => { prev(); draw(); };
    return box;
  }

  // ---------------------------------------------------------------- step 5: time confirmation
  function presetActive() {
    for (const [name, p] of Object.entries(info.schema.presets)) {
      if (Object.entries(p.values).every(([k, v]) => Math.abs(eff(k) - v) < 1e-6)) return name;
    }
    return null;
  }

  function applyPreset(name) {
    const p = info.schema.presets[name];
    for (const [k, v] of Object.entries(p.values)) setEdit(k, Math.abs(v - base(k)) < 1e-6 ? null : v);
    renderStep();
  }

  function temporalMain(s) {
    const sec = s.sections.find((x) => x.table);
    const seg = h('div', { class: 'seg big' });
    const summary = h('div', { class: 'summary' });
    const draw = () => {
      const on = presetActive();
      seg.replaceChildren(...Object.entries(info.schema.presets).map(([name, p]) => h('button', { type: 'button', class: on === name ? 'on' : '', disabled: !can,
        title: p.help, onclick: () => applyPreset(name) }, p.label)), h('button', { type: 'button', class: on ? '' : 'on', disabled: true }, 'Manual'));
      const line = (kind, name) => `${name}: alarm ±${eff(`temporal.${kind}.window_n`)} dtk setelah dilepas (kamera lambat ±${eff(`temporal.${kind}.window_d`)} dtk), aman lagi ±${eff(`temporal.${kind}.recover_n`)} dtk setelah dipakai.`;
      summary.replaceChildren(h('p', {}, line('helmet', 'Helm')), h('p', {}, line('vest', 'Rompi')),
        h('p', { class: 'hint' }, `Kamera dianggap lambat di bawah ${fmt(eff('temporal.fps_normal'), 0)} fps. Di bawah ${fmt(eff('temporal.fps_critical'), 0)} fps tidak ada pelanggaran baru.`));
    };
    const prev = live;
    live = () => { prev(); draw(); };
    return [h('div', { class: 'pp-sec first' }, h('h3', {}, 'Kepekaan'),
      h('p', { class: 'note' }, 'Pilihan ini juga mengubah batas PAKAI di langkah 4.'), seg, summary,
      h('p', { class: 'hint' }, 'Lihat akibatnya di ', h('a', { href: '#pemrosesan/uji', onclick: (ev) => { ev.preventDefault(); go('uji'); } }, 'Uji setelan'), '.')),
    h('div', { class: 'pp-sec' }, h('h3', {}, 'Atur manual'), tTable(sec, 'main'))];
  }

  function tTable(sec, level) {
    const cols = sec.table.cols.filter((c) => fields[`temporal.helmet.${c}`].level === level);
    return h('div', { class: 'table-wrap' }, h('table', { class: 'ptable' },
      h('thead', {}, h('tr', {}, h('th', {}, ''), sec.table.rows.map(([, name]) => h('th', {}, name)))),
      h('tbody', {}, cols.map((c) => {
        const f0 = fields[`temporal.helmet.${c}`];
        return h('tr', {}, h('td', { class: 'wrap' }, f0.short, f0.hint ? h('div', { class: 'hint' }, f0.hint) : null),
          sec.table.rows.map(([kind]) => {
            const f = fields[`temporal.${kind}.${c}`];
            return h('td', { class: `${f.key in edits ? 'edited' : ''}${scope !== 'global' && own(f.key) !== null ? ' ovr' : ''}` },
              h('div', { class: 'fc' }, control(f, { compact: true }), h('span', { class: 'unit' }, f.pct ? '%' : f.unit), resetLinks(f, true)));
          }));
      }))));
  }

  // ---------------------------------------------------------------- tools
  function toolSim() {
    const out = h('div');
    const ctl = h('div', { class: 'form-grid pp-sec first' },
      h('label', {}, 'Situasi', h('select', { onchange: (ev) => { sim.scenario = ev.target.value; runSim(); } },
        Object.keys(info.scenarios).map((k) => h('option', { value: k, selected: sim.scenario === k }, SCENARIO_TEXT[k] || info.scenarios[k])))),
      h('label', {}, 'APD', h('select', { onchange: (ev) => { sim.kind = ev.target.value; runSim(); } },
        [['helmet', 'Helm'], ['vest', 'Rompi']].map(([v, t]) => h('option', { value: v, selected: sim.kind === v }, t)))),
      h('label', {}, 'Kecepatan kamera', h('select', { onchange: (ev) => { sim.fps = +ev.target.value; runSim(); } },
        [15, 10, 5, 2, 1, 0.5].map((v) => h('option', { value: v, selected: sim.fps === v }, `${String(v).replace('.', ',')} fps`)))),
      h('label', {}, 'AI salah membaca', h('select', { onchange: (ev) => { sim.error_pct = +ev.target.value; runSim(); } },
        ERR_LEVELS.map(([v, t]) => h('option', { value: v, selected: sim.error_pct === v }, t)))),
      h('div', { class: 'acak' }, h('button', { type: 'button', onclick: () => { sim.seed = (sim.seed % 9999) + 1; runSim(); } }, 'Ulangi dengan acakan lain')));
    out.append(h('p', { class: 'note' }, 'Foto buatan dengan kesalahan AI yang disengaja, lewat filter yang sama dengan decision engine. Memakai angka di layar, termasuk yang belum disimpan.'),
      ctl, h('div', { id: 'pp-sim' }, h('p', { class: 'dim' }, 'menghitung…')));
    setTimeout(runSim, 0);
    return out;
  }

  function scheduleSim() { if (current === 'uji') { clearTimeout(simTimer); simTimer = setTimeout(runSim, 350); } }

  async function runSim() {
    const box = document.getElementById('pp-sim');
    if (!box) return;
    if (!info.simulation) { box.replaceChildren(h('p', { class: 'dim' }, 'Modul engine/temporal.py tidak terpasang di STB.')); return; }
    const values = Object.fromEntries(Object.entries(edits).filter(([k, v]) => k.startsWith('temporal.') && !Number.isNaN(v)));
    const seq = ++simSeq;
    let r;
    try { r = await api('/api/pipeline/simulate', { scope, values, ...sim }); } catch (e) { box.replaceChildren(h('p', { class: 'error' }, e.message)); return; }
    if (seq !== simSeq || !document.getElementById('pp-sim')) return;
    box.replaceChildren(h('div', {}, simResult(r)));
  }

  function simResult(r) {
    const c = r.methods.C;
    const off = r.truth.length > 0;
    const sec = (v) => (v === null || v === undefined ? '–' : `${fmt(v, 1).replace('.', ',')} dtk`);
    const tiles = h('div', { class: 'kpis' },
      h('div', { class: 'kpi' }, h('span', {}, 'Alarm bunyi setelah dilepas'), h('b', {}, off ? (c.missed ? 'tidak bunyi' : sec(c.delay_s)) : '–'),
        h('small', {}, off ? (c.missed ? 'pelanggaran lebih singkat dari jendela' : 'termasuk ±0,4 dtk kirim hasil') : 'tidak ada pelanggaran di situasi ini')),
      h('div', { class: 'kpi' }, h('span', {}, 'Berhenti setelah dipakai lagi'), h('b', {}, off && !c.missed ? sec(c.clear_s) : '–')),
      h('div', { class: `kpi ${c.false ? 'bad' : ''}` }, h('span', {}, 'Alarm palsu'), h('b', {}, String(c.false)), h('small', {}, `dalam ${r.duration} dtk`)));
    const row = (m, name) => {
      const x = r.methods[m];
      return h('tr', {}, td(name), td(x.alarms), td(h('b', { class: x.false ? 'bad' : '' }, x.false)), td(off ? (x.missed ? 'terlewat' : sec(x.delay_s)) : '–'));
    };
    return [r.problems.length ? h('ul', { class: 'alerts' }, r.problems.map((p) => h('li', { class: 'med' }, h('span', { class: 't' }, p)))) : null,
      h('p', { class: 'dim' }, `${SCENARIO_TEXT[r.scenario] || r.label} · ${String(r.fps).replace('.', ',')} fps (kamera ${{ normal: 'normal', degraded: 'lambat', critical: 'terlalu lambat' }[r.mode] || r.mode}) · jendela ${r.window_s} dtk`),
      tiles,
      h('h3', {}, 'Dibandingkan cara lain'),
      table(['Cara', 'Berapa kali alarm', 'Alarm palsu', 'Alarm setelah'], [row('C', 'Setelan ini'), row('A', 'Tanpa konfirmasi (setiap foto)'), row('B', 'Timer biasa')], { compact: true }),
      h('details', { class: 'terms' }, h('summary', {}, 'Grafik untuk laporan PSD'), simChart(r))];
  }

  function simChart(r) {
    const W = 640, H = 170, L = 34, R = 8, T = 8, B = 20, ROW = 13;
    const x = (t) => L + (t / r.duration) * (W - L - R);
    const y = (v) => T + (1 - v) * (H - T - B);
    const root = svg('svg', { viewBox: `0 0 ${W} ${H + 18 + ROW * 3 + 10}`, class: 'chart sim', role: 'img', 'aria-label': 'grafik filter' });
    for (const [lo, hi] of r.truth) root.append(svg('rect', { x: x(lo), y: T, width: x(hi) - x(lo), height: H - T - B, class: 'truth' }));
    for (const v of [0, 0.5, 1]) root.append(svg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'grid' }), svg('text', { x: L - 5, y: y(v) + 4, class: 'axis', 'text-anchor': 'end' }, v));
    for (let t = 0; t <= r.duration; t += r.duration > 90 ? 30 : 10) root.append(svg('text', { x: x(t), y: H - 6, class: 'axis', 'text-anchor': 'middle' }, `${t}s`));
    root.append(svg('line', { x1: L, x2: W - R, y1: y(r.ratio), y2: y(r.ratio), class: 'thr' }),
      svg('line', { x1: L, x2: W - R, y1: y(r.recover_line), y2: y(r.recover_line), class: 'thr' }));
    for (const p of r.series) if (p.r !== null) root.append(svg('circle', { cx: x(p.t - 0.5), cy: y(p.r), r: 2.2, class: 'dotr' }));
    let d = '';
    for (const p of r.series) if (p.y !== null) d += `${d ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.y).toFixed(1)}`;
    root.append(svg('path', { d, class: 'series ysim' }));
    const band = H + 4;
    for (const p of r.series) root.append(svg('rect', { x: x(p.t - 1), y: band, width: Math.max(1, x(1) - x(0)), height: 8, class: `st-${p.state}` }));
    ['C', 'A', 'B'].forEach((m, i) => {
      const yy = band + 14 + i * ROW;
      root.append(svg('text', { x: L - 5, y: yy + 8, class: 'axis', 'text-anchor': 'end' }, m === 'C' ? 'ini' : m === 'A' ? 'tanpa' : 'timer'));
      for (const [lo, hi] of r.methods[m].intervals) root.append(svg('rect', { x: x(lo), y: yy, width: Math.max(2, x(hi ?? r.duration) - x(lo)), height: 9, class: 'alarm' }));
    });
    return h('figure', { class: 'chartbox' }, root, h('div', { class: 'legend' },
      h('span', {}, h('i', { class: 'swatch sw-r' }), 'r[k]: bagian TIDAK PAKAI tiap detik'),
      h('span', {}, h('i', { class: 'swatch sw-y' }), 'y[k]: rata-rata bergerak'),
      h('span', {}, h('i', { class: 'swatch truthsw' }), 'saat helm benar-benar dilepas'),
      h('span', {}, `garis putus-putus: batas melanggar ${Math.round(r.ratio * 100)} % dan batas aman ${Math.round(r.recover_line * 100)} %`),
      h('span', {}, 'pita: status (merah melanggar, kuning dicurigai/mulai pulih); baris bawah: kapan alarm bunyi')));
  }

  function toolHistory() {
    return h('div', { class: 'pp-sec first' }, table(['Waktu', 'Oleh', 'Untuk', 'Yang diubah', ''], info.history.map((r, i) => h('tr', {},
      td(datetime(r.t)), td(r.user || '–'), td(r.scope === 'global' ? 'semua kamera' : r.scope),
      h('td', { class: 'wrap' }, r.keys[0] === '*' ? 'semua (dikembalikan)' : r.keys.length > 4 ? `${r.keys.length} setelan` : r.keys.map((k) => fields[k]?.label || k).join(', ')),
      td(can ? h('button', { class: 'small', onclick: async () => {
        if (!(await confirmBox({ title: 'Kembalikan setelan?', ok: 'Kembalikan', text: `Semua setelan kembali seperti sebelum perubahan ${datetime(r.t)}. Keadaan sekarang tetap masuk riwayat.` }))) return;
        if (await act('Kembalikan', () => api('/api/pipeline/restore', { index: i }))) load();
      } }, 'Kembalikan ke sebelum ini') : ''))), { empty: 'belum ada perubahan', compact: true }));
  }

  // ---------------------------------------------------------------- save bar
  function updateBar() {
    const keys = Object.keys(edits);
    bar.hidden = !keys.length;
    if (!keys.length) return;
    const bad = keys.filter((k) => Number.isNaN(edits[k]));
    bar.replaceChildren(...[h('span', {}, h('b', {}, `${keys.length} perubahan belum disimpan`), ` · ${scope === 'global' ? 'semua kamera' : scope}`),
      bad.length ? h('span', { class: 'bad small' }, `angka tidak valid: ${bad.map((k) => fields[k].label).join(', ')}`) : null,
      h('span', { class: 'spacer' }),
      h('button', { onclick: () => { edits = {}; updateBar(); renderNav(); renderStep(); } }, 'Batal'),
      h('button', { class: 'primary', disabled: !can || bad.length > 0, onclick: save }, 'Simpan')].filter(Boolean));
  }

  async function save() {
    const keys = Object.keys(edits);
    const now = keys.filter((k) => fields[k].applies === 'now-sbx');
    if (now.length && !(await confirmBox({ title: 'Simpan dan kirim ke kamera?', ok: 'Simpan',
      text: `${now.map((k) => fields[k].label).join(', ')} langsung dipakai kamera yang sedang jalan${info.link === 'aktif' ? '' : ' (dikirim saat link sbx aktif)'}.` }))) return;
    const set = {}, unset = [];
    for (const k of keys) { if (edits[k] === null) unset.push(k); else set[k] = edits[k]; }
    if (await act('Simpan', () => api('/api/pipeline', { scope, set, unset }))) load();
  }

  load();
  return () => clearTimeout(simTimer);
}
