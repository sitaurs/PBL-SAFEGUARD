// SGSM shell: login, navigation, top bar (system state, alarm banner, live indicator).
import { S, h, api, act, toast, startLive, stopLive, onLive, confirmBox, role, ringPush } from './core.js';
import * as overview from './pages/overview.js';
import * as insiden from './pages/insiden.js';
import * as kamera from './pages/kamera.js';
import * as preview from './pages/preview.js';
import * as jaringan from './pages/jaringan.js';
import * as statistik from './pages/statistik.js';
import * as node from './pages/node.js';
import * as inferensi from './pages/inferensi.js';
import * as pemrosesan from './pages/pemrosesan.js';
import * as oled from './pages/oled.js';
import * as stb from './pages/stb.js';
import * as audit from './pages/audit.js';
import * as akun from './pages/akun.js';

const PAGES = { ringkasan: overview, insiden, kamera, preview, jaringan, statistik, node, inferensi, pemrosesan, oled, stb, audit, akun };
const view = document.getElementById('view');
let cleanup = null;
const silentButton = document.getElementById('silent-toggle');
let silentState = null, silentBusy = false, silentCheckedAt = 0;
function showSilent(state) {
  silentState = state;
  const known = typeof state?.silent === 'boolean';
  silentButton.disabled = silentBusy || !known || !role('operator');
  silentButton.setAttribute('aria-checked', String(known && state.silent));
  silentButton.classList.toggle('is-silent', known && state.silent);
  silentButton.querySelector('.silent-label').textContent = !known ? 'Silent · belum terhubung' : state.silent ? 'Silent ON' : 'Silent OFF';
}
async function checkSilent() {
  if (!S.me || silentBusy || Date.now() - silentCheckedAt < 3000) return;
  silentCheckedAt = Date.now(); silentBusy = true;
  try { showSilent(await api('/api/alarms/mode')); }
  catch { showSilent(null); }
  finally { silentBusy = false; showSilent(silentState); }
}
silentButton.addEventListener('click', async () => {
  if (silentBusy || typeof silentState?.silent !== 'boolean' || !role('operator')) return;
  const silent = !silentState.silent;
  silentBusy = true; showSilent(silentState);
  try {
    const result = await api('/api/alarms/mode', { silent });
    showSilent(result);
    toast(silent ? 'Mode silent aktif. Buzzer ditahan; deteksi dan WhatsApp tetap berjalan.' : 'Mode silent nonaktif. Perintah alarm berikutnya dapat berbunyi.', 'ok');
    if (result.stop_failed?.length) toast(`Belum dapat mengirim stop ke ${result.stop_failed.join(', ')}. Perintah bunyi baru tetap diblokir.`, 'bad');
  } catch (e) { showSilent(null); toast(`Mode silent: ${e.message}. Periksa status sebelum mencoba lagi.`, 'bad'); }
  finally { silentBusy = false; showSilent(silentState); silentCheckedAt = 0; checkSilent(); }
});

function showLogin(message) {
  stopLive();
  document.getElementById('app').hidden = true;
  const box = document.getElementById('login');
  box.hidden = false;
  const err = h('p', { class: 'error' }, message || '');
  box.replaceChildren(h('section', { class: 'card login-card' },
    h('div', { class: 'brand' }, h('b', {}, 'SGSM'), h('span', {}, 'SafeGuard Management System')),
    h('form', { onsubmit: async (ev) => {
      ev.preventDefault();
      const f = new FormData(ev.target);
      try {
        S.me = await api('/api/login', { user: f.get('user'), password: f.get('password') });
        start();
      } catch (e) { err.textContent = e.message; }
    } },
    h('label', {}, 'User', h('input', { name: 'user', autocomplete: 'username', required: true, autofocus: true })),
    h('label', {}, 'Password', h('input', { name: 'password', type: 'password', autocomplete: 'current-password', required: true })),
    h('button', { class: 'primary', type: 'submit' }, 'Masuk'), err),
    h('p', { class: 'help' }, 'Konsol teknis STB + sbx. Hanya dari LAN, bukan dari Wi-Fi STB-CAM.')));
}
window.addEventListener('sgsm-logout', () => showLogin('Sesi habis, silakan masuk lagi.'));

