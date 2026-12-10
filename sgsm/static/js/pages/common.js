// Pieces shared by several pages: camera pipeline tile, alert list, node commands.
import { h, fmt, since, api, act, confirmBox, role, LEVEL_TEXT } from '../core.js';

// Level of one hop: bad when far below what the previous hop delivered.
export function hopLevel(value, ref) {
  if (value === null || value === undefined || !ref) return '';
  if (value < 0.5 * ref) return 'bad';
  if (value < 0.85 * ref) return 'warn';
  return '';
}

export function camStatus(c) {
  if (!c.online) return ['OFFLINE', 'bad'];
  if (c.alarm) return ['ALARM', 'bad'];
  if (c.safe_mode) return ['SAFE MODE', 'bad'];
  if (c.cam_ok === false) return ['kamera error', 'bad'];
  if (c.link_state && c.link_state !== 'up') return [`link ${c.link_state}`, 'warn'];
  return ['online', 'ok'];
}

export function alertList(alerts, limit) {
  const list = limit ? alerts.slice(0, limit) : alerts;
  if (!list.length) return h('p', { class: 'ok' }, '✓ Tidak ada peringatan');
  return h('ul', { class: 'alerts' }, list.map((a) => h('li', { class: a.level },
    h('span', { class: `pill ${a.level === 'high' ? 'bad' : a.level === 'med' ? 'warn' : ''}` }, LEVEL_TEXT[a.level]),
    h('span', { class: 't' }, a.text), h('small', {}, `sejak ${since(a.since)}`))));
}

export function pipeMini(c) {
  const hops = [
    ['Node kirim', c.node_fps, c.target_fps, `target ${fmt(c.target_fps)}`],
    ['Diterima STB', c.recv_fps, c.node_fps, `${fmt(c.kbps_in)} KB/s`],
    ['Ke sbx', c.sent_fps, c.recv_fps, c.drop_fps ? `drop ${fmt(c.drop_fps, 1)}/s` : `${fmt(c.kbps_up)} KB/s`],
    ['Hasil kembali', c.result_fps, c.sent_fps, c.skip_fps ? `skip ${fmt(c.skip_fps, 1)}/s` : 'fps dianalisis'],
  ];
  return h('div', { class: 'pipe' }, hops.map(([label, v, ref, sub]) =>
    h('div', { class: `hop ${hopLevel(v, ref)}` }, h('span', {}, label), h('b', {}, fmt(v, 1)), h('small', {}, sub))));
}

export function nodeCommands(c, opts = {}) {
  if (!c.mac || !c.online) return null;
  const send = async (label, what, body, confirm) => {
    if (confirm && !(await confirmBox(confirm))) return;
    const r = await act(label, () => api(`/api/nodes/${encodeURIComponent(c.mac)}/${what}`, body));
    if (r && r.sent === false) act(label, () => Promise.reject(new Error('node offline / firmware lama')));
  };
  return h('div', { class: 'row' },
    role('operator') && h('button', { class: 'small', onclick: () => send('Tes alarm', 'alarm', { action: 'start', incident: `test-${Date.now() % 1e6}`, reason: 'tes SGSM' }) }, 'Tes alarm'),
    role('operator') && c.alarm && h('button', { class: 'small danger solid', onclick: () => send('Mute', 'alarm', { action: 'mute' }) }, 'Mute'),
    role('operator') && opts.full && h('button', { class: 'small', onclick: () => send('Stop alarm', 'alarm', { action: 'stop' }) }, 'Stop alarm'),
    role('developer') && opts.full && h('button', { class: 'small danger', onclick: () => send('Restart node', 'cmd', { action: 'restart' },
      { title: `Restart ${c.id}?`, text: 'Node putus ±10–20 detik lalu tersambung lagi. Setelan tersimpan tidak hilang.', ok: 'Restart', danger: true }) }, 'Restart'));
}
