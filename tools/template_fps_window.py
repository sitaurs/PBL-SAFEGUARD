#!/usr/bin/env python3
"""Measure a fixed wall-clock window, counting stream stalls and reconnect time."""
import argparse
import http.client
import json
import pathlib
import queue
import socket
import threading
import time
import urllib.request


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 255:
            i += 1
            continue
        marker = data[i + 1]
        length = int.from_bytes(data[i + 2:i + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')
        if length < 2:
            break
        i += 2 + length
    return 0, 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--ip', required=True)
    ap.add_argument('--seconds', type=int, default=300)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    path = pathlib.Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    events = queue.Queue()
    stop = threading.Event()
    live = {}

    def reader():
        while not stop.is_set():
            conn = http.client.HTTPConnection(args.ip, 81, timeout=8)
            live['conn'] = conn
            try:
                conn.request('GET', '/stream')
                response = conn.getresponse()
                if response.status != 200:
                    raise RuntimeError(f'HTTP {response.status}')
                live['socket'] = conn.sock or response.fp.raw._sock
                events.put(('connected', {}))
                while not stop.is_set():
                    line = response.readline()
                    if not line:
                        raise EOFError('stream ended')
                    if not line.lower().startswith(b'content-length:'):
                        continue
                    size = int(line.split(b':', 1)[1])
                    while True:
                        line = response.readline()
                        if not line:
                            raise EOFError('incomplete header')
                        if not line.strip():
                            break
                    data = response.read(size)
                    if len(data) != size:
                        raise EOFError('incomplete JPEG')
                    valid = data.startswith(b'\xff\xd8') and b'\xff\xd9' in data[-32:]
                    if valid and not live.get('jpeg_saved'):
                        path.with_suffix('.jpg').write_bytes(data)
                        live['jpeg_saved'] = True
                    events.put(('frame', {'at': time.monotonic(), 'size': size,
                                          'valid': valid, 'dimensions': jpeg_size(data)}))
            except Exception as exc:
                if not stop.is_set():
                    events.put(('error', {'error': f'{type(exc).__name__}: {exc}'}))
            finally:
                conn.close()
            stop.wait(1)

    with path.open('w') as log:
        def emit(kind, **data):
            line = json.dumps({'t': time.time(), 'kind': kind, **data})
            print(line, flush=True)
            log.write(line + '\n')
            log.flush()

        with urllib.request.urlopen(f'http://{args.ip}/status', timeout=8) as response:
            status = json.load(response)
        emit('settings', data={k: status.get(k) for k in ('framesize', 'quality', 'xclk', 'pixformat')})
        start = last_sample = last_frame = time.monotonic()
        end = start + args.seconds
        next_sample = start + 10
        frames = total = bad = window_frames = window_bytes = connections = errors = 0
        longest_gap = window_gap = 0.0
        dimensions = None
        worker = threading.Thread(target=reader, daemon=True)
        worker.start()
        emit('start', seconds=args.seconds)
        try:
            while time.monotonic() < end:
                timeout = max(0.001, min(.2, end - time.monotonic(), next_sample - time.monotonic()))
                try:
                    kind, data = events.get(timeout=timeout)
                    if kind == 'frame' and data['at'] <= end:
                        gap = data['at'] - last_frame
                        last_frame = data['at']
                        longest_gap = max(longest_gap, gap)
                        window_gap = max(window_gap, gap)
                        frames += 1
                        window_frames += 1
                        total += data['size']
                        window_bytes += data['size']
                        bad += not data['valid']
                        if data['dimensions'] != dimensions:
                            dimensions = data['dimensions']
                            emit('dimensions', width=dimensions[0], height=dimensions[1])
                    elif kind == 'connected':
                        connections += 1
                        emit('connected', connections=connections)
                    elif kind == 'error':
                        errors += 1
                        emit('error', **data)
                except queue.Empty:
                    pass
                now = min(time.monotonic(), end)
                if now >= next_sample:
                    emit('sample', elapsed=round(now - start, 2),
                         fps=round(window_frames / (now - last_sample), 3),
                         frames=frames, mean_kb=round(window_bytes / window_frames / 1024, 2) if window_frames else None,
                         max_gap_s=round(max(window_gap, now - last_frame), 3),
                         bad_jpeg_markers=bad, connections=connections, errors=errors)
                    last_sample = now
                    window_frames = window_bytes = 0
                    window_gap = 0.0
                    next_sample += 10
            emit('summary', elapsed_s=args.seconds, frames=frames,
                 fps=round(frames / args.seconds, 3), mean_kb=round(total / frames / 1024, 2) if frames else None,
                 longest_gap_s=round(max(longest_gap, end - last_frame), 3),
                 bad_jpeg_markers=bad, connections=connections, errors=errors)
        finally:
            stop.set()
            sock = live.get('socket')
            if sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            worker.join(timeout=1)


if __name__ == '__main__':
    main()
