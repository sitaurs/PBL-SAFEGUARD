#!/usr/bin/env python3
"""Exercise actual firmware UI/parser code against the real SGSM renderer."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile

firmware = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(firmware.parent))
import oled_layout

with tempfile.TemporaryDirectory(prefix='sgsm-monitor-test-') as temp:
    temp = Path(temp)
    data = {'stb': {'host': 'stb', 'uptime_s': 120, 'lan_ip': '192.168.2.100'},
            'svc': {'flint-relay': 'active'}, 'cams': [
                {'id': 'cam-1', 'online': True, 'node_fps': 12, 'recv_fps': 11.7},
                {'id': 'cam-2', 'online': True, 'node_fps': 11, 'recv_fps': 10.5}], 'alerts': []}
    cases = {}
    cases['default'] = oled_layout.render(oled_layout.DEFAULT, data, now=1783335600)
    large = copy.deepcopy(oled_layout.DEFAULT)
    large['pages'] = [{'id': 'besar', 'title': 'JAM', 'enabled': True, 'duration_s': 1,
                       'rows': [{'w': 'big.clock'}, {'w': 'big.cams'}, {'w': 'alerts.top'}]}]
    large['flip'] = True
    cases['big-flipped'] = oled_layout.render(oled_layout.validate(large), data, now=1783335600)
    cases['legacy-v2'] = copy.deepcopy(cases['default'])
    for page in cases['legacy-v2']['pages']:
        del page['id']  # already-deployed STB before the additive stable-ID change
    maximum = copy.deepcopy(oled_layout.DEFAULT)
    maximum['pages'] = [{'id': f'p{i}', 'title': '满' * 25, 'enabled': True, 'duration_s': 60,
                         'rows': [{'w': 'text', 'text': '满' * 25} for _ in range(7)]} for i in range(8)]
    alerted = {**data, 'alerts': [{'level': 'high', 'text': 'cam-1 ALARM'}]}
    cases['max-pages-alert-unicode'] = oled_layout.render(oled_layout.validate(maximum), alerted, now=1783335600)
    assert cases['max-pages-alert-unicode']['pages'][0]['id'] == '__alert__'
    paths = []
    for name, result in cases.items():
        path = temp / f'{name}.json'
        path.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        paths.append(str(path))
    exe = temp / 'test'
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-g',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-I', str(firmware / 'src'),
                    '-I', str(firmware / '.pio/libdeps/stbmon8266/ArduinoJson/src'),
                    str(firmware / 'tests/monitor_test.cpp'), '-o', str(exe)], check=True)
    subprocess.run([str(exe), *paths], check=True)
