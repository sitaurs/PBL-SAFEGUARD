#!/usr/bin/env python3
"""End-to-end check through the public sandbox URL, without real boards.

Starts simulated cameras (tools/fake_camera.py; the last one with a slow
uplink), logs into the viewer with Chrome, saves screenshots, switches the
first camera to manual 3 fps, and records /api/status. Results go to
results/e2e-<time>.json and results/e2e-*.png.

  uv run --no-project --with aiohttp --with playwright python tools/e2e_test.py
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def read_env(path):
    return dict(line.split('=', 1) for line in path.read_text().splitlines() if '=' in line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cameras', type=int, default=3)
    parser.add_argument('--duration', type=float, default=100)
    parser.add_argument('--slow-kbps', type=float, default=1500, help='uplink of the last simulated camera')
    args = parser.parse_args()
    base = (ROOT / 'deploy' / 'public_url.txt').read_text().strip().rstrip('/')
    secrets = read_env(ROOT / 'deploy' / 'secrets.env')
    stamp = time.strftime('%Y%m%d-%H%M%S')
    ws_url = base.replace('https://', 'wss://', 1) + '/ws/camera'
    cams = [f'sim-{i + 1}' for i in range(args.cameras)]
    procs, logs = [], []
    for i, cam in enumerate(cams):
        log = open(ROOT / 'results' / f'e2e-{stamp}-{cam}.log', 'w')
        command = [sys.executable, str(ROOT / 'tools' / 'fake_camera.py'), '--url', ws_url, '--token',
                   secrets['CAMERA_TOKEN'], '--id', cam, '--duration', str(args.duration), '--verbose']
        if i == args.cameras - 1 and args.slow_kbps:
            command += ['--uplink-kbps', str(args.slow_kbps)]
        procs.append(subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT))
        logs.append(log)
    report = {'base': base, 'cameras': cams, 'slow_camera': cams[-1], 'slow_kbps': args.slow_kbps, 'samples': []}
    started = time.monotonic()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path='/usr/bin/google-chrome', headless=True,
                                        args=['--no-proxy-server'])
            page = browser.new_page(viewport={'width': 1400, 'height': 1000})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(base + '/', wait_until='load', timeout=30000)
            page.fill('#password', secrets['VIEW_PASSWORD'])
            page.click('button[type=submit]')
            page.wait_for_selector('#link.on', timeout=30000)
            page.wait_for_function('n => document.querySelectorAll(".cam.online.fresh").length >= n',
                                   arg=args.cameras, timeout=60000)
            changed = False
            while time.monotonic() - started < args.duration - 5:
                status = page.evaluate('fetch("/api/status", {cache: "no-store"}).then(r => r.json())')
                report['samples'].append({'t': round(time.monotonic() - started, 1), 'status': status})
                elapsed = time.monotonic() - started
                if not changed and elapsed > 40:
                    page.screenshot(path=str(ROOT / 'results' / f'e2e-{stamp}-auto.png'), full_page=True)
                    form = page.locator('.cam', has=page.locator('h2', has_text=cams[0])).locator('form')
                    form.locator('select[name=mode]').select_option('manual')
                    form.locator('input[name=fps]').fill('3')
                    form.locator('button[type=submit]').click()
                    report['manual_set_at'] = round(elapsed, 1)
                    changed = True
                page.wait_for_timeout(2000)
            page.screenshot(path=str(ROOT / 'results' / f'e2e-{stamp}-manual.png'), full_page=True)
            report['shown_fps'] = page.evaluate(
                '[...document.querySelectorAll(".cam")].map(c => [c.querySelector("h2").textContent, '
                'c.querySelector(".stats").innerText])')
            report['page_errors'] = errors
            browser.close()
    finally:
        for proc in procs:
            proc.wait(timeout=30)
        for log in logs:
            log.close()
    out = ROOT / 'results' / f'e2e-{stamp}.json'
    out.write_text(json.dumps(report, indent=2))
    last = report['samples'][-1]['status']
    for cam in last['cameras']:
        if cam['id'] in cams:
            w = cam['window']
            print(f"{cam['id']}: mode {cam['mode']} target {cam['fps']} fps ({cam['reason']}), received "
                  f"{w['rx_fps']} fps, detected {w['done_fps']} fps, latency p50 {w['latency_ms_p50']} ms "
                  f"p95 {w['latency_ms_p95']} ms, frame {w['frame_kb']} KB")
    print('server:', {k: last['server'][k] for k in ('cpu_busy_pct', 'infer_ms_p50', 'capacity_fps', 'viewers')})
    print('page errors:', report['page_errors'])
    print('saved', out)


if __name__ == '__main__':
    main()
