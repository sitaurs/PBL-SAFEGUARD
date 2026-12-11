'use strict';
// Live viewer: frames arrive as [u32 JSON length][JSON meta][JPEG]; status as JSON text.

const LABEL = { ok: 'APD lengkap', no_helmet: 'Tanpa helm', no_vest: 'Tanpa rompi', no_apd: 'Tanpa helm & rompi' };
const style = getComputedStyle(document.documentElement);
const COLOR = Object.fromEntries(['ok', 'no_helmet', 'no_vest', 'no_apd', 'helmet', 'vest']
  .map((name) => [name, style.getPropertyValue('--' + name).trim()]));
const decoder = new TextDecoder();
const cards = new Map();
const linkEl = document.getElementById('link');
const serverEl = document.getElementById('server');
let socket = null;
let retryMs = 1000;
let reconnectTimer = null;
let connecting = false;
let clockOffset = 0;
let clockUncertainty = 0;

const fmt = (value, digits = 0) => (value == null ? '–' : Number(value).toFixed(digits));

function card(id) {
  let c = cards.get(id);
  if (c) return c;
  const node = document.getElementById('cam-template').content.firstElementChild.cloneNode(true);
  node.querySelector('h2').textContent = id;
  document.getElementById('cams').append(node);
  document.getElementById('empty').hidden = true;
  c = {
    id, node, canvas: node.querySelector('canvas'), stats: node.querySelector('.stats'),
    summary: node.querySelector('.summary'), form: node.querySelector('form'),
    fpsLabel: node.querySelector('.fps-label'), frames: [], frameAt: 0, next: null, busy: false,
    dirty: false, cam: null, ageMs: null,
  };
  c.ctx = c.canvas.getContext('2d');
  c.form.addEventListener('input', () => { c.dirty = true; });
  c.form.mode.addEventListener('change', () => {
    const manual = c.form.mode.value === 'manual';
    c.fpsLabel.textContent = manual ? 'FPS' : 'FPS maks.';
    if (c.cam) c.form.fps.value = manual ? c.cam.manual_fps : c.cam.auto_max;
  });
  c.form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    const f = c.form;
    socket.send(JSON.stringify({
      type: 'config', camera: id, mode: f.mode.value, fps: Number(f.fps.value),
      framesize: f.framesize.value, quality: Number(f.quality.value),
    }));
    c.dirty = false;
  });
  cards.set(id, c);
  return c;
}

function frameAge(meta) {
  return Date.now() + clockOffset - meta.received_at_ms;
}

function onFrame(buffer, ws) {
  const length = new DataView(buffer).getUint32(0, true);
  const meta = JSON.parse(decoder.decode(new Uint8Array(buffer, 4, length)));
  const c = card(meta.camera);
  c.next = { meta, jpeg: new Uint8Array(buffer, 4 + length), ws };
  if (!c.busy) {
    c.busy = true;
    drawLoop(c);
  }
}

async function drawLoop(c) {
  while (c.next) {  // newest frame wins while a decode is in progress
    const { meta, jpeg, ws } = c.next;
    c.next = null;
    try {
      if (ws !== socket || document.hidden || frameAge(meta) > 5000 + clockUncertainty) continue;
      const bitmap = await createImageBitmap(new Blob([jpeg], { type: 'image/jpeg' }));
      if (ws === socket && !document.hidden && frameAge(meta) <= 5000 + clockUncertainty) {
        paint(c, meta, bitmap);
        c.frameAt = performance.now();
        c.frames.push(c.frameAt);
        c.ageMs = Math.max(0, frameAge(meta));
      }
      bitmap.close();
    } catch (error) {
      console.warn('frame decode failed', error);
    } finally {
      // ACK after decode/paint (or intentional stale-frame discard), not arrival.
      if (ws === socket && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'frame_ack', camera: meta.camera, seq: meta.seq }));
      }
    }
  }
  c.busy = false;
}

function paint(c, meta, bitmap) {
  const { canvas, ctx } = c;
  if (canvas.width !== bitmap.width || canvas.height !== bitmap.height) {
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
  }
  ctx.drawImage(bitmap, 0, 0);
  const sx = canvas.width / meta.w;
  const sy = canvas.height / meta.h;
  const font = Math.max(11, Math.round(canvas.width / 45));
  ctx.lineWidth = Math.max(2, Math.round(canvas.width / 320));
  ctx.font = `600 ${font}px system-ui, sans-serif`;
  ctx.textBaseline = 'top';
  ctx.setLineDash([6, 4]);
  for (const [name, x1, y1, x2, y2] of meta.ppe) {
    ctx.strokeStyle = name.startsWith('no_') ? COLOR.no_helmet : name.includes('helmet') ? COLOR.helmet : COLOR.vest;
    ctx.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy);
  }
  ctx.setLineDash([]);
  for (const person of meta.people) {
    const [x1, y1, x2, y2] = person.box;
    const color = COLOR[person.status];
    ctx.strokeStyle = color;
    ctx.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy);
    const text = `${LABEL[person.status]} | orang ${Math.round(person.conf * 100)}%`;
    const top = Math.max(0, y1 * sy - font - 6);
    ctx.fillStyle = color;
    ctx.fillRect(x1 * sx, top, ctx.measureText(text).width + 8, font + 6);
    ctx.fillStyle = '#fff';
    ctx.fillText(text, x1 * sx + 4, top + 3);
  }
  const s = meta.summary;
  c.summary.textContent = s.persons
    ? `${s.persons} orang · ${s.ok} lengkap · ${s.violations} melanggar` : 'Tidak ada orang';
  c.summary.classList.toggle('alert', s.violations > 0);
}

