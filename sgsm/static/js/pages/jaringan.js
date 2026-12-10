// Jaringan (net monitor): connectivity, interfaces, STB-CAM access point clients, node links.
import { h, fmt, dur, onLive, held, ring, preloadHistory, lineChart, table, td, pill } from '../core.js';

export function render(view) {
  const body = h('div');
  view.append(h('h1', {}, 'Jaringan'), h('p', { class: 'subtitle' }, 'Koneksi STB, trafik antarmuka, AP STB-CAM, dan sinyal tiap node. Diperbarui tiap detik (cek koneksi tiap 10 dtk).'), body);
  preloadHistory(['net.gw_ms', 'net.inet_ms', 'net.dns_ms', 'if.eth1.rx', 'if.eth1.tx', 'if.wlan0.rx', 'if.wlan0.tx']);
  return onLive((live) => {
    if (held()) return;
    const net = live.net || {}, wifi = live.wifi || {}, ap = wifi.ap || {};
    const check = (label, ok, ms, sub) => h('div', { class: `kpi ${ok === false ? 'bad' : ''}` }, h('span', {}, label),
      h('b', {}, ok === false ? 'GAGAL' : fmt(ms, ms < 10 ? 1 : 0, ' ms')), h('small', {}, sub));
    body.replaceChildren(
      h('div', { class: 'kpis' },
        check('Router (ping)', net.gw_ms === null && net.gw_ip ? false : null, net.gw_ms, `${net.uplink || '–'} → ${net.gw_ip || '–'}`),
        check('Internet (TCP 1.1.1.1:443)', net.internet, net.internet_ms, 'jalur ke cloud'),
        check('DNS (pypi.org)', net.dns, net.dns_ms, 'resolusi nama'),
        h('div', { class: `kpi ${net.ntp ? '' : 'warn'}` }, h('span', {}, 'Jam (NTP)'), h('b', {}, net.ntp ? 'sinkron' : 'TIDAK'), h('small', {}, 'penting untuk waktu bukti')),
        h('div', { class: 'kpi' }, h('span', {}, 'Link sbx'), h('b', {}, live.sbx?.link || '–'), h('small', {}, live.sbx?.state ? `status ${live.sbx.state}` : ''))),
      h('div', { class: 'grid wide' },
        h('section', { class: 'card' }, h('h2', {}, 'Waktu tempuh (ms)'), lineChart([
          { label: 'router', points: ring('net.gw_ms') }, { label: 'internet', points: ring('net.inet_ms'), decimals: 0 },
          { label: 'DNS', points: ring('net.dns_ms'), decimals: 0 }], { min: 0 })),
        h('section', { class: 'card' }, h('h2', {}, 'Trafik antarmuka (KB/s)'), lineChart([
          { label: 'eth1 rx', points: ring('if.eth1.rx'), decimals: 0 }, { label: 'eth1 tx', points: ring('if.eth1.tx'), decimals: 0 },
          { label: 'wlan0 rx', points: ring('if.wlan0.rx'), decimals: 0 }, { label: 'wlan0 tx', points: ring('if.wlan0.tx'), decimals: 0 }], { min: 0 }),
        table(['Antarmuka', 'rx KB/s', 'tx KB/s', 'error rx/tx', 'drop rx/tx'], Object.entries(net.ifaces || {}).map(([n, i]) =>
          h('tr', {}, td(n), td(fmt(i.rx_kbps, 1)), td(fmt(i.tx_kbps, 1)), h('td', { class: i.rx_err + i.tx_err ? 'warn' : '' }, `${i.rx_err} / ${i.tx_err}`),
            td(`${i.rx_drop} / ${i.tx_drop}`))), { compact: true })),
        h('section', { class: 'card' }, h('h2', {}, `AP ${ap.ssid || 'STB-CAM'}`, h('span', { class: 'right small dim' }, `ch ${ap.channel || '–'} · ${ap.txpower || '–'} dBm · ${ap.type || ''}`)),
          table(['Klien', 'MAC', 'Sinyal', 'tx / rx Mbit/s', 'Diam', 'Tersambung'], (wifi.clients || []).map((cl) =>
            h('tr', {}, td(cl.node || h('span', { class: 'dim' }, 'tak dikenal (monitor?)')), td(cl.mac),
              h('td', { class: (cl.signal || 0) < -75 ? 'bad' : (cl.signal || 0) < -67 ? 'warn' : '' }, fmt(cl.signal, 0, ' dBm')),
              td(`${fmt(cl.tx_mbps, 0)} / ${fmt(cl.rx_mbps, 0)}`), td(`${fmt(cl.inactive_ms)} ms`), td(dur(cl.connected_s)))),
          { empty: 'Belum ada perangkat di STB-CAM.' }),
          h('p', { class: 'help' }, 'Sinyal: > −67 dBm bagus, −67…−75 cukup, < −75 lemah (fps turun).')),
        h('section', { class: 'card' }, h('h2', {}, 'Node: jaringan'),
          table(['Node', 'Wi-Fi', 'ch', 'RSSI', 'IP', 'Ke gateway', 'Jaringan ke sbx'], (live.cams || []).map((c) => c.online
            ? h('tr', {}, td(c.id), td(c.ssid || '–'), td(c.ch ?? '–'), h('td', { class: (c.rssi || 0) < -75 ? 'bad' : (c.rssi || 0) < -67 ? 'warn' : '' }, fmt(c.rssi, 0, ' dBm')),
              td(c.ip || '–'), td(`${dur(c.up_s)} · ${fmt(c.node_connects)}× sambung`), td(c.net_ms !== undefined ? fmt(c.net_ms, 0, ' ms') : '–'))
            : h('tr', {}, td(c.id), h('td', { colspan: 6 }, pill('offline', 'bad'))))))));
  });
}
