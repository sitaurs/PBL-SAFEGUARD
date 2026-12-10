#!/usr/bin/env python3
"""One controlled AP camera trial; serial metrics, ping, radio candidates and Wi-Fi recovery."""
import argparse
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import urllib.request
import serial
import camera_ap_laptop_trial as network

PORT = '/dev/serial/by-id/usb-1a86_USB_Single_Serial_5D30006850-if00'


class Diagnostics:
    def __init__(self, path):
        self.log = path.open('w')
        self.port = serial.Serial()
        self.port.port, self.port.baudrate, self.port.timeout = PORT, 115200, .2
        self.port.dtr = self.port.rts = False
        self.port.open()
        self.acks = queue.Queue()
        self.latest = None
        self.clock = None
        self.rows = []
        self.done = threading.Event()
        self.worker = threading.Thread(target=self.read, daemon=True)
        self.worker.start()

    def read(self):
        while not self.done.is_set():
            line = self.port.readline().decode(errors='replace').strip()
            if not line:
                continue
            row = {'t': time.time(), 'line': line}
            self.log.write(json.dumps(row) + '\n'); self.log.flush()
            try:
                if line.startswith('DIAG '):
                    data = json.loads(line[5:])
                    self.latest = data
                    self.rows.append({'t': row['t'], **data})
                elif line.startswith('DIAG_CLOCK '):
                    self.clock = json.loads(line[11:])
                elif line.startswith('DIAG_ACK '):
                    self.acks.put(json.loads(line[9:]))
            except (ValueError, KeyError):
                pass

    def command(self, text, timeout=20):
        self.port.write(('diag ' + text + '\n').encode()); self.port.flush()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                ack = self.acks.get(timeout=.2)
            except queue.Empty:
                continue
            if ack['cmd'] == text:
                if ack['error']:
                    raise RuntimeError(f'Camera rejected {text}: {ack}')
                return
        raise TimeoutError(f'No serial acknowledgement for {text}')

    def wait_idle(self):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            if self.latest and not self.latest['stream']:
                return
            time.sleep(.2)
        raise RuntimeError('Stream remains active; do not open another browser/phone stream')

    def close(self):
        self.done.set(); self.worker.join(timeout=1)
        self.port.close(); self.log.close()


def serial_summary(rows):
    if len(rows) < 2:
        return {'samples': len(rows)}
    a, b = rows[0], rows[-1]
    if any(y['ms'] < x['ms'] for x, y in zip(rows, rows[1:])):
        raise RuntimeError('Camera restarted during measurement')
    result = {'samples': len(rows), 'max_busy_ms': max(r['busy_ms'] for r in rows),
              'busy_capture_samples': sum(r['stage'] == 1 and r['busy_ms'] > 500 for r in rows),
              'busy_send_samples': sum(r['stage'] == 2 and r['busy_ms'] > 500 for r in rows),
              'rssi_min': min(r['rssi'] for r in rows), 'rssi_max': max(r['rssi'] for r in rows),
              'failures': b['failures'] - a['failures']}
    for key in ('cap', 'send'):
        n = b[key + '_n'] - a[key + '_n']
        result[key + '_fps'] = round(n / ((b['ms'] - a['ms']) / 1000), 3) if b['ms'] > a['ms'] else None
        result[key + '_mean_ms'] = round((b[key + '_us'] - a[key + '_us']) / n / 1000, 3) if n else None
    return result


