#!/usr/bin/env python3
"""Flash firmware/ over Wi-Fi (ArduinoOTA) to one node.

  python tools/node_ota.py 192.168.2.104 D8:85:AC:D6:FA:A8

The OTA password is the node token (HMAC of NODE_SECRET in deploy/secrets.env
and the MAC); it is passed through the environment and never printed.
After the upload the node boots the new image as "pending": it confirms it
once it reaches the gateway (welcome) and otherwise rolls back after 120 s.
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from esp_config import ROOT, node_token, read_env  # noqa: E402

PIO = Path.home() / '.platformio' / 'penv' / 'bin' / 'pio'
PY = Path.home() / '.platformio' / 'penv' / 'bin' / 'python'
ESPOTA = Path.home() / '.platformio' / 'packages' / 'framework-arduinoespressif32' / 'tools' / 'espota.py'


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('ip')
    parser.add_argument('mac')
    args = parser.parse_args()
    secret = read_env(ROOT / 'deploy' / 'secrets.env').get('NODE_SECRET')
    if not secret:
        sys.exit('NODE_SECRET missing in deploy/secrets.env (run esp_config.py once)')
    build = subprocess.run([str(PIO), 'run', '-d', str(ROOT / 'firmware'), '-e', 'esp32s3cam'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if build.returncode:
        print(build.stdout[-3000:])
        sys.exit('build failed')
    image = ROOT / 'firmware' / '.pio' / 'build' / 'esp32s3cam' / 'firmware.bin'
    token = node_token(secret, args.mac)
    print(f'uploading {image.stat().st_size} bytes to {args.ip}', flush=True)
    result = subprocess.run([str(PY), str(ESPOTA), '-i', args.ip, '-p', '3232', '-a', token, '-f', str(image), '-r'],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(result.stdout.replace(token, '***')[-1500:])
    sys.exit(result.returncode)


if __name__ == '__main__':
    main()
