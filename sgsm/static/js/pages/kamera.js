// Kamera & jalur frame: one camera, every hop from the node to the result, with 15-minute charts.
import { h, fmt, dur, onLive, held, ring, preloadHistory, lineChart, pill, table, td } from '../core.js';
import { camStatus, hopLevel, nodeCommands } from './common.js';

export function render(view, args) {
  let sel = args[0] || null;
  const tabs = h('div', { class: 'seg' });
  const body = h('div');
  view.append(h('h1', {}, 'Kamera & jalur frame'),
    h('p', { class: 'subtitle' }, 'Setiap frame: node → STB → sbx → hasil kembali ke STB. Angka fps rata-rata 5 detik.'),
    h('div', { class: 'row' }, tabs), body);
  let preloaded = null;
  return onLive((live) => {
    if (held()) return;
    const cams = live.cams || [];
    if (!sel || !cams.find((c) => c.id === sel)) sel = (cams.find((c) => c.online) || cams[0] || {}).id;
    tabs.replaceChildren(...cams.map((c) => h('button', { class: c.id === sel ? 'on' : '', onclick: () => { location.hash = `#kamera/${encodeURIComponent(c.id)}`; } },
      `${c.online ? (c.alarm ? '🔔 ' : '● ') : '○ '}${c.id}`)));
    const c = cams.find((x) => x.id === sel);
    if (!c) { body.replaceChildren(h('p', { class: 'empty' }, 'Belum ada kamera.')); return; }
    const key = (k) => `cam.${c.id}.${k}`;
    if (preloaded !== c.id) {
      preloaded = c.id;
      preloadHistory(['node_fps', 'recv_fps', 'sent_fps', 'result_fps', 'e2e_p50', 'e2e_p95', 'server_ms', 'rssi', 'kbps_in', 'kbps_up', 'persons'].map(key));
    }
    const [text, cls] = camStatus(c);
    if (!c.online) {
      body.replaceChildren(h('section', { class: 'card bad' }, h('h2', {}, c.id, h('span', { class: 'pill bad' }, text)),
        h('p', {}, `Node tidak tersambung ke gateway. Terakhir terlihat: ${c.seen ? new Date(c.seen * 1000).toLocaleString('id-ID') : '–'}.`)));
      return;
    }
    const stage = (label, v, ref, sub, extra) => h('div', { class: `stage ${hopLevel(v, ref)}` }, h('span', {}, label), h('b', {}, fmt(v, 1)), h('small', {}, 'fps'), h('small', {}, sub), extra);
    const e2e = c.e2e_p50 || 0, srv = c.server_ms || 0;
    const srvPct = e2e ? Math.min(100, (srv / e2e) * 100) : 0;
    const bar = h('div', { class: 'latbar' }, h('i', { class: 'srv' }), h('i', { class: 'netp' }));
    bar.children[0].style.width = `${srvPct}%`;
    bar.children[1].style.width = `${100 - srvPct}%`;
    body.replaceChildren(
      h('section', { class: `card ${cls === 'bad' ? 'bad' : ''}` },
        h('a', { href: `#preview/${encodeURIComponent(c.id)}` }, 'Buka preview live STB'),
        h('h2', {}, c.id, h('span', { class: `pill ${cls}` }, text), h('span', { class: 'right' }, nodeCommands(c, { full: true }))),
        h('div', { class: 'bigpipe' },
          stage('1 · Node mengirim', c.node_fps, c.target_fps, `target ${fmt(c.target_fps)} · kirim ${fmt(c.send_ms)} ms/frame`),
          stage('2 · Diterima STB', c.recv_fps, c.node_fps, `${fmt(c.kbps_in)} KB/s dari node`),
          stage('3 · Dikirim ke sbx', c.sent_fps, c.recv_fps, `${fmt(c.kbps_up)} KB/s · drop ${fmt(c.drop_fps, 1)}/s`),
          stage('4 · Dianalisis sbx', c.server_fps ?? c.result_fps, c.sent_fps, `dilewati ${fmt(c.skip_fps, 1)}/s (sibuk)`),
          stage('5 · Hasil kembali ke STB', c.result_fps, c.sent_fps, `model ${c.profile || '–'}`),
          h('div', { class: 'stage' }, h('span', {}, '6 · Decision engine'), h('b', { class: 'dim' }, '–'), h('small', {}, 'belum aktif'), h('small', {}, 'dipasang tahap berikut'))),
        h('h3', {}, 'Latensi frame tiba di STB → hasil kembali'),
        h('div', { class: 'row' }, h('b', {}, `p50 ${fmt(c.e2e_p50)} ms`), h('span', { class: 'dim' }, `p95 ${fmt(c.e2e_p95)} ms`),
          h('span', { class: 'right small' }, h('i', { class: 'sw sw-srv' }), `server (antrean + YOLO) ${fmt(srv)} ms`, h('i', { class: 'sw sw-net' }), `jaringan STB⇄sbx ${fmt(c.net_ms)} ms`)),
        bar),
      h('div', { class: 'grid wide' },
        h('section', { class: 'card' }, h('h2', {}, 'fps per tahap (15 menit)'), lineChart([
          { label: 'node', points: ring(key('node_fps')) }, { label: 'diterima STB', points: ring(key('recv_fps')) },
          { label: 'ke sbx', points: ring(key('sent_fps')) }, { label: 'hasil', points: ring(key('result_fps')) }], { min: 0 })),
        h('section', { class: 'card' }, h('h2', {}, 'Latensi (ms)'), lineChart([
          { label: 'p50', points: ring(key('e2e_p50')), decimals: 0 }, { label: 'p95', points: ring(key('e2e_p95')), decimals: 0 },
          { label: 'server', points: ring(key('server_ms')), decimals: 0 }], { min: 0 })),
        h('section', { class: 'card' }, h('h2', {}, 'Sinyal & bandwidth'), lineChart([
          { label: 'RSSI dBm', points: ring(key('rssi')), decimals: 0 }], { title: 'RSSI node (−90 lemah … −20 kuat)', min: -90, max: -20 }),
        lineChart([{ label: 'node→STB KB/s', points: ring(key('kbps_in')), decimals: 0 }, { label: 'STB→sbx KB/s', points: ring(key('kbps_up')), decimals: 0 }], { min: 0, height: 140 })),
        h('section', { class: 'card' }, h('h2', {}, 'Deteksi (hasil terbaru)'),
          h('div', { class: 'kpis' },
            h('div', { class: 'kpi' }, h('span', {}, 'Orang (conf ≥ 0,5)'), h('b', {}, fmt(c.persons))),
            h('div', { class: 'kpi' }, h('span', {}, 'Helm (≥ 0,45)'), h('b', {}, fmt(c.helmet))),
            h('div', { class: 'kpi' }, h('span', {}, 'Rompi (≥ 0,45)'), h('b', {}, fmt(c.vest))),
            h('div', { class: 'kpi' }, h('span', {}, 'Deteksi lemah'), h('b', {}, fmt(c.weak)), h('small', {}, 'di bawah ambang'))),
          lineChart([{ label: 'orang', points: ring(key('persons')), decimals: 0 }], { min: 0, height: 120 }),
          h('p', { class: 'help' }, 'Keputusan pelanggaran nanti oleh decision engine (voting waktu, bukan satu frame).')),
        h('section', { class: 'card' }, h('h2', {}, 'Kesehatan node'),
          table(['Parameter', 'Nilai'], [
            ['Firmware / protokol', `${c.fw || '–'} / v${c.proto ?? '–'}`], ['IP · Wi-Fi', `${c.ip || '–'} · ${c.ssid || '–'} ch ${c.ch ?? '–'}`],
            ['RSSI', fmt(c.rssi, 0, ' dBm')], ['Heap bebas', c.heap ? `${Math.round(c.heap / 1024)} KB` : '–'],
            ['Uptime node / koneksi', `${dur(c.node_up_s)} / ${dur(c.up_s)}`], ['Reset terakhir', c.reset_reason || '–'],
            ['Frame dilewati node', fmt(c.skipped)], ['Error kamera / kirim', `${fmt(c.cam_errors)} / ${fmt(c.send_errors)}`],
            ['Sambung ulang ke gateway', fmt(c.node_connects)], ['Link sbx', `${c.link_state || '–'}${c.link_error ? ` · ${c.link_error}` : ''}`],
            ['Total dikirim / hasil / skip', `${fmt(c.totals?.sent)} / ${fmt(c.totals?.results)} / ${fmt(c.totals?.skips)}`],
          ].map(([k, v]) => h('tr', {}, td(k), h('td', { class: 'wrap' }, v))), { compact: true }))));
  });
}
