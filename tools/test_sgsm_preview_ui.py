"""Browser checks against tools/sgsm_dev.py's local image fixture."""
import json
from pathlib import Path
import time
from playwright.sync_api import sync_playwright, expect

root = Path(__file__).resolve().parents[1]
out = root / 'results/preview-stb-20261206'
out.mkdir(exist_ok=True)
stale = Path('/tmp/sgsm-dev/preview-stale.flag')
stale.unlink(missing_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, executable_path='/usr/bin/google-chrome', args=['--no-sandbox'])
    try:
        page = browser.new_page(ignore_https_errors=True, viewport={'width': 1366, 'height': 1000})
        errors, requests = [], []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('request', lambda r: requests.append(r.url) if '/api/preview/' in r.url else None)
        page.goto('https://127.0.0.1:18443/')
        page.wait_for_load_state('networkidle')
        page.locator('input[name=user]').fill('kiro')
        page.locator('input[name=password]').fill('kiro-dev-pass-1')
        page.get_by_role('button', name='Masuk', exact=True).click()
        page.locator('#nav a[data-p=preview]').click()
        expect(page.get_by_role('heading', name='Preview live STB', exact=True)).to_be_visible()
        page.get_by_label('Pilih kamera', exact=True).select_option('cam-3')
        expect(page.locator('.preview-picture canvas')).to_be_visible()
        expect(page.locator('.preview-card [role=status]')).to_have_text('LIVE')
        page.get_by_role('button',name='Lihat gambar asli',exact=True).click()
        expect(page.get_by_text('Asli · OV2640',exact=True)).to_be_visible()
        page.get_by_role('button',name='Lihat hasil STB',exact=True).click()
        expect(page.get_by_text('OV2640 · Terang STB',exact=True)).to_be_visible()
        assert page.locator('canvas').evaluate('(c) => c.width === 640 && c.height === 480')
        page.screenshot(path=str(out / 'preview-fixture-desktop.png'), full_page=True)
        page.get_by_role('button', name='Jeda preview', exact=True).click()
        page.wait_for_timeout(200)
        n = len(requests)
        page.wait_for_timeout(700)
        assert len(requests) == n, 'polling continued while paused'
        expect(page.locator('.preview-card [role=status]')).to_have_text('Preview dijeda')
        page.get_by_role('button', name='Lanjutkan preview', exact=True).click()
        expect(page.locator('.preview-card [role=status]')).to_have_text('LIVE')
        stale.write_text(str(time.time() - 10))
        expect(page.locator('.preview-card [role=status]')).to_have_text('Frame terhenti')
        stale.unlink()
        expect(page.locator('.preview-card [role=status]')).to_have_text('LIVE')
        page.get_by_label('Pilih kamera', exact=True).select_option('cam-1')
        expect(page.locator('.preview-card [role=status]')).to_have_text('Menunggu frame kamera')
        expect(page.locator('.preview-picture canvas')).to_be_hidden()
        page.get_by_label('Pilih kamera', exact=True).select_option('cam-3')
        expect(page.locator('.preview-picture canvas')).to_be_visible()
        page.set_viewport_size({'width': 390, 'height': 844})
        page.screenshot(path=str(out / 'preview-fixture-mobile.png'), full_page=True)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'mobile horizontal overflow'
        page.set_viewport_size({'width': 1366, 'height': 1000})
        page.locator('#nav a[data-p=ringkasan]').click()
        expect(page.get_by_role('heading', name='Ringkasan', exact=True)).to_be_visible()
        page.wait_for_timeout(200)
        n = len(requests)
        page.wait_for_timeout(700)
        assert len(requests) == n, 'polling continued after leaving preview'
        assert not errors, errors
        print(json.dumps({'ok':True,'checks':['canvas decode','pause/resume','stale/new frame','camera switch',
              'mobile layout','navigation cleanup','no JavaScript errors'],'screenshots':str(out)}))
    finally:
        stale.unlink(missing_ok=True)
        browser.close()
