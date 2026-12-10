// SGSM core: DOM helper, API, live stream (SSE), toasts, confirm dialog, formatting, SVG charts.
// Device data is untrusted: text always goes in with textContent.
export const S = { me: null, live: null, liveAt: 0, sse: null, subs: new Set(), page: null, holdUntil: 0 };
// Live views re-render every second; never while the pointer is pressed (a click would get lost).
document.addEventListener('pointerdown', () => { S.holdUntil = Date.now() + 2000; }, true);
document.addEventListener('pointerup', () => { S.holdUntil = Date.now() + 300; }, true);
export const held = () => Date.now() < S.holdUntil || document.getElementById('dialog')?.open;

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked') el.checked = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid === undefined || kid === null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const SVGNS = 'http://www.w3.org/2000/svg';
export function svg(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, v);
  for (const kid of kids.flat()) if (kid) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}

// ---------------------------------------------------------------- formatting
export const fmt = (v, d = 0, unit = '') => (v === null || v === undefined || Number.isNaN(v) ? '–' : `${Number(v).toFixed(d)}${unit}`);
export function dur(s) {
  if (s === null || s === undefined) return '–';
  s = Math.round(s);
  if (s < 60) return `${s} dtk`;
  if (s < 3600) return `${Math.floor(s / 60)} mnt`;
  if (s < 86400) return `${Math.floor(s / 3600)} j ${Math.floor((s % 3600) / 60)} m`;
  return `${Math.floor(s / 86400)} h ${Math.floor((s % 86400) / 3600)} j`;
}
export const since = (t) => (t ? dur(Date.now() / 1000 - t) : '–');
export const clock = (t) => new Date(t * 1000).toLocaleTimeString('id-ID', { hour12: false });
export const datetime = (t) => new Date(t * 1000).toLocaleString('id-ID', { hour12: false });
export const pill = (text, cls) => h('span', { class: `pill ${cls || ''}` }, text);
export const LEVEL_TEXT = { high: 'Tinggi', med: 'Sedang', low: 'Rendah' };
export function role(min) {
  const lv = { operator: 1, developer: 2, owner: 3 };
  return (lv[S.me?.role] || 0) >= lv[min];
}

// ---------------------------------------------------------------- API
export async function api(path, body) {
  const opt = { headers: {}, credentials: 'same-origin' };
  if (body !== undefined) {
    opt.method = 'POST';
    opt.body = JSON.stringify(body);
    opt.headers['Content-Type'] = 'application/json';
    if (S.me) opt.headers['X-CSRF'] = S.me.csrf;
  }
  const r = await fetch(path, opt);
  if (r.status === 401 && path !== '/api/login') {
    const had = !!S.me;
    S.me = null;
    if (had) window.dispatchEvent(new Event('sgsm-logout'));
    throw new Error('sesi habis, login lagi');
  }
  const text = await r.text();
  if (!r.ok) throw new Error(text || `HTTP ${r.status}`);
  return text ? JSON.parse(text) : {};
}

export function toast(text, kind) {
  const box = document.getElementById('toasts');
  const t = h('div', { class: `toast ${kind || ''}`, role: 'status' }, text);
  box.append(t);
  setTimeout(() => t.remove(), kind === 'bad' ? 8000 : 3500);
}

export async function act(label, fn) {
  try {
    const res = await fn();
    toast(`${label}: berhasil`, 'ok');
    return res ?? true;
  } catch (e) {
    toast(`${label}: ${e.message}`, 'bad');
    return null;
  }
}

// Confirm dialog (instead of the browser's confirm): title, text, button label, danger flag.
export function confirmBox({ title, text, ok = 'Lanjutkan', danger = false }) {
  return new Promise((resolve) => {
    const dlg = document.getElementById('dialog');
    const close = (v) => { dlg.close(); dlg.replaceChildren(); resolve(v); };
    dlg.replaceChildren(h('form', { method: 'dialog', class: 'dialog-body', onsubmit: (ev) => { ev.preventDefault(); close(true); } },
      h('h3', {}, title), h('p', {}, text),
      h('div', { class: 'row end' },
        h('button', { type: 'button', onclick: () => close(false) }, 'Batal'),
        h('button', { type: 'submit', class: danger ? 'danger solid' : 'primary', autofocus: true }, ok))));
    dlg.addEventListener('cancel', () => resolve(false), { once: true });
    dlg.showModal();
  });
}

// ---------------------------------------------------------------- live stream
export function startLive() {
  stopLive();
  const es = new EventSource('/api/stream');
  S.sse = es;
  es.onmessage = (ev) => {
    S.live = JSON.parse(ev.data);
    S.liveAt = Date.now();
    for (const fn of S.subs) { try { fn(S.live); } catch (e) { console.error(e); } }
  };
  es.onerror = () => { /* EventSource reconnects by itself; the header shows the age */ };
}
export function stopLive() { if (S.sse) S.sse.close(); S.sse = null; }
export function onLive(fn) { S.subs.add(fn); if (S.live) fn(S.live); return () => S.subs.delete(fn); }

