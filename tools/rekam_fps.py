#!/usr/bin/env python3
"""Rekam FPS HTTP MJPEG kamera ESP32. Python 3, tanpa paket tambahan atau perubahan Wi-Fi."""
import argparse
import csv
from datetime import datetime
import http.client
import json
import math
from pathlib import Path
import queue
import socket
import sys
import threading
import time
import urllib.error
import urllib.request


def dimensions(jpeg):
    i = 2
    while i + 9 < len(jpeg):
        if jpeg[i] != 255:
            i += 1
            continue
        marker = jpeg[i + 1]
        length = int.from_bytes(jpeg[i + 2:i + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(jpeg[i + 7:i + 9], 'big'), int.from_bytes(jpeg[i + 5:i + 7], 'big')
        if length < 2:
            break
        i += length + 2
    return 0, 0


def timestamp():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def open_stream(args, live):
    conn = http.client.HTTPConnection(args.ip, args.port, timeout=8)
    live['connection'] = conn
    try:
        conn.request('GET', args.path)
        live['socket'] = conn.sock
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f'HTTP {response.status}')
        content_type = response.getheader('Content-Type', '').lower()
        if 'multipart/' not in content_type:
            raise RuntimeError(f'Bukan stream MJPEG: {content_type}')
        if not live['socket']:
            live['socket'] = response.fp.raw._sock
        return conn, response
    except BaseException:
        conn.close()
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ip', default='192.168.4.1', help='IP kamera, default 192.168.4.1')
    duration = ap.add_mutually_exclusive_group()
    duration.add_argument('--menit', type=float, help='Durasi dalam menit, default 3')
    duration.add_argument('--detik', type=float, help='Alternatif durasi dalam detik')
    ap.add_argument('--interval', type=float, default=1, help='Interval CSV dalam detik, default 1')
    ap.add_argument('--folder', type=Path, default=Path(__file__).resolve().parent / 'hasil_fps', help='Folder hasil')
    ap.add_argument('--port', type=int, default=81, help='Port stream, default 81')
    ap.add_argument('--path', default='/stream', help='Path stream, default /stream')
    ap.add_argument('--status-port', type=int, default=80, help='Port status kamera, default 80')
    args = ap.parse_args()
    seconds = args.detik if args.detik is not None else (args.menit if args.menit is not None else 3) * 60
    if not math.isfinite(seconds) or not 1 <= seconds <= 86400:
        ap.error('Durasi harus 1 detik sampai 24 jam.')
    if not math.isfinite(args.interval) or not .1 <= args.interval <= 60:
        ap.error('Interval harus 0,1 sampai 60 detik.')
    print(f'Kamera : http://{args.ip}:{args.port}{args.path}')
    print(f'Durasi : {seconds:g} detik | interval CSV {args.interval:g} detik')
    print('Wi-Fi harus sudah tersambung. Hentikan stream di browser/HP terlebih dahulu.')
    print('Script ini tidak mengubah Wi-Fi, firmware, atau setelan kamera.\n', flush=True)
    settings = {}
    try:
        with urllib.request.urlopen(f'http://{args.ip}:{args.status_port}/status', timeout=5) as response:
            data = json.load(response)
            settings = {k: data.get(k) for k in ('framesize', 'quality', 'xclk', 'pixformat')}
    except Exception:
        print('Status kamera tidak terbaca; mencoba endpoint stream langsung.', flush=True)
    live = {}
    try:
        initial = open_stream(args, live)
    except KeyboardInterrupt:
        print('\nDibatalkan sebelum perekaman dimulai.')
        return 130
    except Exception as exc:
        print(f'\nStream belum dapat dibuka: {exc}', file=sys.stderr)
        print('Periksa IP/Wi-Fi dan hentikan stream lain di browser/HP, lalu jalankan lagi.', file=sys.stderr)
        return 2

    events = queue.Queue()
    stop = threading.Event()
    folder = args.folder.expanduser().resolve() / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True, exist_ok=False)
    print(f'Hasil  : {folder}\nCtrl+C untuk berhenti lebih awal dan tetap menyimpan hasil.\n', flush=True)

    def reader():
        current = initial
        while not stop.is_set():
            conn = None
            try:
                if current:
                    conn, response = current
                    current = None
                else:
                    conn, response = open_stream(args, live)
                    events.put(('connected', {}))
                while not stop.is_set():
                    line = response.readline()
                    if not line:
                        raise EOFError('Stream berakhir')
                    if not line.lower().startswith(b'content-length:'):
                        continue
                    length = int(line.split(b':', 1)[1])
                    if length <= 0 or length > 16 * 1024 * 1024:
                        raise ValueError('Ukuran JPEG tidak valid')
                    while True:
                        line = response.readline()
                        if not line:
                            raise EOFError('Header tidak lengkap')
                        if not line.strip():
                            break
                    jpeg = response.read(length)
                    if len(jpeg) != length:
                        raise EOFError('JPEG tidak lengkap')
                    valid = jpeg.startswith(b'\xff\xd8') and b'\xff\xd9' in jpeg[-32:]
                    events.put(('frame', (time.monotonic(), length, valid, dimensions(jpeg))))
            except Exception as exc:
                if not stop.is_set():
                    events.put(('error', str(exc)))
            finally:
                if conn:
                    conn.close()
            stop.wait(1)

    with (folder / 'kejadian.jsonl').open('w') as event_log, (folder / 'fps.csv').open('w', newline='') as csv_file:
        def event(kind, **data):
            event_log.write(json.dumps({'waktu': timestamp(), 'jenis': kind, **data}, ensure_ascii=False) + '\n')
            event_log.flush()

        fields = ['waktu', 'detik', 'durasi_interval_s', 'fps', 'fps_rata_rata', 'frame_interval', 'frame_total',
                  'jpeg_rata_rata_kb', 'jeda_terlama_s', 'koneksi', 'error']
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
        start = last_sample = last_frame = time.monotonic()
        end = start + seconds
        next_sample = start + args.interval
        next_console = start + 5
        frames = total_bytes = bad = window_frames = window_bytes = errors = 0
        connections = 1
        longest_gap = window_gap = 0.0
        sizes = []
        sample_fps = []
        current_dimensions = None
        interrupted = False
        event('mulai', ip=args.ip, durasi_diminta_s=seconds, interval_s=args.interval, setelan=settings)
        worker = threading.Thread(target=reader, daemon=True)
        worker.start()

        def sample(now, display=False):
            nonlocal last_sample, window_frames, window_bytes, window_gap
            elapsed, span = now - start, now - last_sample
            if span < .001:
                return
            fps = window_frames / span
            sample_fps.append(fps)
            gap = max(window_gap, now - last_frame)
            writer.writerow({'waktu': timestamp(), 'detik': round(elapsed, 3), 'durasi_interval_s': round(span, 3),
                             'fps': round(fps, 3), 'fps_rata_rata': round(frames / elapsed, 3),
                             'frame_interval': window_frames, 'frame_total': frames,
                             'jpeg_rata_rata_kb': round(window_bytes / window_frames / 1024, 2) if window_frames else '',
                             'jeda_terlama_s': round(gap, 3), 'koneksi': connections, 'error': errors})
            csv_file.flush()
            if display:
                print(f'{elapsed:6.0f}s | FPS {fps:6.2f} | rata-rata {frames / elapsed:6.2f} | '
                      f'frame {frames:6d} | jeda {gap:5.2f}s | error {errors}', flush=True)
            last_sample = now
            window_frames = window_bytes = 0
            window_gap = 0.0

        try:
            while time.monotonic() < end:
                timeout = max(.001, min(.2, end - time.monotonic(), next_sample - time.monotonic()))
                try:
                    kind, data = events.get(timeout=timeout)
                    if kind == 'frame' and data[0] <= end:
                        at, length, valid, dim = data
                        gap = at - last_frame
                        last_frame = at
                        longest_gap = max(longest_gap, gap)
                        window_gap = max(window_gap, gap)
                        frames += 1
                        window_frames += 1
                        total_bytes += length
                        window_bytes += length
                        bad += not valid
                        if dim != current_dimensions:
                            current_dimensions = dim
                            sizes.append(list(dim))
                            event('resolusi', lebar=dim[0], tinggi=dim[1])
                            print(f'Resolusi JPEG: {dim[0]} x {dim[1]}', flush=True)
                    elif kind == 'connected':
                        connections += 1
                        event('tersambung_ulang', koneksi=connections)
                    elif kind == 'error':
                        errors += 1
                        event('error', pesan=data)
                        print(f'  Stream terhenti: {data}. Mencoba tersambung ulang...', flush=True)
                except queue.Empty:
                    pass
                now = min(time.monotonic(), end)
                if now >= next_sample:
                    sample(now, now >= next_console or now >= end)
                    if now >= next_console:
                        next_console += 5
                    next_sample += args.interval
        except KeyboardInterrupt:
            interrupted = True
            print('\nDihentikan; menyimpan hasil...', flush=True)
        finally:
            finish = min(time.monotonic(), end)
            sample(finish, True)
            stop.set()
            sock = live.get('socket')
            if sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            worker.join(timeout=1)
        elapsed = finish - start
        result = {'waktu_selesai': timestamp(), 'ip': args.ip, 'durasi_diminta_s': seconds,
                  'durasi_terukur_s': round(elapsed, 3), 'dihentikan_manual': interrupted,
                  'setelan_awal': settings, 'resolusi_teramati': sizes, 'frame_total': frames,
                  'fps_rata_rata': round(frames / elapsed, 3) if elapsed else 0,
                  'fps_interval_min': round(min(sample_fps), 3) if sample_fps else 0,
                  'fps_interval_max': round(max(sample_fps), 3) if sample_fps else 0,
                  'interval_csv_s': args.interval, 'jeda_terlama_s': round(max(longest_gap, finish - last_frame), 3),
                  'jpeg_rata_rata_kb': round(total_bytes / frames / 1024, 2) if frames else None,
                  'penanda_jpeg_tidak_valid': bad, 'koneksi_total': connections, 'error_total': errors}
        (folder / 'ringkasan.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
        text = (f"Durasi: {elapsed:.2f} detik{' (dihentikan manual)' if interrupted else ''}\n"
                f"Frame diterima: {frames}\nRata-rata FPS: {result['fps_rata_rata']:.3f}\n"
                f"Rentang FPS per interval: {result['fps_interval_min']:.3f} - {result['fps_interval_max']:.3f}\n"
                f"Jeda terlama: {result['jeda_terlama_s']:.3f} detik\n"
                f"Koneksi: {connections}; error stream: {errors}\n")
        (folder / 'ringkasan.txt').write_text(text)
        event('selesai', **result)
        print('\n' + text + f'CSV dan ringkasan tersimpan di:\n{folder}', flush=True)
    return 130 if interrupted else 0


if __name__ == '__main__':
    raise SystemExit(main())
