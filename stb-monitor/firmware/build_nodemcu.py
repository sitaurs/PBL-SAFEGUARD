#!/usr/bin/env python3
"""Build the ESP8266 monitor; upload only when --upload-port is supplied."""
import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


def main():
    project = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upload-port', help='Flash NodeMCU on this explicit USB port')
    parser.add_argument('--secrets', type=Path, default=project.parents[1] / 'deploy' / 'secrets.env')
    args = parser.parse_args()
    password = os.environ.get('STB_AP_PASS', '')
    if not password and args.secrets.is_file():
        for line in args.secrets.read_text().splitlines():
            if line.strip().startswith('STB_AP_PASS='):
                values = shlex.split(line.strip().partition('=')[2], comments=True)
                if len(values) == 1:
                    password = values[0]
                break
    if not 8 <= len(password) <= 63 or any(c.isspace() or c in '\\"\'' for c in password):
        parser.error('STB_AP_PASS harus 8–63 karakter tanpa spasi atau tanda kutip/backslash; '
                     'atur lewat environment atau deploy/secrets.env.')
    pio = shutil.which('pio') or str(Path.home() / '.platformio' / 'penv' / 'bin' / 'pio')
    if not Path(pio).is_file():
        parser.error('PlatformIO belum terpasang: perintah pio tidak ditemukan.')
    command = [pio, 'run', '-d', str(project), '-e', 'stbmon8266']
    if args.upload_port:
        command += ['-t', 'upload', '--upload-port', args.upload_port]
    environment = dict(os.environ, STB_AP_PASS=password)
    os.umask(0o077)
    # Filter tool output so build diagnostics cannot print the Wi-Fi credential.
    process = subprocess.Popen(command, env=environment, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
    for line in process.stdout:
        print(line.replace(password, '[redacted]'), end='', flush=True)
    result = process.wait()
    for name in ('firmware.bin', 'firmware.elf'):
        output = project / '.pio' / 'build' / 'stbmon8266' / name
        if output.exists():
            output.chmod(0o600)
    if result == 0:
        print('\nFirmware:', project / '.pio' / 'build' / 'stbmon8266' / 'firmware.bin')
        print('Upload selesai.' if args.upload_port else 'Build selesai; belum di-flash ke board.')
    return result


if __name__ == '__main__':
    sys.exit(main())