// Client-side rolling history (1 s points) so charts move every second.
const RING = {};
export function ringPush(key, t, v) {
  if (v === null || v === undefined) return;
  const r = (RING[key] ||= []);
  if (r.length && r[r.length - 1][0] >= t) return;
  r.push([t, v]);
  while (r.length && r[0][0] < t - 900) r.shift();
}
export function ring(key) { return RING[key] || []; }
export async function preloadHistory(keys) {
  if (!keys.length) return;
  try {
    const d = await api(`/api/history?s=900&keys=${encodeURIComponent(keys.join(','))}`);
    for (const [k, pts] of Object.entries(d.series)) {
      const r = (RING[k] ||= []);
      const merged = new Map([...pts, ...r].map(([t, v]) => [t, v]));
      RING[k] = [...merged.entries()].sort((a, b) => a[0] - b[0]);
    }
  } catch (e) { /* charts fill from the stream */ }
}

// ---------------------------------------------------------------- charts
const COLORS = ['#58a6ff', '#3fb950', '#d29922', '#bc8cff', '#f778ba', '#56d4dd', '#ff7b72'];
// series: [{label, points: [[t, v]], unit}], opts: {height, seconds, min, max}
export function lineChart(series, opts = {}) {
  const W = 640, H = opts.height || 180, L = 44, R = 10, T = 10, B = 22;
  const now = opts.until || Date.now() / 1000;
  const t0 = now - (opts.seconds || 900);
  const all = series.flatMap((s) => s.points.filter((p) => p[0] >= t0).map((p) => p[1]));
  let lo = opts.min ?? Math.min(0, ...all), hi = opts.max ?? Math.max(1, ...all);
  if (hi === lo) hi = lo + 1;
  hi += (hi - lo) * 0.08;
  const x = (t) => L + ((t - t0) / (now - t0)) * (W - L - R);
  const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'chart', role: 'img', 'aria-label': opts.title || 'grafik' });
  for (let i = 0; i <= 4; i++) {
    const v = lo + ((hi - lo) * i) / 4;
    root.append(svg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'grid' }),
      svg('text', { x: L - 6, y: y(v) + 4, class: 'axis', 'text-anchor': 'end' }, fmtAxis(v)));
  }
  const span = now - t0;
  for (let i = 0; i <= 4; i++) {
    const t = t0 + (span * i) / 4;
    root.append(svg('text', { x: x(t), y: H - 6, class: 'axis', 'text-anchor': i === 0 ? 'start' : i === 4 ? 'end' : 'middle' },
      span > 86400 ? new Date(t * 1000).toLocaleDateString('id-ID', { day: '2-digit', month: '2-digit' })
        : new Date(t * 1000).toLocaleTimeString('id-ID', { hour: '2-digit', minute: '2-digit', hour12: false })));
  }
  series.forEach((s, i) => {
    const pts = s.points.filter((p) => p[0] >= t0);
    if (pts.length < 2) return;
    let d = '';
    let prev = null;
    for (const [t, v] of pts) {
      const gap = prev !== null && t - prev > (span > 900 ? 180 : 5);
      d += `${d && !gap ? 'L' : 'M'}${x(t).toFixed(1)},${y(v).toFixed(1)}`;
      prev = t;
    }
    root.append(svg('path', { d, class: 'series', stroke: s.color || COLORS[i % COLORS.length] }));
  });
  const legend = h('div', { class: 'legend' }, series.map((s, i) => {
    const last = s.points.length ? s.points[s.points.length - 1][1] : null;
    return h('span', {}, h('i', { class: 'swatch', 'data-c': i }), `${s.label} `, h('b', {}, fmt(last, s.decimals ?? 1, s.unit || '')));
  }));
  legend.querySelectorAll('.swatch').forEach((el) => { el.style.background = series[+el.dataset.c].color || COLORS[+el.dataset.c % COLORS.length]; });
  return h('figure', { class: 'chartbox' }, opts.title ? h('figcaption', {}, opts.title) : null, root, legend);
}
function fmtAxis(v) { return Math.abs(v) >= 1000 ? `${(v / 1000).toFixed(1)}k` : Math.abs(v) >= 10 ? v.toFixed(0) : v.toFixed(1); }

export function sparkline(points, opts = {}) {
  const W = 120, H = 28;
  const pts = points.slice(-120);
  const root = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'spark' });
  if (pts.length < 2) return root;
  const vs = pts.map((p) => p[1]);
  const lo = opts.min ?? Math.min(...vs), hi = Math.max(lo + 1e-9, opts.max ?? Math.max(...vs));
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0] || t0 + 1;
  const d = pts.map(([t, v], i) => `${i ? 'L' : 'M'}${(((t - t0) / (t1 - t0 || 1)) * W).toFixed(1)},${(H - 2 - ((v - lo) / (hi - lo)) * (H - 4)).toFixed(1)}`).join('');
  root.append(svg('path', { d, class: 'series' }));
  return root;
}

// Table inside a horizontal scroll box (wide tables never break the card).
export function table(headers, rows, opts = {}) {
  return h('div', { class: 'table-wrap' }, h('table', { class: opts.compact ? 'compact' : '' },
    h('thead', {}, h('tr', {}, headers.map((t) => h('th', {}, t)))),
    h('tbody', {}, rows.length ? rows : h('tr', {}, h('td', { colspan: headers.length, class: 'empty' }, opts.empty || 'tidak ada data')))));
}
export const td = (...kids) => h('td', {}, ...kids);
