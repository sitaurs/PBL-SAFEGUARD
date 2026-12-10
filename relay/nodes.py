"""Node identity and per-node settings for the Edge Gateway (protocol 2).

Token: each node holds token = hex HMAC-SHA256(NODE_SECRET, MAC) (written by
tools/esp_config.py) and sends it with its MAC in the handshake headers
(`Authorization: Bearer <token>`, `X-Node-Mac: AA:BB:...`). The gateway only
needs NODE_SECRET to check any node; NODE_BLOCKLIST (comma-separated MACs)
revokes one. The shared legacy CAMERA_TOKEN is still accepted.

Settings (desired / reported, versioned, kept per MAC in RELAY_STATE):
- the app/test API changes `desired` and bumps `ver`; the gateway pushes it
  as a `desired` message and the node answers `ack` + `reported`;
- a change made on the node (button) arrives as `reported` with source
  `local` and a higher `ver`; the gateway adopts it as the new desired;
- on connect the node's hello carries cfg + cfg_ver: a pending desired is
  pushed again, otherwise the node's values are adopted.
"""
import hashlib
import hmac
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger('relay.nodes')

NODE_SECRET = os.environ.get('NODE_SECRET', '')
LEGACY_TOKEN = os.environ.get('RELAY_CAMERA_TOKEN', '')
BLOCKLIST = {m.strip().upper() for m in os.environ.get('NODE_BLOCKLIST', '').split(',') if m.strip()}
STATE_PATH = Path(os.environ.get('RELAY_STATE', '/opt/relay/nodes.json'))

# ranges match applyCfgJson() in firmware/src/main.cpp
ALARM_LIMITS = {'dur_s': (1, 120), 'on_ms': (10, 3000), 'off_ms': (0, 3000)}  # 10 ms: firmware 2.1.1 (relay task period)
# camera sensor settings (firmware 2.1, applySensor()); same names as SGSM sgsm/pipeline.py "sensor.*"
SENSOR_ENUMS = {'banding': ('off', '50', '60', 'auto'),
                'gainceiling': ('2x', '4x', '8x', '16x', '32x', '64x', '128x', 'default'),
                'wb_mode': ('auto', 'sunny', 'cloudy', 'office', 'home')}


def node_token(mac):
    return hmac.new(NODE_SECRET.encode(), mac.strip().upper().encode(), hashlib.sha256).hexdigest()


def check_auth(headers):
    """Returns (ok, mac or None, how) for a camera handshake."""
    auth = headers.get('Authorization', '')
    token = auth[7:] if auth.startswith('Bearer ') else ''
    mac = headers.get('X-Node-Mac', '').strip().upper() or None
    if mac and mac in BLOCKLIST:
        return False, mac, 'blocked'
    if NODE_SECRET and mac and token and hmac.compare_digest(token, node_token(mac)):
        return True, mac, 'node'
    if LEGACY_TOKEN and token and hmac.compare_digest(token, LEGACY_TOKEN):
        return True, mac, 'legacy'
    if not NODE_SECRET and not LEGACY_TOKEN:
        return True, mac, 'open'
    return False, mac, 'bad token'


