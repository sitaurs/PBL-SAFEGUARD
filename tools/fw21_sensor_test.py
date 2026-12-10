#!/usr/bin/env python3
"""Firmware 2.1 check through SGSM: per-camera sensor settings reach the camera sensor, then are removed.

  python3 tools/fw21_sensor_test.py           (laptop on the STB LAN, kiro account from deploy/secrets.env)
"""
import json
import ssl
import time
import urllib.request
import http.cookiejar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PASS = [l.split('=', 1)[1].strip() for l in open(ROOT / 'deploy' / 'secrets.env') if l.startswith('SGSM_KIRO_PASS=')][0]
BASE = 'https://192.168.2.105:8443'
ctx = ssl.create_default_context()
ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx),
                                 urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(path, body=None, csrf=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', **({'X-CSRF': csrf} if csrf else {})})
    with op.open(req) as r:
        return json.load(r)


me = call('/api/login', {'user': 'kiro', 'password': PASS})
csrf = me['csrf']


def applied():
    return {c['id']: c.get('applied') or {} for c in call('/api/pipeline')['cameras']}


def wait_for(cam, check, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        a = applied().get(cam, {})
        if check(a):
            return a
        time.sleep(3)
    return applied().get(cam, {})


TESTS = [  # camera, settings, what the sensor must report
    ('cam-3', {'sensor.ae_level': -4, 'sensor.banding': '60'},
     lambda a: a.get('ae_level') == -2 and a.get('banding') == '60' and 'dibatasi' in (a.get('note') or '')),
    ('cam-1', {'sensor.ae_level': 3, 'sensor.gainceiling': '4x', 'sensor.banding': 'auto'},
     lambda a: a.get('ae_level') == 3 and a.get('gainceiling_raw') == 64 and a.get('banding') == 'auto'),
]
ok = True
for cam, values, check in TESTS:
    t0 = time.time()
    call('/api/pipeline', {'scope': cam, 'set': values, 'unset': []}, csrf)
    a = wait_for(cam, check)
    good = check(a)
    ok &= good
    print(f"{'PASS' if good else 'FAIL'} {cam} {values} -> sensor {a} ({time.time() - t0:.0f} s)", flush=True)
for cam, values, _ in TESTS:  # back to the global values (50 Hz, 0, default gain)
    call('/api/pipeline', {'scope': cam, 'set': {}, 'unset': list(values)}, csrf)
for cam, _, _ in TESTS:
    a = wait_for(cam, lambda a: a.get('ae_level') == 0 and a.get('banding') == '50')
    good = a.get('ae_level') == 0 and a.get('banding') == '50'
    ok &= good
    print(f"{'PASS' if good else 'FAIL'} {cam} back to global -> sensor {a}", flush=True)
print('RESULT', 'ALL PASS' if ok else 'FAIL')
