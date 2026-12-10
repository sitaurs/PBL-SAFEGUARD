// Statistik: history 15 min (1 s) / 1 h / 24 h / 7 d (1 min averages from SQLite), CSV export.
import { h, api, ring, lineChart, S, toast } from '../core.js';

const RANGES = [['15 mnt', 900], ['1 jam', 3600], ['24 jam', 86400], ['7 hari', 604800]];

function groups(cams) {
  const out = [];
  for (const c of cams) {
    out.push({ title: `${c} · fps`, keys: [[`cam.${c}.recv_fps`, 'diterima STB'], [`cam.${c}.result_fps`, 'hasil'], [`cam.${c}.node_fps`, 'node']], min: 0 });
    out.push({ title: `${c} · latensi ms`, keys: [[`cam.${c}.e2e_p50`, 'p50'], [`cam.${c}.e2e_p95`, 'p95'], [`cam.${c}.server_ms`, 'server']], min: 0 });
  }
  out.push({ title: 'STB · CPU % & suhu °C', keys: [['stb.cpu', 'CPU %'], ['stb.temp', 'suhu °C']], min: 0 });
  out.push({ title: 'Jaringan · waktu tempuh ms', keys: [['net.gw_ms', 'router'], ['net.inet_ms', 'internet'], ['net.dns_ms', 'DNS']], min: 0 });
  out.push({ title: 'eth1 · KB/s', keys: [['if.eth1.rx', 'rx'], ['if.eth1.tx', 'tx']], min: 0 });
  out.push({ title: 'sbx · CPU % & inferensi ms', keys: [['sbx.cpu', 'CPU %'], ['sbx.infer_ms', 'inferensi ms']], min: 0 });
  return out;
}

export function render(view) {
  let range = 900;
  let data = {};
  const seg = h('div', { class: 'seg' });
  const body = h('div', { class: 'grid wide' });
  const exportBtn = h('button', { onclick: () => exportCsv() }, 'Unduh CSV');
  view.append(h('h1', {}, 'Statistik'), h('p', { class: 'subtitle' }, '15 menit: titik per detik. 1 jam ke atas: rata-rata per menit (disimpan 7 hari di STB).'),
    h('div', { class: 'row' }, seg, h('span', { class: 'right' }, exportBtn)), body);
  const cams = () => (S.live?.cams || []).map((c) => c.id);

  async function load() {
    seg.replaceChildren(...RANGES.map(([label, s]) => h('button', { class: s === range ? 'on' : '', onclick: () => { range = s; load(); } }, label)));
    const gs = groups(cams());
    const keys = gs.flatMap((g) => g.keys.map((k) => k[0]));
    if (range > 900) {
      try { data = (await api(`/api/history?s=${range}&keys=${encodeURIComponent(keys.join(','))}`)).series; } catch (e) { toast(e.message, 'bad'); }
    }
    draw();
  }
  function series(k) { return range <= 900 ? ring(k) : (data[k] || []); }
  function draw() {
    body.replaceChildren(...groups(cams()).map((g) => h('section', { class: 'card' },
      lineChart(g.keys.map(([k, label]) => ({ label, points: series(k) })), { title: g.title, seconds: range, min: g.min }))));
  }
  function exportCsv() {
    const gs = groups(cams());
    const rows = [['waktu', 'seri', 'nilai']];
    for (const g of gs) for (const [k] of g.keys) for (const [t, v] of series(k)) rows.push([new Date(t * 1000).toISOString(), k, v]);
    const blob = new Blob([rows.map((r) => r.join(',')).join('\n')], { type: 'text/csv' });
    const a = h('a', { href: URL.createObjectURL(blob), download: `sgsm-statistik-${range}s.csv` });
    a.click();
    URL.revokeObjectURL(a.href);
  }
  load();
  const timer = setInterval(() => { if (range <= 900) draw(); }, 2000);
  return () => clearInterval(timer);
}
