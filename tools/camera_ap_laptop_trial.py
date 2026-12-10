#!/usr/bin/env python3
"""Offline-capable camera AP trial with independent Wi-Fi recovery watchdog."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request

DEVICE = 'wlp0s20f3'
SERVER_UUID = '5fb42f94-7e6a-435a-a96f-d76d1be39198'
AP_SSID = 'CAM2-TEST'
AP_PASSWORD = 'cam2-test-2026'


def run(command, timeout=30):
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def emit(path, kind, **data):
    row = {'t': time.time(), 'kind': kind, **data}
    with path.open('a') as out:
        out.write(json.dumps(row) + '\n')
    print(json.dumps(row), flush=True)


def restore(events):
    for attempt in range(3):
        try:
            output = run(['nmcli', '--wait', '20', 'connection', 'up', 'uuid', SERVER_UUID, 'ifname', DEVICE], timeout=25)
            active = run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', DEVICE])
            if active != SERVER_UUID:
                raise RuntimeError('Server connection UUID does not match')
            emit(events, 'server_restored', attempt=attempt + 1, output=output)
            return True
        except Exception as exc:
            emit(events, 'restore_error', attempt=attempt + 1, error=str(exc))
            time.sleep(2)
    return False


def internet(events):
    for attempt in range(3):
        try:
            with urllib.request.urlopen('https://example.com/', timeout=8) as response:
                status = response.status
                response.read(64)
            emit(events, 'internet_verified', status=status)
            return True
        except Exception as exc:
            emit(events, 'internet_probe_error', attempt=attempt + 1, error=str(exc))
            time.sleep(2)
    return False


def watchdog(args):
    events = args.outdir / 'watchdog.jsonl'
    deadline = time.monotonic() + args.watchdog_seconds
    while time.monotonic() < deadline:
        if (args.outdir / 'recovered.done').exists():
            emit(events, 'watchdog_disarmed')
            return
        try:
            os.kill(args.parent_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(1)
    emit(events, 'watchdog_recovering')
    if restore(events) and internet(events):
        (args.outdir / 'watchdog-recovered.done').write_text('Server and Internet verified\n')


def trial(args):
    args.outdir.mkdir(parents=True, exist_ok=False)
    events = args.outdir / 'network-events.jsonl'
    active = run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', DEVICE])
    if active != SERVER_UUID:
        raise RuntimeError('Laptop must start on the saved Server network')
    if args.seconds < 180:
        raise ValueError('This trial must run for at least 180 seconds')
    internet(events)
    (args.outdir / 'network-before.txt').write_text(run(['ip', '-brief', 'address']) + '\n' + run(['ip', 'route']) + '\n')
    profile = 'codex-cam2-laptop-' + str(os.getpid())
    guard_log = (args.outdir / 'watchdog-process.log').open('w')
    guard = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--watchdog',
                              '--outdir', str(args.outdir), '--parent-pid', str(os.getpid()),
                              '--watchdog-seconds', '270'], stdin=subprocess.DEVNULL,
                             stdout=guard_log, stderr=subprocess.STDOUT, start_new_session=True)
    emit(events, 'recovery_armed', watchdog_pid=guard.pid, max_wait_s=270, parent_pid=os.getpid())
    # Let the launcher return before the single Wi-Fi link changes networks.
    time.sleep(5)
    created = False
    child = None
    try:
        run(['nmcli', 'connection', 'add', 'type', 'wifi', 'ifname', DEVICE,
             'con-name', profile, 'ssid', AP_SSID, 'connection.autoconnect', 'no',
             'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', AP_PASSWORD,
             'ipv4.method', 'auto', 'ipv4.never-default', 'yes', 'ipv6.method', 'disabled'])
        created = True
        emit(events, 'connecting_camera_ap', ssid=AP_SSID)
        run(['nmcli', '--wait', '25', 'connection', 'up', profile, 'ifname', DEVICE], timeout=30)
        emit(events, 'camera_ap_connected', device=DEVICE,
             address=run(['ip', '-brief', 'address', 'show', DEVICE]))
        with urllib.request.urlopen('http://192.168.4.1/status', timeout=8) as response:
            status = json.load(response)
        emit(events, 'camera_http_verified', settings={k: status.get(k) for k in ('framesize', 'quality', 'xclk', 'pixformat')})
        measurement_log = (args.outdir / 'measurement-process.log').open('w')
        command = [sys.executable, str(Path(__file__).resolve().with_name('template_fps_window.py')),
                   '--ip', '192.168.4.1', '--seconds', str(args.seconds),
                   '--out', str(args.outdir / 'fps.jsonl')]
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=measurement_log, stderr=subprocess.STDOUT)
        emit(events, 'measurement_started', pid=child.pid, seconds=args.seconds)
        try:
            code = child.wait(timeout=args.seconds + 20)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=3)
            measurement_log.close()
        if code:
            raise RuntimeError(f'measurement exited {code}; see measurement-process.log')
        rows = [json.loads(line) for line in (args.outdir / 'fps.jsonl').read_text().splitlines()]
        summary = next(row for row in rows if row['kind'] == 'summary')
        emit(events, 'measurement_complete', summary=summary)
    except Exception as exc:
        emit(events, 'trial_error', error=f'{type(exc).__name__}: {exc}')
    finally:
        if child and child.poll() is None:
            child.terminate()
        restored = restore(events)
        if created:
            try:
                run(['nmcli', 'connection', 'delete', profile])
                emit(events, 'temporary_profile_deleted')
            except Exception as exc:
                emit(events, 'cleanup_error', error=str(exc))
        online = internet(events) if restored else False
        if restored and online:
            (args.outdir / 'recovered.done').write_text('Server connection and Internet verified\n')
            emit(events, 'finished_recovered')
        else:
            emit(events, 'recovery_still_needed_watchdog_remains_armed')
        guard_log.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--outdir', type=Path, required=True)
    ap.add_argument('--seconds', type=int, default=180)
    ap.add_argument('--watchdog', action='store_true')
    ap.add_argument('--watchdog-seconds', type=int, default=270)
    ap.add_argument('--parent-pid', type=int)
    args = ap.parse_args()
    args.outdir = args.outdir.resolve()
    if args.watchdog:
        watchdog(args)
    else:
        trial(args)


if __name__ == '__main__':
    main()
