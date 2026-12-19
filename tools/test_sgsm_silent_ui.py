"""Isolated browser checks for the SGSM silent switch. No real devices or accounts."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


class Static(SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/':
            self.path = '/static/index.html'
        super().do_GET()

    def log_message(self, *_):
        pass


def main():
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Static, directory=str(ROOT / 'sgsm')))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    out = ROOT / 'tmp/silent-ui'
    out.mkdir(parents=True, exist_ok=True)
    state = {'silent': False, 'offline': False, 'writes': []}

    def api(route):
        path = route.request.url.split('/api/', 1)[-1]
        if path == 'me':
            body = {'user': 'operator-uji', 'role': 'operator', 'csrf': 'fixture-csrf'}
        elif path == 'alarms/mode':
            if state['offline']:
                return route.fulfill(status=502, body='Gateway belum terhubung')
            if route.request.method == 'POST':
                assert route.request.headers.get('x-csrf') == 'fixture-csrf'
                state['silent'] = route.request.post_data_json['silent']
                state['writes'].append(state['silent'])
            body = {'silent': state['silent'], 'stop_sent': [], 'stop_failed': []}
        elif path == 'stream':
            live = {'t': time.time(), 'cams': [], 'alerts': [], 'sbx': {}, 'net': {}, 'stb': {}}
            return route.fulfill(content_type='text/event-stream', body='data: ' + json.dumps(live) + '\n\n')
        else:
            body = {'series': {}}
        route.fulfill(content_type='application/json', body=json.dumps(body))

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel='chrome', headless=True)
            try:
                page = browser.new_page(viewport={'width': 1366, 'height': 900})
                errors = []
                page.on('pageerror', lambda e: errors.append(str(e)))
                page.route('**/api/**', api)
                page.goto(f'http://127.0.0.1:{server.server_port}/')
                toggle = page.get_by_role('switch', name='Mode silent buzzer')
                expect(toggle).to_be_enabled()
                expect(toggle).to_have_text('Silent OFF')
                assert toggle.bounding_box()['x'] > 1366 / 2, 'switch must be on the right'
                toggle.click()
                expect(toggle).to_have_text('Silent ON')
                expect(toggle).to_have_attribute('aria-checked', 'true')
                expect(toggle).to_be_enabled()
                page.screenshot(path=str(out / 'desktop.png'), full_page=True)
                page.reload()
                expect(toggle).to_have_text('Silent ON')
                expect(toggle).to_be_enabled()
                page.set_viewport_size({'width': 390, 'height': 844})
                expect(toggle).to_be_visible()
                page.wait_for_function("document.getElementById('side').getBoundingClientRect().right <= 0")
                assert toggle.bounding_box()['x'] > 390 / 2, 'mobile switch must be on the right'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), 'mobile overflow'
                page.screenshot(path=str(out / 'mobile.png'), full_page=True, animations='disabled')
                toggle.click()
                expect(toggle).to_have_text('Silent OFF')
                assert state['writes'] == [True, False], 'unexpected or duplicate writes'
                state['offline'] = True
                page.reload()
                expect(toggle).to_have_text('Silent · belum terhubung')
                expect(toggle).to_be_disabled()
                assert not errors, errors
                print('PASS: right-side switch, ON/OFF, CSRF, reload, mobile, unavailable gateway, no JS errors')
                print('Screenshots:', out)
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
