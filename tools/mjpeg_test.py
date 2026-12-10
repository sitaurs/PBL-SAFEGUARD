#!/usr/bin/env python3
"""Measure fps and throughput of an ESP32 CameraWebServer MJPEG stream.

  python3 tools/mjpeg_test.py http://192.168.135.99:81/stream --seconds 20
"""
import argparse
import socket
import time
from urllib.parse import urlparse

BOUNDARY = b'123456789000000000000987654321'


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')
        i += 2 + length
    return 0, 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument('url')
    p.add_argument('--seconds', type=float, default=20)
    args = p.parse_args()
    u = urlparse(args.url)
    sock = socket.create_connection((u.hostname, u.port or 80), timeout=10)
    sock.sendall(f'GET {u.path or "/"} HTTP/1.1\r\nHost: {u.hostname}\r\nConnection: close\r\n\r\n'.encode())
    buf, total, frames, sizes, first = b'', 0, 0, [], None
    per_sec, end = {}, time.monotonic() + args.seconds
    size_wh = None
    while time.monotonic() < end:
        try:
            block = sock.recv(65536)
        except socket.timeout:
            break
        if not block:
            break
        now = time.monotonic()
        if first is None:
            first = now
        total += len(block)
        buf += block
        while True:
            start = buf.find(b'\xff\xd8')
            stop = buf.find(b'\xff\xd9', start + 2) if start >= 0 else -1
            if start < 0 or stop < 0:
                break
            jpeg = buf[start:stop + 2]
            buf = buf[stop + 2:]
            frames += 1
            sizes.append(len(jpeg))
            if size_wh is None:
                size_wh = jpeg_size(jpeg)
            sec = int(now - first)
            per_sec[sec] = per_sec.get(sec, 0) + 1
    sock.close()
    span = (time.monotonic() - first) if first else 0
    avg_kb = sum(sizes) / len(sizes) / 1024 if sizes else 0
    print(f'{args.url}: {frames} frames in {span:.1f} s = {frames / span if span else 0:.1f} fps, '
          f'{total / span / 1024 if span else 0:.0f} KB/s, avg frame {avg_kb:.1f} KB, size {size_wh}')
    print('fps per second:', [per_sec.get(s, 0) for s in range(int(span))])


if __name__ == '__main__':
    main()
