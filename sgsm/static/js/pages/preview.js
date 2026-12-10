import { S, h, fmt, onLive } from '../core.js';

export function render(view, args) {
  let selected = args[0] || null, cameras = [], disposed = false, paused = false;
  let timer = null, controller = null, etag = '', receivedAt = null, ageAt = 0, fetchedAt = 0;
  let displayed = 0, rateAt = performance.now(), displayFps = 0, lastError = '';
  let raw = false;
  const processing = h('span', { class: 'pill' }, '');
  const compare = h('button', { type: 'button', disabled: true, onclick: () => {
    raw = !raw; etag = '';
    compare.textContent = raw ? 'Lihat hasil STB' : 'Lihat gambar asli';
    cancelRequest(); schedule(0);
  } }, 'Lihat gambar asli');
  const select = h('select', { id: 'preview-camera', 'aria-label': 'Pilih kamera', onchange: () => {
    location.hash = `#preview/${encodeURIComponent(select.value)}`;
  } });
  const toggle = h('button', { type: 'button', onclick: () => {
    paused = !paused;
    toggle.textContent = paused ? 'Lanjutkan preview' : 'Jeda preview';
    if (paused) cancelRequest(); else schedule(0);
    paintStatus();
  } }, 'Jeda preview');
  const status = h('span', { class: 'pill', role: 'status' }, 'Menunggu kamera');
  const canvas = h('canvas', { width: 640, height: 480, role: 'img', 'aria-label': 'Preview kamera dari STB', hidden: true });
  const placeholder = h('p', { class: 'preview-placeholder' }, 'Menunggu frame kamera dari STB.');
  const ageText = h('b', {}, '–'), receivedText = h('b', {}, '–'), recvFps = h('b', {}, '–'), shownFps = h('b', {}, '–');
  const detailLink = h('a', {}, 'Lihat jalur frame kamera');
  view.append(h('h1', {}, 'Preview live STB'),
    h('p', { class: 'subtitle' }, 'Gambar dari STB. Bagian gelap OV2640 diterangkan sebelum preview dan YOLO; preview tetap tersedia saat inferensi dijeda.'),
    h('section', { class: 'card preview-card' },
      h('div', { class: 'row' }, h('label', { for: 'preview-camera' }, 'Kamera'), select, toggle, compare, processing,
        h('span', { class: 'right' }, status)),
      h('div', { class: 'preview-picture' }, canvas, placeholder),
      h('div', { class: 'preview-metrics' },
        metric('Diterima STB', recvFps), metric('Tampil di halaman', shownFps),
        metric('Usia frame', ageText), metric('Waktu terima STB', receivedText)), detailLink,
      h('p', { class: 'help' }, 'Pembanding asli hanya mengubah tampilan ini. YOLO memakai hasil STB untuk OV2640.')));

  function metric(label, value) { return h('div', {}, h('span', { class: 'dim small' }, label), value); }
  function frameAge() { return receivedAt === null ? null : ageAt + (performance.now() - fetchedAt) / 1000; }
  function paintStatus() {
    const age = frameAge();
    ageText.textContent = age === null ? '–' : `${age.toFixed(1)} dtk`;
    receivedText.textContent = receivedAt === null ? '–' : new Date(receivedAt * 1000).toLocaleTimeString('id-ID', { hour12: false });
    shownFps.textContent = `${displayFps.toFixed(1)} fps`;
    const waiting = age === null, stale = age !== null && age > 2;
    const text = paused ? 'Preview dijeda' : document.hidden ? 'Tab tidak aktif' : lastError ||
      (waiting ? 'Menunggu frame' : stale ? 'Frame terhenti' : 'LIVE');
    status.textContent = text;
    status.className = `pill ${paused || document.hidden ? '' : stale || lastError ? 'warn' : waiting ? '' : 'ok'}`;
    placeholder.textContent = lastError || (selected ? 'Menunggu frame kamera dari STB.' : 'Belum ada kamera terdaftar.');
  }
  function cancelRequest() {
    clearTimeout(timer); timer = null;
    controller?.abort(); controller = null;
  }
  function schedule(delay) {
    clearTimeout(timer);
    timer = null;
    if (!disposed && !paused && !document.hidden && selected && !controller) timer = setTimeout(poll, delay);
  }
  async function poll() {
    timer = null;
    if (disposed || paused || document.hidden || !selected || controller) return;
    const started = performance.now(), request = new AbortController();
    controller = request;
    const timeout = setTimeout(() => request.abort(), 4500);
    let delay = 1000 / 15;
    try {
      const response = await fetch(`/api/preview/${encodeURIComponent(selected)}${raw ? '?raw=1' : ''}`, {
        credentials: 'same-origin', cache: 'no-store', signal: request.signal,
        headers: etag ? { 'If-None-Match': etag } : {},
      });
      if (response.status === 401) {
        S.me = null;
        window.dispatchEvent(new Event('sgsm-logout'));
        return;
      }
      if (response.status !== 304 && !response.ok) throw new Error(response.status === 404 ?
        'Kamera tidak tersambung' : response.status === 503 ? 'Menunggu frame kamera' : 'Preview STB tidak tersedia');
      const sensor = response.headers.get('X-Frame-Sensor') || '';
      const profile = response.headers.get('X-Frame-Processing') || 'raw';
      compare.disabled = sensor !== 'OV2640';
      processing.textContent = profile === 'ov2640-shadow-v1' ? 'OV2640 · Terang STB' : `Asli${sensor ? ' · ' + sensor : ''}`;
      if (response.status === 200) {
        const bitmap = await createImageBitmap(await response.blob());
        try {
          if (disposed || paused || document.hidden) return;
          if (canvas.width !== bitmap.width || canvas.height !== bitmap.height) {
            canvas.width = bitmap.width; canvas.height = bitmap.height;
          }
          canvas.getContext('2d').drawImage(bitmap, 0, 0);
          canvas.hidden = false; placeholder.hidden = true;
          etag = response.headers.get('ETag') || '';
          displayed++;
        } finally { bitmap.close(); }
      }
      const at = Number(response.headers.get('X-Frame-Received-At'));
      const age = Number(response.headers.get('X-Frame-Age'));
      if (at > 0 && Number.isFinite(age)) { receivedAt = at; ageAt = Math.max(0, age); fetchedAt = performance.now(); }
      lastError = '';
    } catch (error) {
      if (disposed || paused || document.hidden) return;
      lastError = error.name === 'AbortError' ? 'Preview STB tidak merespons' : error.message;
      delay = 1000;
    } finally {
      clearTimeout(timeout);
      if (controller === request) controller = null;
      paintStatus();
      schedule(Math.max(0, delay - (performance.now() - started)));
    }
  }
  function stop() { disposed = true; cancelRequest(); }
  function visibility() { if (document.hidden) cancelRequest(); else schedule(0); paintStatus(); }
  document.addEventListener('visibilitychange', visibility);
  window.addEventListener('sgsm-logout', stop);
  const unsubscribe = onLive(live => {
    cameras = live.cams || [];
    const ids = cameras.map(c => c.id);
    if (!selected) selected = (cameras.find(c => c.online) || cameras[0] || {}).id || null;
    if (selected && !ids.includes(selected)) ids.push(selected);
    const signature = JSON.stringify(ids);
    if (select.dataset.cameras !== signature) {
      select.replaceChildren(...ids.map(id => h('option', { value: id }, id)));
      select.dataset.cameras = signature;
    }
    select.value = selected || '';
    const camera = cameras.find(c => c.id === selected);
    recvFps.textContent = `${fmt(camera?.recv_fps, 1)} fps`;
    if (selected) detailLink.href = `#kamera/${encodeURIComponent(selected)}`;
    if (selected && !timer && !controller) schedule(0);
    paintStatus();
  });
  const clock = setInterval(() => {
    const now = performance.now();
    displayFps = displayed / ((now - rateAt) / 1000); displayed = 0; rateAt = now;
    paintStatus();
  }, 1000);
  return () => {
    stop(); clearInterval(clock); unsubscribe();
    document.removeEventListener('visibilitychange', visibility);
    window.removeEventListener('sgsm-logout', stop);
  };
}
