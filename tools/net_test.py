#!/usr/bin/env python3
"""Measure an ESP32-S3-CAM's Wi-Fi upload speed inside the local network.

The board (firmware >= 1.0.2) listens on TCP port 5001. This script asks it
for N kilobytes and times how fast they arrive. No internet path and no TLS
are involved, so the result is the board's own Wi-Fi link.

  python tools/net_test.py 192.168.133.62 --kb 512
"""
import argparse
import socket
import time


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('ip')
    p.add_argument('--kb', type=int, default=512)
    p.add_argument('--port', type=int, default=5001)
    args = p.parse_args()
    started = time.monotonic()
    sock = socket.create_connection((args.ip, args.port), timeout=10)
    connected = time.monotonic()
    sock.settimeout(30)
    sock.sendall(f'{args.kb}\n'.encode())
    received, first = 0, None
    while True:
        block = sock.recv(65536)
        if not block:
            break
        if first is None:
            first = time.monotonic()
        received += len(block)
    end = time.monotonic()
    sock.close()
    span = end - (first or end)
    rate = received / span / 1024 if span > 0 else 0
    print(f'{args.ip}: connect {1000 * (connected - started):.0f} ms, received {received / 1024:.0f} KB in '
          f'{end - connected:.2f} s, {rate:.0f} KB/s ({rate * 8 / 1024:.2f} Mbit/s)')


if __name__ == '__main__':
    main()
