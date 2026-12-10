#!/usr/bin/env python3
"""Print what a board's status OLED shows, read over USB serial (firmware >= 1.1.0).

Opening the port resets the board, so this waits for it to boot and connect,
then sends `oled` every few seconds and prints the 8 lines plus board events.
Inverted (highlighted) OLED lines are shown in [brackets].

  python tools/oled_dump.py /dev/ttyACM0 --wait 45 --count 4 --every 5
"""
import argparse
import json
import time

import serial


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('port')
    p.add_argument('--wait', type=float, default=45, help='seconds of boot events before the first dump')
    p.add_argument('--count', type=int, default=3)
    p.add_argument('--every', type=float, default=5)
    args = p.parse_args()
    port = serial.Serial(port=None, baudrate=115200, timeout=0.1)
    port.dtr = False
    port.rts = False
    port.port = args.port
    port.open()
    start, buffer = time.monotonic(), b''
    next_dump, dumps = start + args.wait, 0
    while dumps < args.count or time.monotonic() < next_dump + 1:
        now = time.monotonic()
        if dumps < args.count and now >= next_dump:
            port.write(b'oled\n')
            next_dump, dumps = now + args.every, dumps + 1
        buffer += port.read(4096)
        while b'\n' in buffer:
            raw, buffer = buffer.split(b'\n', 1)
            line = raw.decode('utf-8', 'replace').strip()
            if not line.startswith('{'):
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            stamp = f'{time.monotonic() - start:5.1f}s'
            if message.get('event') == 'oled':
                print(f'{stamp} OLED (present={message.get("present")}):', flush=True)
                for text in message.get('lines', []):
                    print(f'        |{text:<23}|', flush=True)
            elif message.get('event') not in ('settings',):
                print(stamp, json.dumps(message, ensure_ascii=False), flush=True)
        if dumps >= args.count and time.monotonic() > next_dump - args.every + 1:
            break


if __name__ == '__main__':
    main()