function start() {
  document.getElementById('login').hidden = true;
  document.getElementById('app').hidden = false;
  document.getElementById('who').replaceChildren(
    h('span', {}, `${S.me.user}`, h('span', { class: 'pill' }, S.me.role)),
    h('button', { class: 'small', onclick: async () => { await api('/api/logout', {}).catch(() => {}); S.me = null; showLogin(); } }, 'Keluar'));
  document.getElementById('side-foot').textContent = `STB ${location.hostname} · LAN only`;
  startLive();
  silentCheckedAt = 0; checkSilent();
  onLive(recordRing);
  onLive(topbar);
  setInterval(liveAge, 1000);
  route();
}

// Same series names as the server history (sgsm/monitor.py), so charts join stored and live points.
const CAM_KEYS = ['node_fps', 'recv_fps', 'sent_fps', 'result_fps', 'skip_fps', 'drop_fps', 'server_fps', 'e2e_p50', 'e2e_p95',
  'server_ms', 'net_ms', 'rssi', 'kbps_in', 'kbps_up', 'persons'];
function recordRing(live) {
  const t = live.t;
  const put = (k, v) => ringPush(k, t, v);
  put('stb.cpu', live.stb?.cpu_pct); put('stb.temp', live.stb?.temp_c); put('stb.ram_free', live.stb?.ram_free_mb);
  put('net.gw_ms', live.net?.gw_ms); put('net.inet_ms', live.net?.internet_ms); put('net.dns_ms', live.net?.dns_ms);
  put('sbx.cpu', live.sbx?.server?.cpu_pct); put('sbx.infer_ms', live.sbx?.server?.infer_ms);
  for (const [n, i] of Object.entries(live.net?.ifaces || {})) { put(`if.${n}.rx`, i.rx_kbps); put(`if.${n}.tx`, i.tx_kbps); }
  for (const c of live.cams || []) if (c.online) for (const k of CAM_KEYS) put(`cam.${c.id}.${k}`, c[k]);
}

function liveAge() {
  const el = document.getElementById('live-ind');
  const age = S.liveAt ? (Date.now() - S.liveAt) / 1000 : null;
  const stale = age === null || age > 5;
  el.className = `live-ind ${stale ? 'stale' : ''}`;
  el.replaceChildren(h('i', { class: 'dot' }), stale ? (age === null ? 'menyambung…' : `data ${Math.round(age)} dtk lalu`) : 'LIVE');
}

function topbar(live) {
  checkSilent();
  const alerts = live.alerts || [];
  const high = alerts.filter((a) => a.level === 'high');
  const med = alerts.filter((a) => a.level === 'med');
  const st = document.getElementById('sys-state');
  st.className = `sys-state ${high.length ? 'bad' : med.length ? 'warn' : ''}`;
  st.replaceChildren(h('i', { class: 'dot' }), high.length ? 'Gangguan' : med.length ? 'Waspada' : 'Normal',
    h('small', {}, alerts.length ? `${high.length} tinggi · ${med.length} sedang · ${alerts.length - high.length - med.length} rendah` : 'tidak ada peringatan'));
  const ringing = (live.cams || []).filter((c) => c.online && c.alarm);
  const banner = document.getElementById('alarm-banner');
  banner.hidden = !ringing.length;
  if (ringing.length) {
    banner.replaceChildren(`🔔 ALARM: ${ringing.map((c) => c.id).join(', ')}`,
      role('operator') && h('button', { class: 'danger solid small', onclick: async () => {
        if (await confirmBox({ title: 'Mute semua alarm?', text: 'Buzzer berhenti untuk insiden yang sedang berjalan. Deteksi tetap jalan.', ok: 'Mute semua', danger: true })) {
          const r = await act('Mute semua', () => api('/api/alarms/mute-all', {}));
          if (r) toast(`Dibisukan: ${r.muted.join(', ') || '-'}`, 'ok');
        }
      } }, 'Mute semua'));
  }
}

function route() {
  if (cleanup) { try { cleanup(); } catch (e) { /* ignore */ } cleanup = null; }
  const [name, ...rest] = (location.hash || '#ringkasan').slice(1).split('/');
  const page = PAGES[name] ? name : 'ringkasan';
  document.querySelectorAll('#nav a').forEach((a) => a.classList.toggle('active', a.dataset.p === page));
  document.getElementById('side').classList.remove('open');
  view.replaceChildren();
  window.scrollTo(0, 0);
  cleanup = PAGES[page].render(view, rest.map(decodeURIComponent)) || null;
}
window.addEventListener('hashchange', () => S.me && route());
document.getElementById('menu-btn').addEventListener('click', () => document.getElementById('side').classList.toggle('open'));

api('/api/me').then((me) => { S.me = me; start(); }).catch(() => showLogin());