def trial(args):
    args.outdir.mkdir(parents=True, exist_ok=False)
    events = args.outdir / 'events.jsonl'
    def event(kind, **data): network.emit(events, kind, **data)
    if network.run(['nmcli', '-g', 'GENERAL.CON-UUID', 'device', 'show', network.DEVICE]) != network.SERVER_UUID:
        raise RuntimeError('Start on Server Wi-Fi so recovery has a verified destination')
    diag = Diagnostics(args.outdir / 'serial.jsonl')
    guard_file = (args.outdir / 'watchdog-process.log').open('w')
    guard = subprocess.Popen([sys.executable, str(Path(network.__file__).resolve()), '--watchdog', '--outdir', str(args.outdir),
                              '--parent-pid', str(os.getpid()), '--watchdog-seconds', '1200'],
                             stdin=subprocess.DEVNULL, stdout=guard_file, stderr=subprocess.STDOUT, start_new_session=True)
    event('guard_armed', pid=guard.pid)
    profile = 'codex-cam2-matrix-' + str(os.getpid())
    created = False
    child = None
    results = []
    try:
        deadline = time.monotonic() + 12
        while not diag.latest and time.monotonic() < deadline: time.sleep(.2)
        if not diag.latest: raise RuntimeError('Diagnostic firmware is not responding')
        diag.wait_idle()
        network.run(['nmcli', 'connection', 'add', 'type', 'wifi', 'ifname', network.DEVICE,
                     'con-name', profile, 'ssid', network.AP_SSID, 'connection.autoconnect', 'no',
                     'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', network.AP_PASSWORD,
                     'ipv4.method', 'auto', 'ipv4.never-default', 'yes', 'ipv6.method', 'disabled'])
        created = True
        network.run(['nmcli', '--wait', '25', 'connection', 'up', profile, 'ifname', network.DEVICE], timeout=30)
        event('connected_camera_ap')

        def reachable():
            for attempt in range(4):
                try:
                    with urllib.request.urlopen('http://192.168.4.1/status', timeout=3) as response:
                        settings = json.load(response)
                    if settings['framesize'] != 10 or settings['quality'] != 10:
                        raise RuntimeError('Camera settings changed; expected VGA quality 10')
                    return
                except Exception:
                    if attempt == 3: raise
                    if attempt == 1:
                        network.run(['nmcli', '--wait', '20', 'connection', 'up', profile, 'ifname', network.DEVICE], timeout=25)
                    time.sleep(2)

        def measure(name, seconds, commands=(), stream=True, receiver_ps=None, drive=None):
            nonlocal child
            diag.wait_idle()
            for command in commands: diag.command(command)
            time.sleep(2)
            if drive is not None and (not diag.clock or diag.clock['drive']!=drive or diag.clock['xclk_hz']!=20000000):
                raise RuntimeError('Requested XCLK drive/frequency not verified: '+str(diag.clock))
            if receiver_ps is not None:
                network.run(['nmcli','connection','modify',profile,'802-11-wireless.powersave',str(receiver_ps)])
                network.run(['nmcli','--wait','25','connection','up',profile,'ifname',network.DEVICE],timeout=30)
                actual=network.run(['iw','dev',network.DEVICE,'get','power_save'])
                expected='off' if receiver_ps==2 else 'on'
                if actual != 'Power save: '+expected:
                    raise RuntimeError('Receiver power-save change not applied: '+actual)
                event('receiver_power_save',mode=expected,actual=actual)
            if stream: reachable()
            before = time.time()
            event('phase_start', name=name, seconds=seconds, commands=commands, state=diag.latest,clock=diag.clock)
            ping_file = (args.outdir / (name + '-ping.txt')).open('w')
            ping = subprocess.Popen(['ping', '-n', '-D', '-i', '0.5', '-W', '1', '-w', str(seconds), '192.168.4.1'], stdout=ping_file, stderr=subprocess.STDOUT)
            try:
                if stream:
                    with (args.outdir / (name + '-process.log')).open('w') as log:
                        child = subprocess.Popen([sys.executable, str(Path(__file__).with_name('template_fps_window.py')),
                                                  '--ip', '192.168.4.1', '--seconds', str(seconds),
                                                  '--out', str(args.outdir / (name + '-fps.jsonl'))], stdout=log, stderr=subprocess.STDOUT)
                        try: code = child.wait(timeout=seconds + 15)
                        finally:
                            if child.poll() is None: child.kill(); child.wait()
                        if code: raise RuntimeError(f'{name} stream measurement failed; see process log')
                    data = [json.loads(s) for s in (args.outdir / (name + '-fps.jsonl')).read_text().splitlines()]
                    summary = next(r for r in data if r['kind'] == 'summary')
                else:
                    time.sleep(seconds)
                    summary = {}
                after = time.time()
                rows = [r for r in diag.rows if before <= r['t'] <= after]
                result = {'name': name, 'commands': list(commands), 'clock':diag.clock,'stream': summary, 'serial': serial_summary(rows)}
                results.append(result)
                (args.outdir / 'results.json').write_text(json.dumps(results, indent=2) + '\n')
                event('phase_complete', **result)
                return result
            finally:
                if ping.poll() is None: ping.terminate()
                ping.wait(timeout=3); ping_file.close()

        reachable()
        if args.drive_boot is not None:
            measured=measure('01-boot-drive-validation',180,drive=args.drive_boot)
            event('boot_drive_result',clock=diag.clock,
                  passed=measured['stream']['fps']>=8 and measured['stream']['errors']==0 and
                         measured['stream']['longest_gap_s']<=2 and measured['stream']['bad_jpeg_markers']==0)
            diag.wait_idle()
            return
        if args.drive_ab:
            if not diag.clock: raise RuntimeError('Firmware lacks clock diagnostics')
            default=diag.clock['default_drive']
            measure('01-drive-default',60,['drive default'],drive=default)
            measure('02-drive-1',60,['drive 1'],drive=1)
            measure('03-drive-default-return',60,['drive default'],drive=default)
            measure('04-drive-0',60,['drive 0'],drive=0)
            measure('05-drive-default-return',60,['drive default'],drive=default)
            baselines=[r for r in results if 'default' in r['name']]
            lower=[r for r in results if r['clock']['drive']<default]
            candidate=max(lower,key=lambda r:(r['stream']['fps'],-r['stream']['longest_gap_s']))
            validated=measure('06-drive-validation',180,candidate['commands'],drive=candidate['clock']['drive'])
            accepted=(validated['stream']['fps']>=8 and validated['stream']['longest_gap_s']<=2 and
                      validated['stream']['errors']==0 and validated['stream']['bad_jpeg_markers']==0 and
                      validated['serial']['busy_capture_samples']==0 and
                      validated['stream']['fps']>=1.25*max(r['stream']['fps'] for r in baselines))
            event('drive_decision',candidate=candidate['clock']['drive'],validated_improvement=accepted,
                  baseline_fps=[r['stream']['fps'] for r in baselines])
            diag.wait_idle()
            if not accepted: diag.command('drive default')
            event('drive_settings_left',clock=diag.clock,volatile=True)
            return
        if args.receiver_ab:
            measure('01-receiver-ps-off',90,['reset'],receiver_ps=2)
            measure('02-receiver-ps-on',90,['reset'],receiver_ps=3)
            measure('03-receiver-ps-off-return',90,['reset'],receiver_ps=2)
            diag.wait_idle()
            event('receiver_ab_complete')
            return
        measure('01-local-capture', 20, ['local on'], stream=False)
        diag.command('local off')
        measure('02-camera-off', 15, ['cameraoff'], stream=False)
        measure('03-camera-idle', 15, ['cameraon'], stream=False)
        candidates = [
            ('04-baseline', ['reset']),
            ('05-tx13', ['reset', 'tx 52']),
            ('06-tx8', ['reset', 'tx 34']),
            ('07-bw20', ['reset', 'bw20']),
            ('08-bg-bw20', ['reset', 'bw20', 'phy bg']),
            ('09-channel1-bw20', ['reset', 'bw20', 'channel 1']),
            ('10-channel6-bw20', ['reset', 'bw20', 'channel 6']),
            ('11-baseline-return', ['reset']),
        ]
        for name, commands in candidates:
            measure(name, args.phase_seconds, commands)
        # Rank screening results, then validate the candidate twice as long.
        streams = [r for r in results if r['stream']]
        baseline = [r for r in streams if 'baseline' in r['name']]
        candidate = max(streams, key=lambda r: (r['stream']['fps'], -r['stream']['longest_gap_s']))
        validated = measure('12-validation', 120, candidate['commands'])
        accepted = (candidate not in baseline and validated['stream']['fps'] >= 8 and
                    validated['stream']['longest_gap_s'] <= 2 and validated['stream']['errors'] == 0 and
                    validated['stream']['fps'] >= 1.5 * max(r['stream']['fps'] for r in baseline))
        event('decision', candidate=candidate['name'], validated_improvement=accepted,
              note='Validation is short-term evidence, not a permanent hardware diagnosis')
        if not accepted:
            diag.wait_idle(); diag.command('reset')
        event('settings_left', state=diag.latest, volatile=True)
    except Exception as exc:
        event('trial_error', error=f'{type(exc).__name__}: {exc}')
        try:
            diag.wait_idle(); diag.command('local off'); diag.command('cameraon')
            if args.drive_ab: diag.command('drive default')
            else: diag.command('reset')
        except Exception as cleanup: event('camera_cleanup_error', error=str(cleanup))
        raise
    finally:
        if child and child.poll() is None: child.terminate(); child.wait(timeout=3)
        restored = network.restore(events)
        if created:
            try: network.run(['nmcli', 'connection', 'delete', profile])
            except Exception as exc: event('profile_cleanup_error', error=str(exc))
        online = network.internet(events) if restored else False
        if restored and online:
            (args.outdir / 'recovered.done').write_text('Server and Internet verified\n')
            event('finished_recovered')
        diag.close(); guard_file.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--outdir', type=Path, required=True)
    parser.add_argument('--phase-seconds', type=int, default=45)
    parser.add_argument('--receiver-ab',action='store_true',help='Only compare receiver power-save off/on/off, 90 seconds each')
    parser.add_argument('--drive-ab',action='store_true',help='Only compare default/1/default/0/default XCLK drive, then validate 180s')
    parser.add_argument('--drive-boot',type=int,choices=[0,1],help='Verify startup drive level for 180 seconds without changing it')
    args = parser.parse_args()
    if sum((args.receiver_ab,args.drive_ab,args.drive_boot is not None))>1: parser.error('Choose one comparison mode')
    if not 30 <= args.phase_seconds <= 60: parser.error('phase duration must be 30..60 seconds')
    args.outdir = args.outdir.resolve()
    trial(args)
