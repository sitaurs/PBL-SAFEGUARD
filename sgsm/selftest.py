#!/usr/bin/env python3
"""SGSM self-test: login, CSRF, roles, audit, relay proxy, link pause, no secret leaks.

  python3 sgsm/selftest.py        (needs aiohttp + openssl; no STB, no cloud)

Starts a fake relay (stats, nodes, POST desired), a throwaway relay.env and a
self-signed certificate in a temp dir, then SGSM itself on a spare port.
"""
import asyncio
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from aiohttp import ClientSession, CookieJar, TCPConnector, web

HERE = Path(__file__).resolve().parent
PORT, RELAY_PORT, STATUS_PORT = 18443, 18181, 18190
FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{str(detail)[:160]}]' if detail else ''), flush=True)
    if not ok:
        FAILS.append(name)


async def fake_relay(posts):
    async def stats(_):
        return web.json_response({'mode': 'edge', 'connects': 1, 'cameras': [
            {'id': 'cam-3', 'mac': 'AA:BB:CC:DD:EE:FF', 'ip': '192.168.2.104', 'fw': '2.0.3', 'proto': 2, 'up_s': 50,
             'fps': 14.2, 'target_fps': 15, 'rssi': -40, 'heap': 200000, 'cam_ok': True, 'alarm': False,
             'infer': {'state': 'down'}}], 'infer': {'cam-3': {'state': 'down', 'sent': 0, 'results': 0}}})

    async def nodes(_):
        return web.json_response({'AA:BB:CC:DD:EE:FF': {'id': 'cam-3', 'fw': '2.1.0', 'desired': {'alarm': {'dur_s': 3}},
                                                         'ver': 2, 'pending': False, 'reported_ver': 2, 'acks': [],
                                                         'applied': {'sensor': 'OV2640', 'banding': '50', 'ae_level': 0}}})

    async def post(request):
        posts.append((request.match_info['node'], request.match_info['what'], await request.json()))
        return web.json_response({'sent': True, 'message': {}})

    async def preview(request):
        camera = request.match_info['camera']
        if camera == 'missing': raise web.HTTPNotFound()
        if camera == 'waiting': raise web.HTTPServiceUnavailable()
        headers = {'ETag': '"frame-1"', 'X-Frame-Received-At': '1234.5', 'X-Frame-Age': '0.2'}
        if request.headers.get('If-None-Match') == headers['ETag']:
            return web.Response(status=304, headers=headers)
        response = web.StreamResponse(headers={**headers, 'Content-Type': 'image/jpeg'})
        await response.prepare(request)
        for chunk in (b'\xff\xd8', b'fake-image', b'\xff\xd9'):
            await response.write(chunk)
            await asyncio.sleep(.01)
        await response.write_eof()
        return response
    app = web.Application()
    app.add_routes([web.get('/stats', stats), web.get('/api/nodes', nodes),
                    web.get('/api/preview/{camera}', preview),
                    web.post('/api/nodes/{node}/{what}', post)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', RELAY_PORT).start()
    return runner


async def main():
    tmp = Path(tempfile.mkdtemp(prefix='sgsmtest-'))
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1', '-subj', '/CN=sgsm-test',
                    '-keyout', str(tmp / 'key.pem'), '-out', str(tmp / 'cert.pem')], capture_output=True, check=True)
    (tmp / 'relay.env').write_text('RELAY_MODE=edge\nSBX_URL_PAUSED=wss://8080-abcdefghijk.sbx.sandboxes-cloud.docker.com/ws/camera\n'
                                   'SBX_TOKEN=supersecrettoken123\n')
    env = {**os.environ, 'SGSM_PORT': str(PORT), 'SGSM_DB': str(tmp / 'sgsm.db'), 'SGSM_CERT': str(tmp / 'cert.pem'),
           'SGSM_KEY': str(tmp / 'key.pem'), 'SGSM_RELAY': f'http://127.0.0.1:{RELAY_PORT}',
           'SGSM_RELAY_ENV': str(tmp / 'relay.env'), 'SGSM_RELAY_RESTART': 'true',
           'SBX_ADMIN_TOKEN': 'adm1n-token-xyz', 'SGSM_SERVICES': 'sgsm-selftest-none',
           'SGSM_LIVE': str(tmp / 'live.json'), 'SGSM_OLED_LAYOUT': str(tmp / 'oled.json'),
           'SGSM_STB_STATUS': f'http://127.0.0.1:{STATUS_PORT}', 'SGSM_PIPELINE_FILE': str(tmp / 'pipeline.json'),
           'SGSM_ENGINE_DIR': str(HERE.parent / 'engine'), 'SGSM_ENGINE': 'http://127.0.0.1:18299'}
    status = subprocess.Popen([sys.executable, str(HERE.parent / 'stb-monitor' / 'stb_status.py')],
                              env={**env, 'STATUS_BIND': '127.0.0.1', 'STATUS_PORT': str(STATUS_PORT),
                                   'OLED_LAYOUT': str(tmp / 'oled.json')},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for name, role, pw in (('zamn', 'owner', 'owner-password-1'), ('dev', 'developer', 'developer-pass-1'),
                           ('op', 'operator', 'operator-pass-1')):
        r = subprocess.run([sys.executable, str(HERE / 'app.py'), 'adduser', name, role], input=pw + '\n', env=env,
                           capture_output=True, text=True)
        check(f'adduser {name}', r.returncode == 0, r.stdout + r.stderr)
    posts = []
    relay = await fake_relay(posts)
    proc = subprocess.Popen([sys.executable, str(HERE / 'app.py')], env=env, stdout=open(tmp / 'sgsm.log', 'w'),
                            stderr=subprocess.STDOUT)
    base = f'https://127.0.0.1:{PORT}'
    ctx = ssl.create_default_context(cafile=str(tmp / 'cert.pem'))
    ctx.check_hostname = False
    try:
        async def client():
            return ClientSession(connector=TCPConnector(ssl=ctx), cookie_jar=CookieJar(unsafe=True))
        for _ in range(50):
            try:
                async with await client() as c, c.get(base + '/') as r:
                    if r.status == 200:
                        break
            except OSError:
                await asyncio.sleep(0.2)
        async with await client() as c:
            async with c.get(base + '/api/overview') as r:
                check('no session -> 401', r.status == 401, r.status)
            async with c.get(base + '/api/preview/cam-3') as r:
                check('preview requires login', r.status == 401, r.status)
            async with c.post(base + '/api/login', json={'user': 'zamn', 'password': 'wrong-password'}) as r:
                check('wrong password -> 401', r.status == 401, r.status)
            async with c.post(base + '/api/login', json={'user': 'zamn', 'password': 'owner-password-1'}) as r:
                me = await r.json()
                cookie = r.headers.get('Set-Cookie', '')
            check('login ok, cookie HttpOnly/Secure/Strict', me.get('role') == 'owner' and 'HttpOnly' in cookie
                  and 'Secure' in cookie and 'SameSite=Strict' in cookie, cookie[:120])
            async with c.get(base + '/api/preview/cam-3') as r:
                image = await r.read()
                check('preview proxies complete chunked JPEG + age without caching', r.status == 200
                      and image == b'\xff\xd8fake-image\xff\xd9' and r.headers.get('Cache-Control') == 'no-store'
                      and r.headers.get('X-Frame-Received-At') == '1234.5', r.status)
            async with c.get(base + '/api/preview/cam-3', headers={'If-None-Match':'"frame-1"'}) as r:
                check('preview unchanged -> 304 with frame age', r.status == 304
                      and r.headers.get('X-Frame-Age') == '0.2', r.status)
            for camera, expected_code in [('missing',404),('waiting',503)]:
                async with c.get(base + '/api/preview/' + camera) as r:
                    check('preview ' + camera, r.status == expected_code, r.status)
            async with c.get(base + '/api/overview') as r:
                ov = await r.json()
            check('overview: relay + system + sbx paused', r.status == 200 and ov['relay']['cameras'][0]['id'] == 'cam-3'
                  and 'cpu_pct' in ov['system'] and ov['sbx']['link'] == 'dijeda', ov.get('sbx'))
            text = json.dumps(ov)
            check('overview hides tokens and full sbx host', 'supersecrettoken123' not in text and 'abcdefghijk' not in text,
                  ov['sbx']['host'])
            async with c.post(base + '/api/nodes/AA:BB:CC:DD:EE:FF/desired', json={'alarm': {'dur_s': 3}}) as r:
                check('change without CSRF -> 403', r.status == 403, r.status)
            h = {'X-CSRF': me['csrf']}
            async with c.post(base + '/api/nodes/AA:BB:CC:DD:EE:FF/desired', json={'alarm': {'dur_s': 3}}, headers=h) as r:
                check('desired proxied to relay', r.status == 200 and posts and posts[-1][1] == 'desired', posts)
            async with c.post(base + '/api/models/profile', json={'camera': '*', 'profile': 'pbl'}, headers=h) as r:
                check('model change refused while link paused (no sandbox wake-up)', r.status == 409, r.status)
            async with c.post(base + '/api/inference/link', json={'enabled': True}, headers=h) as r:
                body = await r.text()
            env_text = (tmp / 'relay.env').read_text()
            check('owner can enable link (relay.env updated)', 'SBX_URL=wss://' in env_text and 'SBX_URL_PAUSED' not in env_text,
                  body)
            async with c.post(base + '/api/inference/link', json={'enabled': False}, headers=h) as r:
                pass
            check('link paused again', 'SBX_URL_PAUSED=' in (tmp / 'relay.env').read_text())
            # The first sample also probes gateway/DNS connectivity. On a host
            # without internet those bounded probes can exceed three seconds.
            # Wait for complete samples instead of assuming startup timing.
            deadline = time.monotonic() + 30
            while True:
                async with c.get(base + '/api/live') as r:
                    ready = await r.json()
                async with c.get(base + '/api/history?s=900&keys=cam.cam-3.recv_fps') as r:
                    history = await r.json()
                if (ready.get('cams') and isinstance(ready.get('alerts'), list)
                        and (tmp / 'live.json').exists()
                        and len(history['series'].get('cam.cam-3.recv_fps', [])) >= 2):
                    break
                if time.monotonic() >= deadline:
                    break  # The assertions below report which readiness condition failed.
                await asyncio.sleep(.25)
            async with c.get(base + '/api/live') as r:
                lv = await r.json()
            check('live snapshot: camera pipeline + alerts', lv.get('cams') and lv['cams'][0]['id'] == 'cam-3'
                  and 'recv_fps' in lv['cams'][0] and isinstance(lv.get('alerts'), list), {k: lv.get(k) for k in ('alerts',)})
            check('live file for the OLED written', (tmp / 'live.json').exists())
            async with c.get(base + '/api/stream') as r:
                line = await asyncio.wait_for(r.content.readline(), 5)
            check('SSE stream sends data', line.startswith(b'data: {'), line[:40])
            async with c.get(base + '/api/history?s=900&keys=stb.cpu,cam.cam-3.recv_fps') as r:
                hist = await r.json()
            check('history has 1 s points', len(hist['series'].get('cam.cam-3.recv_fps', [])) >= 2, hist['series'].keys())
            async with c.get(base + '/api/oled') as r:
                ol = await r.json()
            check('OLED catalog + default layout via stb-status', r.status == 200 and 'cam.pipe' in ol['catalog']['widgets']
                  and ol['saved'] is False, r.status)
            lay = ol['layout']
            lay['pages'][0]['title'] = 'TES SGSM'
            async with c.post(base + '/api/oled/preview', json=lay, headers=h) as r:
                pv = await r.json()
            check('OLED preview renders rows', any(row['t'].startswith('TES SGSM') for p in pv['pages'] for row in p['rows']),
                  pv['pages'][0]['rows'][0] if pv.get('pages') else pv)
            bad = json.loads(json.dumps(lay))
            bad['pages'][0]['rows'].append({'w': 'nope'})
            async with c.post(base + '/api/oled', json=bad, headers=h) as r:
                check('invalid OLED layout rejected', r.status == 400, await r.text())
            async with c.post(base + '/api/oled', json=lay, headers=h) as r:
                check('OLED layout saved', r.status == 200 and (tmp / 'oled.json').exists(), await r.text())
            # The NodeMCU consumes this exact endpoint after a save in SGSM.
            async with c.get(f'http://127.0.0.1:{STATUS_PORT}/oled') as r:
                raw_oled = await r.read()
                node_oled = json.loads(raw_oled)
                node_pages = [p for p in node_oled['pages'] if not p.get('alert')]
                check('NodeMCU /oled receives saved SGSM layout with bounded HTTP body',
                      r.status == 200 and r.content_length == len(raw_oled) and len(raw_oled) <= 12288
                      and node_oled['v'] == 2 and node_pages[0]['id'] == lay['pages'][0]['id']
                      and node_pages[0]['rows'][0]['t'].startswith('TES SGSM')
                      and node_pages[0]['ms'] == int(lay['pages'][0]['duration_s'] * 1000), r.status)
            async with c.get(base + '/api/oled') as r:
                monitor_seen = (await r.json())['seen']
            check('local OLED probe is not counted as a physical monitor', monitor_seen.get('t') is None)
            # ---- pre & post-processing settings
            pfile = tmp / 'pipeline.json'
            async with c.get(base + '/api/pipeline') as r:
                pl = await r.json()
            check('pipeline: schema + simulation available + engine file written at start',
                  r.status == 200 and len(pl['schema']['steps']) >= 6 and pl['simulation'] and pfile.exists(), r.status)

            async def psave(scope, set_=None, unset=None, session=c, hdr=h):
                async with session.post(base + '/api/pipeline', json={'scope': scope, 'set': set_ or {}, 'unset': unset or []},
                                        headers=hdr) as resp:
                    return resp.status, await resp.text()
            st, txt = await psave('global', {'temporal.helmet.window_n': 3})
            check('pipeline: window shorter than its valid seconds rejected (said once)', st == 400 and 'jendela' in txt
                  and 'cam-3' not in txt, txt)
            st, txt = await psave('global', {'det.ppe_conf': 2})
            check('pipeline: out of range rejected', st == 400, txt)
            st, txt = await psave('global', {'sbx.imgsz': 320})
            check('pipeline: unknown setting rejected', st == 400, txt)
            st, txt = await psave('cam-3', {'sbx.conf': 0.3})
            check('pipeline: global-only setting refused per camera', st == 400, txt)
            st, txt = await psave('global', {'temporal.helmet.window_n': 5, 'det.ppe_conf': 0.5})
            doc = json.loads(pfile.read_text())
            check('pipeline: saved, engine file has the value', st == 200 and doc['global']['temporal']['helmet']['window_n'] == 5
                  and doc['global']['det']['ppe_conf'] == 0.5, txt)
            st, txt = await psave('cam-3', {'temporal.helmet.ratio': 0.85})
            doc = json.loads(pfile.read_text())
            check('pipeline: camera override only for that camera', st == 200
                  and doc['cameras']['cam-3']['temporal']['helmet']['ratio'] == 0.85
                  and doc['global']['temporal']['helmet']['ratio'] == 0.8
                  and doc['cameras']['cam-3']['temporal']['helmet']['window_n'] == 5, doc.get('cameras'))
            async with c.post(base + '/api/pipeline/simulate', json={'scenario': 'pakai', 'fps': 15, 'error_pct': 5,
                                                                     'unknown_pct': 5, 'seed': 2}, headers=h) as r:
                sim = await r.json()
            check('pipeline: simulation (A fires on detector errors, C does not)', r.status == 200
                  and sim['methods']['A']['false'] > 0 and sim['methods']['C']['false'] == 0 and sim['estimate']['helmet'],
                  {k: sim['methods'][k]['false'] for k in 'ABC'} if r.status == 200 else await r.text())
            async with c.post(base + '/api/pipeline/simulate', json={'scope': 'cam-3', 'fps': 1, 'scenario': 'lepas',
                                                                     'values': {'temporal.helmet.window_d': 9}}, headers=h) as r:
                sim = await r.json()
            check('pipeline: simulation uses unsaved values + low-fps window', r.status == 200 and sim['window_s'] == 9
                  and sim['mode'] == 'degraded', (sim.get('window_s'), sim.get('mode')))
            async with c.post(base + '/api/pipeline/preset', json={'scope': 'cam-3', 'preset': 'sensitif'}, headers=h) as r:
                check('pipeline: preset applied to one camera', r.status == 200
                      and json.loads(pfile.read_text())['cameras']['cam-3']['temporal']['helmet']['ratio'] == 0.7, await r.text())
            async with c.post(base + '/api/pipeline/restore', json={'index': 0}, headers=h) as r:
                check('pipeline: restore previous settings', r.status == 200
                      and json.loads(pfile.read_text())['cameras']['cam-3']['temporal']['helmet']['ratio'] == 0.85, await r.text())
            async with c.get(base + '/api/pipeline') as r:
                pl = await r.json()
            check('pipeline: history + sync note while the link is paused',
                  len(pl['history']) >= 4 and ('dijeda' in pl['sync']['msg'] or pl['sync']['msg'] == 'belum dicek'), pl['sync'])

            st, txt = await psave('cam-3', {'sensor.banding': '60', 'sensor.ae_level': -1})
            await asyncio.sleep(1.5)
            sent = [b for node, what, b in posts if what == 'desired' and 'sensor' in b]
            check('sensor settings sent to a firmware 2.1 node (camera override)', st == 200 and sent
                  and sent[-1]['sensor'].get('banding') == '60' and sent[-1]['sensor'].get('ae_level') == -1, sent[-1:] or txt)
            async with c.get(base + '/api/pipeline') as r:
                pl = await r.json()
            cam3 = next((x for x in pl['cameras'] if x['id'] == 'cam-3'), {})
            check('applied sensor values shown per camera', (cam3.get('applied') or {}).get('banding') == '50', cam3)
            async with c.get(base + '/api/engine/state') as r:
                check('engine not running -> 503 with a reason', r.status == 503 and 'engine' in await r.text(), r.status)
            async with c.get(base + '/api/engine/recordings/..%2Fsgsm.db') as r:
                check('recording download refuses odd names', r.status == 404, r.status)

            async with c.get(base + '/api/sandbox') as r:
                sb = await r.json()
            check('sandbox identity without full host', sb.get('name') and 'abcdefghijk' not in json.dumps(sb), sb)
            async with c.get(base + '/api/sandbox/url') as r:
                su = await r.json()
            check('owner can reveal sandbox url (audited)', 'abcdefghijk' in (su.get('viewer') or ''), su)
            async with c.get(base + '/api/audit') as r:
                rows = await r.json()
            actions = [x['action'] for x in rows]
            check('audit has login + changes', {'login', 'node.desired', 'inference.link', 'pipeline.save', 'pipeline.preset'}
                  <= set(actions), actions[:8])
        async with await client() as d:
            async with d.post(base + '/api/login', json={'user': 'dev', 'password': 'developer-pass-1'}) as r:
                dm = await r.json()
            async with d.post(base + '/api/inference/link', json={'enabled': True},
                              headers={'X-CSRF': dm['csrf']}) as r:
                check('developer cannot change link (owner only)', r.status == 403, r.status)
            async with d.get(base + '/api/users') as r:
                check('developer cannot list users', r.status == 403, r.status)
        async with await client() as o:
            async with o.post(base + '/api/login', json={'user': 'op', 'password': 'operator-pass-1'}) as r:
                om = await r.json()
            oh = {'X-CSRF': om['csrf']}
            async with o.post(base + '/api/nodes/AA:BB:CC:DD:EE:FF/alarm', json={'action': 'mute'}, headers=oh) as r:
                check('operator can mute', r.status == 200, r.status)
            async with o.post(base + '/api/nodes/AA:BB:CC:DD:EE:FF/desired', json={'alarm': {'dur_s': 5}}, headers=oh) as r:
                check('operator cannot change settings', r.status == 403, r.status)
            async with o.get(base + '/api/sandbox/url') as r:
                check('operator cannot reveal sandbox url', r.status == 403, r.status)
            async with o.post(base + '/api/pipeline', json={'scope': 'global', 'set': {'det.ppe_conf': 0.4}}, headers=oh) as r:
                check('operator cannot change processing settings', r.status == 403, r.status)
            async with o.post(base + '/api/pipeline/simulate', json={'fps': 5}, headers=oh) as r:
                check('operator can run the simulation', r.status == 200, r.status)
        async with await client() as e:
            codes = []
            for _ in range(11):
                async with e.post(base + '/api/login', json={'user': 'x', 'password': 'y'}) as r:
                    codes.append(r.status)
            check('login rate limit', codes[-1] == 429, codes)
        node = shutil.which('node')
        if node:  # browser modules: a syntax error in one page blanks the whole console (also the login)
            bad = []
            for js in sorted((HERE / 'static' / 'js').rglob('*.js')):
                copy = tmp / (js.stem + '.mjs')
                copy.write_text(js.read_text())
                r = subprocess.run([node, '--check', str(copy)], capture_output=True, text=True)
                if r.returncode:
                    bad.append(f'{js.name}: {r.stderr.strip().splitlines()[0] if r.stderr.strip() else "?"}')
            check('all browser JS modules parse', not bad, bad)
        sys.path.insert(0, str(HERE))
        os.environ['SGSM_BLOCK_NETS'] = '10.42.0.0/24'
        import app as sgsm_app
        check('camera AP subnet blocked', sgsm_app.blocked('10.42.0.23') and not sgsm_app.blocked('192.168.2.101'))
        check('redact', sgsm_app.redact('rtmps://live.roboflow.com/live/abcdef Bearer xyz.abc token=12345')
              == 'rtmps://live.roboflow.com/*** Bearer *** token=***',
              sgsm_app.redact('rtmps://live.roboflow.com/live/abcdef Bearer xyz.abc token=12345'))
    finally:
        proc.terminate()
        proc.wait(10)
        status.terminate()
        await relay.cleanup()
    log = (tmp / 'sgsm.log').read_text()
    check('no passwords in log', 'owner-password-1' not in log and 'adm1n-token-xyz' not in log)
    print('RESULT', 'FAIL ' + ', '.join(FAILS) if FAILS else 'ALL PASS', flush=True)
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())