def validate_cfg(cfg):
    """Checks a (partial) settings patch; returns (clean dict, error or None)."""
    if not isinstance(cfg, dict):
        return None, 'cfg must be an object'
    out = {}
    alarm = cfg.get('alarm')
    if alarm is not None:
        if not isinstance(alarm, dict):
            return None, 'alarm must be an object'
        a = {}
        if 'enabled' in alarm:
            a['enabled'] = bool(alarm['enabled'])
        for key, (low, high) in ALARM_LIMITS.items():
            if key in alarm:
                try:
                    value = int(alarm[key])
                except (TypeError, ValueError):
                    return None, f'{key} must be a number'
                if not low <= value <= high or (key == 'off_ms' and 0 < value < 10):
                    return None, f'{key} out of range'
                a[key] = value
        out['alarm'] = a
    for group in ('oled', 'cam'):
        value = cfg.get(group)
        if value is None:
            continue
        if not isinstance(value, dict):
            return None, f'{group} must be an object'
        g = {}
        if 'rot' in value:
            g['rot'] = 1 if value['rot'] else 0
        if group == 'oled' and 'font' in value:  # 0 kecil .. 4 besar (firmware 2.0.3+)
            try:
                font = int(value['font'])
            except (TypeError, ValueError):
                return None, 'font must be a number'
            if not 0 <= font <= 4:
                return None, 'font 0..4'
            g['font'] = font
        out[group] = g
    sensor = cfg.get('sensor')
    if sensor is not None:
        if not isinstance(sensor, dict):
            return None, 'sensor must be an object'
        se = {}
        for key, allowed in SENSOR_ENUMS.items():
            if key in sensor:
                if str(sensor[key]) not in allowed:
                    return None, f'sensor.{key}: {"|".join(allowed)}'
                se[key] = str(sensor[key])
        if 'ae_level' in sensor:
            try:
                level = int(sensor['ae_level'])
            except (TypeError, ValueError):
                return None, 'sensor.ae_level must be a number'
            if not -5 <= level <= 5:
                return None, 'sensor.ae_level -5..5'
            se['ae_level'] = level
        for key in ('aec2', 'lenc'):
            if key in sensor:
                se[key] = bool(sensor[key])
        out['sensor'] = se
    if 'id' in cfg:
        node_id = str(cfg['id']).strip()
        if not 1 <= len(node_id) <= 16 or not all(c.isalnum() or c in '-_' for c in node_id):
            return None, 'id: 1..16 chars a-z 0-9 - _'
        out['id'] = node_id
    return out, None


def merge(base, patch):
    result = json.loads(json.dumps(base or {}))
    for key, value in patch.items():
        if isinstance(value, dict):
            result[key] = {**result.get(key, {}), **value}
        else:
            result[key] = value
    return result


class NodeStore:
    def __init__(self, path=STATE_PATH):
        self.path = path
        self.nodes = {}
        try:
            self.nodes = json.loads(path.read_text())
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            log.warning('node state %s unreadable (%r); starting empty', path, error)

    def save(self):
        tmp = self.path.with_suffix('.tmp')
        try:
            tmp.write_text(json.dumps(self.nodes, indent=1, sort_keys=True))
            os.replace(tmp, self.path)
        except OSError as error:
            log.warning('cannot save node state: %r', error)

    def get(self, mac):
        return self.nodes.setdefault(mac, {'desired': {}, 'ver': 0, 'pending': False})

    def on_hello(self, mac, hello):
        """Returns the desired message to push now, or None."""
        node = self.get(mac)
        node.update(id=hello.get('id'), fw=hello.get('fw'), sensor=hello.get('sensor'), seen=round(time.time()),
                    reported=hello.get('cfg') or {}, reported_ver=int(hello.get('cfg_ver') or 0),
                    applied=hello.get('applied'))  # firmware 2.1: what the camera sensor really runs
        message = None
        if node['pending'] and node['desired']:
            node['ver'] = max(node['ver'], node['reported_ver'] + 1)
            message = self.desired_message(mac)
        else:
            node['desired'], node['ver'] = node['reported'], node['reported_ver']
        self.save()
        return message

    def on_reported(self, mac, msg):
        node = self.get(mac)
        ver = int(msg.get('ver') or 0)
        node.update(reported=msg.get('cfg') or {}, reported_ver=ver, seen=round(time.time()))
        if msg.get('applied') is not None:
            node['applied'] = msg['applied']
        if msg.get('id'):
            node['id'] = msg['id']
        if msg.get('source') == 'gateway' and ver >= node['ver']:
            node['pending'] = False
        elif msg.get('source') != 'gateway' and ver >= node['ver']:
            node['desired'], node['ver'], node['pending'] = node['reported'], ver, False
        self.save()

    def set_desired(self, mac, patch):
        node = self.get(mac)
        node['desired'] = merge(node['desired'], patch)
        node['ver'] = max(node['ver'], node.get('reported_ver', 0)) + 1
        node['pending'] = True
        self.save()
        return self.desired_message(mac)

    def desired_message(self, mac):
        node = self.nodes[mac]
        return {'type': 'desired', 'id': f'd{node["ver"]}-{int(time.time()) % 100000}',
                'ver': node['ver'], 'cfg': node['desired']}

    def find(self, key):
        """MAC for a MAC or node id."""
        key = key.strip()
        if key.upper() in self.nodes:
            return key.upper()
        for mac, node in self.nodes.items():
            if node.get('id') == key:
                return mac
        return None
