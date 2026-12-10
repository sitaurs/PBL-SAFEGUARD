#!/usr/bin/env python3
"""Configure an ESP32-S3-CAM over USB serial; settings are kept in the board's NVS.

  python tools/esp_config.py /dev/ttyACM0 --id cam-1 --ssid "Nama WiFi" --password "rahasia"
  python tools/esp_config.py /dev/ttyACM0 --show --watch 20

Server URL and camera token default to deploy/public_url.txt and
deploy/secrets.env, so after the first deploy only Wi-Fi and the id are needed.
Secrets are never printed.
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from pathlib import Path

import serial

ROOT = Path(__file__).resolve().parents[1]


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            key, _, value = line.partition('=')
            if key.strip():
                values[key.strip()] = value.strip()
    return values


def node_secret():
    """NODE_SECRET from deploy/secrets.env; created (64 hex) on first use."""
    path = ROOT / 'deploy' / 'secrets.env'
    value = read_env(path).get('NODE_SECRET')
    if value:
        return value
    value = secrets.token_hex(32)
    old = path.read_text() if path.exists() else ''
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a') as f:
        f.write(('' if not old or old.endswith('\n') else '\n') + f'NODE_SECRET={value}\n')
    os.chmod(path, 0o600)
    print(f'created NODE_SECRET in {path} (copy it to /opt/relay/relay.env on the STB)', flush=True)
    return value


def node_token(secret, mac):
    """Per-node token = hex HMAC-SHA256(NODE_SECRET, MAC as AA:BB:CC:DD:EE:FF)."""
    return hmac.new(secret.encode(), mac.strip().upper().encode(), hashlib.sha256).hexdigest()


def default_url():
    path = ROOT / 'deploy' / 'public_url.txt'
    if not path.exists():
        return None
    return path.read_text().strip().replace('https://', 'wss://', 1).rstrip('/') + '/ws/camera'


def read_events(port, seconds, until=None):
    events, end, buffer = [], time.monotonic() + seconds, b''
    while time.monotonic() < end:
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
            events.append(message)
            if until and until(message):
                return events
    return events


def show(message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('port')
    parser.add_argument('--id')
    parser.add_argument('--ssid', action='append', default=[],
                        help='repeatable; the first one gets the highest priority')
    parser.add_argument('--password', action='append', default=[],
                        help='one per --ssid, same order ("" for an open network)')
    parser.add_argument('--url', help='default: deploy/public_url.txt + /ws/camera')
    parser.add_argument('--token', help='default: per-node HMAC token from NODE_SECRET')
    parser.add_argument('--legacy-token', action='store_true',
                        help='use the shared CAMERA_TOKEN instead of the per-node token')
    parser.add_argument('--no-server', action='store_true', help='do not set url/token')
    parser.add_argument('--show', action='store_true', help='only print the stored settings')
    parser.add_argument('--watch', type=float, default=15, help='seconds to print events after a reboot')
    args = parser.parse_args()

    port = serial.Serial(port=None, baudrate=115200, timeout=0.1)
    port.dtr = False  # keep the auto-reset circuit idle while opening
    port.rts = False
    port.port = args.port
    port.open()
    read_events(port, 1.5)  # let a reset (if the port open caused one) finish
    port.write(b'show\n')
    settings = next((m for m in read_events(port, 3, lambda m: m.get('event') == 'settings')
                     if m.get('event') == 'settings'), None)
    if not settings:
        sys.exit(f'{args.port}: no answer to "show"; is the stream firmware flashed?')
    show(settings)
    if args.show:
        if args.watch:
            port.write(b'status\n')
            for message in read_events(port, args.watch):
                show(message)
        return

    if len(args.password) > len(args.ssid):
        sys.exit('more --password than --ssid')
    changes = []
    if args.id:
        changes.append(('id', args.id))
    # "set ssid" puts a network in front, so add the lowest priority first
    nets = list(zip(args.ssid, args.password + [''] * (len(args.ssid) - len(args.password))))
    for ssid, password in reversed(nets):
        changes += [('ssid', ssid), ('pass', password)]
    if not args.no_server:
        url = args.url or default_url()
        if args.token:
            token = args.token
        elif args.legacy_token:
            token = read_env(ROOT / 'deploy' / 'secrets.env').get('CAMERA_TOKEN')
        else:
            mac = settings.get('mac', '')
            if not mac or mac.strip('0:') == '':
                sys.exit(f'{args.port}: board reported no MAC; cannot derive the node token')
            token = node_token(node_secret(), mac)
        if url:
            changes.append(('url', url))
        if token:
            changes.append(('token', token))
    for key, value in changes:
        port.write(f'set {key} {value}\n'.encode())
        saved = read_events(port, 3, lambda m: m.get('event') in ('saved', 'error'))
        if not saved or saved[-1].get('event') != 'saved':
            sys.exit(f'{args.port}: failed to save {key}: {saved}')
        print(f'saved {key}' + ('' if key in ('pass', 'token') else f' = {value}'), flush=True)
    if not changes:
        print('nothing to change', flush=True)
        return
    port.write(b'reboot\n')
    print(f'rebooted; events for {args.watch:g} s:', flush=True)
    for message in read_events(port, args.watch):
        show(message)


if __name__ == '__main__':
    main()
