"""Local SGSM for UI work while the STB is away: fake gateway + fake sbx admin API + fake engine.

  uv run --offline --no-project --with aiohttp python /tmp/sgsm_dev.py
SGSM: https://127.0.0.1:18443  user kiro / kiro-dev-pass-1 (local test account only)
"""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from aiohttp import web

SGSM = Path(__file__).resolve().parents[1] / 'sgsm'
TMP = Path('/tmp/sgsm-dev')
TMP.mkdir(exist_ok=True)
FAKE = 18281
DETECT = {'conf': 0.25, 'iou': 0.5, 'sharp': True}
CAMS = {'cam-3': {'mode': 'manual', 'manual_fps': 20.0, 'auto_max': 15.0, 'framesize': 'VGA', 'quality': 20},
        'cam-1': {'mode': 'auto', 'manual_fps': 5.0, 'auto_max': 15.0, 'framesize': 'VGA', 'quality': 12}}


def relay_cam(cid, mac, ip, sensor):
    return {'id': cid, 'mac': mac, 'ip': ip, 'fw': '2.0.3', 'sensor': sensor, 'proto': 2, 'up_s': 500, 'fps': 14.8,
            'target_fps': 15, 'esp_fps': 14.9, 'rssi': -31, 'heap': 200000, 'cam_ok': True, 'alarm': False, 'muted': False,
            'kbps': 150, 'ssid': 'Server', 'ch': 1, 'framesize': 'VGA', 'quality': 12,
            'infer': {'state': 'up', 'sent': 1000, 'results': 980, 'skips': 20, 'dropped_uplink': 0, 'bytes_sent': 9_000_000,
                      'e2e_ms_p50': 380, 'e2e_ms_p95': 420, 'server_ms_p50': 150}}


async def main():
    if not (TMP / 'cert.pem').exists():
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '30', '-subj', '/CN=sgsm-dev',
                        '-keyout', str(TMP / 'key.pem'), '-out', str(TMP / 'cert.pem')], capture_output=True, check=True)
    (TMP / 'relay.env').write_text(f'RELAY_MODE=edge\nSBX_URL=ws://127.0.0.1:{FAKE}/ws/camera\nSBX_TOKEN=x\n')

    async def stats(_):
        return web.json_response({'mode': 'edge', 'cameras': [relay_cam('cam-3', 'D8:85:AC:D6:FA:A8', '192.168.2.102', 'OV2640'),
                                                               relay_cam('cam-1', 'D8:85:AC:D3:E7:40', '192.168.2.103', 'OV5640')]})

    async def nodes(_):
        return web.json_response({})

    async def preview(request):
        if request.match_info['camera'] != 'cam-3': raise web.HTTPServiceUnavailable()
        image = TMP / 'preview.jpg'
        if not image.exists(): raise web.HTTPServiceUnavailable()
        frozen = TMP / 'preview-stale.flag'
        received = float(frozen.read_text()) if frozen.exists() else int(time.time()*5)/5
        etag = f'"fixture-{received}"'
        profile = 'raw' if request.query.get('raw') == '1' else 'ov2640-shadow-v1'
        etag = etag[:-1] + '-' + profile + '"'
        headers = {'Cache-Control':'no-store','ETag':etag,'X-Frame-Received-At':str(received),
                   'X-Frame-Age':str(max(0,time.time()-received)),
                   'X-Frame-Sensor':'OV2640','X-Frame-Processing':profile}
        if request.headers.get('If-None-Match') == etag:
            return web.Response(status=304,headers=headers)
        return web.Response(body=image.read_bytes(),content_type='image/jpeg',headers=headers)

    async def admin_stats(_):
        return web.json_response({'server': {'detect': DETECT, 'cpu_busy_pct': 30, 'workers': 8, 'infer_ms_p50': 150,
                                             'capacity_fps': 45},
                                  'cameras': [{'id': k, 'online': True, 'fps': v['manual_fps'] if v['mode'] == 'manual' else v['auto_max'],
                                               'reason': '-', 'active_profile': 'v3', 'gateway': True, 'window': {}, 'totals': {},
                                               'connected_s': 100, **v} for k, v in CAMS.items()]})

    async def admin_detect(request):
        DETECT.update(await request.json())
        return web.json_response({'detect': DETECT})

    async def admin_camera(request):
        body = await request.json()
        c = CAMS[body['camera']]
        for k in ('mode', 'framesize', 'quality'):
            if body.get(k) is not None:
                c[k] = body[k]
        if 'fps' in body:
            c['manual_fps' if c['mode'] == 'manual' else 'auto_max'] = float(body['fps'])
        return web.json_response({'camera': body['camera'], **c})

    async def engine_state(_):
        return web.json_response({'t': time.time(), 'up_s': 100, 'settings_version': 0, 'alarms': True,
                                  'relay': {'ok': True}, 'recording': {'on': False}, 'cameras': {}})

    async def health(_):
        return web.json_response({'ok': True})
    app = web.Application()
    app.add_routes([web.get('/stats', stats), web.get('/api/nodes', nodes), web.get('/api/admin/stats', admin_stats),
                    web.get('/api/preview/{camera}', preview),
                    web.post('/api/admin/detect', admin_detect), web.post('/api/admin/camera', admin_camera),
                    web.get('/state', engine_state), web.get('/health', health)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', FAKE).start()
    env = {**os.environ, 'SGSM_PORT': '18443', 'SGSM_DB': str(TMP / 'sgsm.db'), 'SGSM_CERT': str(TMP / 'cert.pem'),
           'SGSM_KEY': str(TMP / 'key.pem'), 'SGSM_RELAY': f'http://127.0.0.1:{FAKE}', 'SGSM_RELAY_ENV': str(TMP / 'relay.env'),
           'SGSM_RELAY_RESTART': 'true', 'SBX_ADMIN_TOKEN': 'dev', 'SGSM_SERVICES': 'sgsm-dev-none',
           'SGSM_LIVE': str(TMP / 'live.json'), 'SGSM_OLED_LAYOUT': str(TMP / 'oled.json'),
           'SGSM_STB_STATUS': 'http://127.0.0.1:18290', 'SGSM_PIPELINE_FILE': str(TMP / 'pipeline.json'),
           'SGSM_ENGINE_DIR': str(SGSM.parent / 'engine'), 'SGSM_ENGINE': f'http://127.0.0.1:{FAKE}'}
    subprocess.run([sys.executable, str(SGSM / 'app.py'), 'adduser', 'kiro', 'developer'], input='kiro-dev-pass-1\n',
                   env=env, capture_output=True, text=True, check=True)
    proc = subprocess.Popen([sys.executable, str(SGSM / 'app.py')], env=env, stdout=open(TMP / 'sgsm.log', 'w'),
                            stderr=subprocess.STDOUT)
    print('SGSM dev on https://127.0.0.1:18443', flush=True)
    try:
        while proc.poll() is None:
            await asyncio.sleep(1)
    finally:
        proc.terminate()
        await runner.cleanup()

asyncio.run(main())