function shownFps(c) {
  const now = performance.now();
  c.frames = c.frames.filter((t) => now - t < 4000);
  return c.frames.length / 4;
}

function onStatus(status) {
  const s = status.server;
  serverEl.textContent = [
    `CPU ${fmt(s.cpu_busy_pct)}%`,
    `inferensi ${fmt(s.infer_ms_p50)} ms/frame`,
    `kapasitas ±${fmt(s.capacity_fps)} fps total`,
    `${s.workers}×${s.threads} worker`,
    s.pool_ready ? null : (s.pool_error ? `worker gagal: ${s.pool_error}` : 'worker sedang memuat model…'),
    `${s.viewers} penonton`,
  ].filter(Boolean).join(' · ');
  for (const cam of status.cameras) updateCard(cam);
}

function updateCard(cam) {
  const c = card(cam.id);
  c.cam = cam;
  c.node.classList.toggle('online', cam.online);
  const w = cam.window;
  const e = cam.esp || {};
  const device = [cam.info.board, cam.info.sensor, e.rssi != null ? `RSSI ${e.rssi} dBm` : null,
    e.psram_free != null ? `PSRAM bebas ${Math.round(e.psram_free / 1024)} KB` : null].filter(Boolean).join(' · ');
  const rows = [
    ['Target', `${cam.fps} fps · ${cam.mode === 'auto' ? 'Auto' : 'Manual'} · ${cam.reason}`],
    ['Dikirim ESP', e.fps != null ? `${fmt(e.fps, 1)} fps · kirim ${fmt(e.send_ms)} ms/frame · lewati ${e.skipped ?? 0}` : '–'],
    ['Diterima', `${fmt(w.rx_fps, 1)} fps · ${fmt(w.frame_kb, 1)} KB/frame`],
    ['Dideteksi', `${fmt(w.done_fps, 1)} fps · tampil di sini ${fmt(shownFps(c), 1)} fps`],
    ['Usia frame saat tampil', c.ageMs == null ? 'Menunggu frame terbaru' : `±${fmt(c.ageMs)} ms dari penerimaan server`],
    ['Latensi server', w.latency_ms_p50 != null ? `p50 ${w.latency_ms_p50} ms · p95 ${w.latency_ms_p95} ms` : '–'],
    ['Dibuang server', `${fmt(w.drop_pct, 1)}% (4 detik terakhir)`],
    ['Perangkat', device || '–'],
  ];
  c.stats.replaceChildren(...rows.flatMap(([key, value]) => {
    const dt = document.createElement('dt');
    const dd = document.createElement('dd');
    dt.textContent = key;
    dd.textContent = value;
    return [dt, dd];
  }));
  c.node.querySelector('.overlay').textContent = cam.online ? 'Menunggu frame terbaru…' : 'Kamera offline';
  if (!c.dirty && !c.form.contains(document.activeElement)) {
    const f = c.form;
    f.mode.value = cam.mode;
    f.fps.value = cam.mode === 'manual' ? cam.manual_fps : cam.auto_max;
    f.framesize.value = cam.framesize;
    f.quality.value = cam.quality;
    c.fpsLabel.textContent = cam.mode === 'manual' ? 'FPS' : 'FPS maks.';
  }
}

setInterval(() => {
  const now = performance.now();
  for (const c of cards.values()) c.node.classList.toggle('fresh', now - c.frameAt < 4000);
}, 1000);

function reconnect() {
  if (document.hidden) return;
  clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(connect, retryMs);
  retryMs = Math.min(retryMs * 2, 10000);
}

async function connect() {
  if (document.hidden || connecting || socket) return;
  connecting = true;
  let status;
  try {
    const start = Date.now();
    const answer = await fetch('/api/status', { cache: 'no-store' });
    if (answer.status === 401) { location.href = '/'; return; }
    if (!answer.ok) throw new Error('status unavailable');
    status = await answer.json();
    if (!Number.isFinite(status.server.time_ms)) throw new Error('viewer server requires update');
    const end = Date.now();
    clockOffset = status.server.time_ms - (start + end) / 2;
    clockUncertainty = (end - start) / 2;
    onStatus(status);
  } catch (error) {
    connecting = false;
    reconnect();
    return;
  }
  connecting = false;
  if (document.hidden) return;
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/view?flow=ack`);
  ws.binaryType = 'arraybuffer';
  ws.onopen = () => {
    linkEl.textContent = 'Terhubung';
    linkEl.classList.add('on');
    retryMs = 1000;
  };
  ws.onmessage = (event) => {
    if (typeof event.data === 'string') onStatus(JSON.parse(event.data));
    else onFrame(event.data, ws);
  };
  ws.onclose = () => {
    if (socket !== ws) return;
    socket = null;
    linkEl.textContent = 'Terputus, menyambung ulang…';
    linkEl.classList.remove('on');
    reconnect();
  };
  socket = ws;
}

document.addEventListener('visibilitychange', () => {
  clearTimeout(reconnectTimer);
  if (document.hidden) {
    for (const c of cards.values()) c.next = null;
    if (socket) socket.close(1000, 'hidden');
  } else connect();
});

connect();
