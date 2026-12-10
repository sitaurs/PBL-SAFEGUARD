#!/usr/bin/env python3
"""Collect serial + STB evidence, optionally isolate active-camera interference.

Run with the PlatformIO Python (pyserial). USB control lines stay idle. The
temporary pause/camera-off modes auto-expire in firmware and are restored in
finally. Output contains no provisioning tokens or Wi-Fi passwords.
"""
import argparse
import json
import pathlib
import queue
import shlex
import subprocess
import threading
import time

import serial


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--port', default='/dev/ttyACM0')
    ap.add_argument('--stb', default='root@192.168.2.102')
    ap.add_argument('--ssh-host-key-alias', help='Known SSH host name if the STB DHCP address changed')
    ap.add_argument('--camera', default='cam-2')
    ap.add_argument('--seconds', type=int, default=30)
    ap.add_argument('--isolate', action='store_true')
    ap.add_argument('--experiment', choices=['clock', 'radio', 'network', 'phy', 'xclk', 'bench', 'buffers', 'neighbor'])
    ap.add_argument('--neighbor-port', help='Verified other board serial port for the neighbor experiment')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    if args.experiment == 'neighbor' and (not args.neighbor_port or args.neighbor_port == args.port):
        ap.error('neighbor experiment requires a different, verified --neighbor-port')
    path = pathlib.Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    log = path.open('w')
    events = queue.Queue()
    stop = threading.Event()
    port = serial.Serial(port=None, baudrate=115200, timeout=.1)
    port.dtr = False
    port.rts = False
    port.port = args.port
    port.open()

    def emit(kind, data, phase):
        row = {'t': time.time(), 'phase': phase, 'kind': kind, 'data': data}
        log.write(json.dumps(row, ensure_ascii=False) + '\n')
        log.flush()
        if kind != 'serial' or data.get('event') in ('diag', 'boot', 'stream_stats', 'gateway_disconnected'):
            print(json.dumps(row, ensure_ascii=False), flush=True)

    def reader():
        buf = b''
        while not stop.is_set():
            try:
                buf += port.read(4096)
            except serial.SerialException:
                return
            while b'\n' in buf:
                raw, buf = buf.split(b'\n', 1)
                try:
                    d = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(d, dict):
                    continue
                if d.get('event') not in ('boot', 'status', 'settings', 'stream_stats', 'diag', 'bench', 'error', 'camera_ready',
                        'camera_error', 'camera_reinit', 'gateway_connected', 'gateway_disconnected',
                        'wifi_connected', 'config', 'alarm', 'alarm_end', 'button'):
                    continue
                if d.get('event') == 'settings':
                    d = {k: d[k] for k in ('event', 'id', 'mac', 'fw', 'board') if k in d}
                events.put(d)
            if len(buf) > 65536:
                buf = b''

    threading.Thread(target=reader, daemon=True).start()

    def remote(command):
        ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4',
               '-o', 'ControlPath=/tmp/ssh-stb-%C']
        if args.ssh_host_key_alias:
            ssh += ['-o', 'HostKeyAlias=' + args.ssh_host_key_alias]
        return subprocess.check_output(ssh + [args.stb, command], timeout=15, text=True)

    stats_code = ('import json,urllib.request; s=json.load(urllib.request.urlopen('
        '"http://127.0.0.1:8081/stats",timeout=3)); '
        'print(json.dumps([{k:c.get(k) for k in '
        '["id","fps","esp_fps","send_ms","rssi","esp_kb","quality","frames",'
        '"up_s","node_up_s","rx_age_s","target_fps","cam_errors","send_errors","reason"]}'
        ' for c in s.get("cameras",[])]))')

    phases = [('normal', 'diag resume')]
    if args.isolate:
        phases += [('stream_paused_camera_active', 'diag pause'),
                   ('camera_and_clock_off', 'diag camera off'), ('normal_restored', 'diag resume')]
    if args.experiment == 'clock':
        phases = [('clock_normal', 'diag gate off'), ('clock_gated', 'diag gate on'),
                  ('clock_normal_again', 'diag gate off'), ('clock_gated_again', 'diag gate on')]
    if args.experiment == 'radio':
        phases = [('tx_default', 'diag tx 78'), ('tx_13dbm', 'diag tx 52'),
                  ('tx_default_again', 'diag tx 78'), ('tx_13dbm_again', 'diag tx 52')]
    if args.experiment == 'network':
        phases = [('router', 'diag wifi Server'), ('stb_ap', 'diag wifi STB-CAM'),
                  ('router_again', 'diag wifi Server'), ('stb_ap_again', 'diag wifi STB-CAM')]
    if args.experiment == 'phy':
        phases = [('phy_bgn', 'diag phy bgn'), ('phy_bg', 'diag phy bg'),
                  ('phy_bgn_again', 'diag phy bgn'), ('phy_bg_again', 'diag phy bg')]
    if args.experiment == 'xclk':
        phases = [('xclk20', 'diag xclk 20'), ('xclk16', 'diag xclk 16'),
                  ('xclk20_again', 'diag xclk 20'), ('xclk10', 'diag xclk 10')]
    if args.experiment == 'bench':
        phases = [('bench_camera_active', 'diag pause'), ('bench_camera_off', 'diag camera off'),
                  ('bench_camera_active_again', 'diag resume'), ('bench_camera_off_again', 'diag camera off')]
    if args.experiment == 'buffers':
        phases = [('buffer1', 'diag buffers 1'), ('buffer2', 'diag buffers 2'),
                  ('buffer1_again', 'diag buffers 1'), ('buffer2_again', 'diag buffers 2')]
    if args.experiment == 'neighbor':
        phases = [('neighbor_active', 'neighbor on'), ('neighbor_bootloader', 'neighbor off'),
                  ('neighbor_active_again', 'neighbor on')]

    def neighbor(active):
        esptool = pathlib.Path.home() / '.platformio/packages/tool-esptool/esptool'
        result = subprocess.run([str(esptool), '--chip', 'esp32s3', '--port', args.neighbor_port,
                                 '--after', 'hard-reset' if active else 'no-reset-stub', 'chip-id'],
                                capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError('neighbor boot control failed: ' + result.stdout[-500:])
        return 'neighbor application resumed' if active else 'neighbor left in flasher stub; no flash written'
    try:
        port.write(b'show\n')
        time.sleep(2)
        for phase, command in phases:
            emit('command', command, phase)
            if command.startswith('neighbor '):
                emit('neighbor', neighbor(command == 'neighbor on'), phase)
            else:
                port.write((command + '\n').encode())
            deadline, next_stats = time.monotonic() + args.seconds, time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    emit('serial', events.get(timeout=.2), phase)
                except queue.Empty:
                    pass
                if time.monotonic() >= next_stats:
                    try:
                        emit('stb', json.loads(remote('python3 -c ' + shlex.quote(stats_code))), phase)
                    except Exception as exc:
                        emit('error', str(exc), phase)
                    next_stats = time.monotonic() + 5
            # Fixed-size low-rate ping sample, separate from the stream counters.
            try:
                peers_code = ('import json,urllib.request;s=json.load(urllib.request.urlopen('
                    '"http://127.0.0.1:8081/stats",timeout=3));print(next(c["node_ip"] '
                    'for c in s["cameras"] if c["id"]==' + repr(args.camera) + '))')
                ip = remote('python3 -c ' + shlex.quote(peers_code)).strip()
                emit('ping', remote('ping -n -q -c 12 -i 0.3 -W 1 ' + shlex.quote(ip)), phase)
            except Exception as exc:
                emit('error', str(exc), phase)
            if args.experiment == 'bench':
                port.write(b'diag pause\n')
                time.sleep(.5)
                port.write(('diag bench ' + args.stb.split('@')[-1] + '\n').encode())
                end_bench = time.monotonic() + 13
                while time.monotonic() < end_bench:
                    try:
                        ev = events.get(timeout=.2)
                        emit('serial', ev, phase)
                        if ev.get('event') in ('bench', 'error'):
                            break
                    except queue.Empty:
                        pass
    finally:
        port.write(b'diag resume\n')
        if args.experiment == 'clock':
            port.write(b'diag gate off\n')
        if args.experiment == 'radio':
            port.write(b'diag tx 78\n')
        if args.experiment == 'network':
            port.write(b'diag wifi Server\n')
        if args.experiment == 'phy':
            port.write(b'diag phy bgn\n')
        if args.experiment == 'xclk':
            port.write(b'diag xclk 20\n')
        if args.experiment == 'buffers':
            port.write(b'diag buffers 2\n')
        if args.experiment == 'neighbor':
            try:
                emit('neighbor', neighbor(True), 'restored')
            except Exception as exc:
                emit('error', str(exc), 'restored')
        time.sleep(.3)
        stop.set()
        port.close()
        log.close()


if __name__ == '__main__':
    main()
