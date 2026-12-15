"""Test fixtures: a fake MQTT client and a simulated WF-RAC unit.

No broker and no device are needed: the bridge's paho client is replaced by
FakeMqttClient, and requests.Session.post is routed to a FakeUnit.
"""
from __future__ import annotations

import base64
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:  # the bridge imports paho at module level; the fake replaces the client
    import paho.mqtt.client  # noqa: F401
except ImportError:  # pragma: no cover - only without the dependency installed
    paho = types.ModuleType('paho')
    mqtt_mod = types.ModuleType('paho.mqtt')
    client_mod = types.ModuleType('paho.mqtt.client')
    client_mod.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
    client_mod.Client = object
    paho.mqtt = mqtt_mod
    mqtt_mod.client = client_mod
    sys.modules.update({'paho': paho, 'paho.mqtt': mqtt_mod, 'paho.mqtt.client': client_mod})

import requests  # noqa: E402

from mqtt4mhi import bridge as bridge_mod  # noqa: E402
from mqtt4mhi import wfrac  # noqa: E402
from mqtt4mhi.config import load_config  # noqa: E402

MAC = 'AABBCCFFFFFF'


class _Info:
    def wait_for_publish(self, timeout=None):
        return True


class FakeMqttClient:
    def __init__(self, *args, **kwargs):
        self.pub: list[tuple[str, str, bool]] = []
        self.subs: list[str] = []
        self.will = None

    def publish(self, topic, payload=None, retain=False, qos=0):
        self.pub.append((topic, payload, retain))
        return _Info()

    def subscribe(self, topic, **kwargs):
        self.subs.append(topic)

    def username_pw_set(self, *args):
        pass

    def will_set(self, topic, payload=None, **kwargs):
        self.will = (topic, payload)

    def connect(self, *args):
        pass

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    # helpers for assertions
    def values(self, topic):
        return [p for t, p, _ in self.pub if t == topic]

    def last(self, topic):
        values = self.values(topic)
        return values[-1] if values else None

    def last_json(self, topic):
        value = self.last(topic)
        return json.loads(value) if value else None


def state_blob(c2=0x09, c3=0x07, c4=44, c6=0, c11=0, c12=0x01, energy=1.0, segments=None) -> str:
    """A getAirconStat state blob: 18-byte state block + tagged value segment."""
    header = [0] * 21  # arr[18] = 0 -> block at offset 21
    block = [0] * 18
    block[2], block[3], block[4], block[6], block[11], block[12] = c2, c3, c4, c6, c11, c12
    if segments is None:
        segments = [0x80, 0x20, 0x9A, 0x00, 0x80, 0x10, 0x40, 0x00]
        if energy is not None:
            raw = int(energy / 0.25)
            segments += [0x94, 0x10, raw & 0xFF, raw >> 8]
    return base64.b64encode(bytes(header + block + [0] + segments + [0, 0])).decode()


class FakeUnit:
    """Simulates one WF-RAC module: account formats V1/V2, state, legacy byte 12."""

    def __init__(self, mcu='131', wireless='010', legacy_bus=False, https_refusal=False, aws_only=False):
        self.mcu, self.wireless = mcu, wireless
        # WF-RAC-HTTPS 025/200: no new accounts (result 2), getAirconStat
        # result 1 with data, writes only with operatorId "aws".
        self.aws_only = aws_only
        self.legacy_bus = legacy_bus
        self.https_refusal = https_refusal
        self.c2, self.c3, self.c4, self.c11, self.c12 = 0x09, 0x07, 44, 0, 0x01
        self.energy = 1.0
        self.fail = False
        self.accounts = ['app-uuid']
        self.log: list[dict] = []
        self.sets: list[bytes] = []

    @property
    def v2(self) -> bool:
        mcu = int(self.mcu)
        return 140 <= mcu <= 199 or 220 <= mcu <= 299

    def handle(self, body: dict) -> dict:
        if self.fail:
            raise requests.exceptions.ConnectionError('unit unreachable')
        self.log.append(body)
        cmd, contents = body['command'], body.get('contents') or {}
        if cmd == 'getDeviceInfo':
            return {'result': 0, 'contents': {'airconId': MAC, 'macAddress': MAC}}
        if cmd == 'getAirconStat':
            assert body['apiVer'] == '1.0'
            return {'result': 1 if self.aws_only else 0, 'contents': {
                'airconId': MAC,
                'airconStat': state_blob(self.c2, self.c3, self.c4, 0, self.c11, self.c12, self.energy),
                'firmType': 'WF-RAC', 'wireless': {'firmVer': self.wireless}, 'mcu': {'firmVer': self.mcu},
                'remoteList': list(self.accounts), 'numOfAccount': len(self.accounts), 'updatedBy': 'local'}}
        if self.aws_only and cmd in ('updateAccountInfo', 'deleteAccountInfo'):
            return {'result': 2}
        if self.v2 and not (body['apiVer'] == '2.0' and body['operatorId'] == MAC):
            return {'result': 2 if (self.https_refusal and cmd == 'setAirconStat') else 20}
        if not self.v2 and body['apiVer'] != '1.0':
            return {'result': 20}
        if cmd == 'updateAccountInfo':
            if contents['accountId'] not in self.accounts:
                self.accounts.append(contents['accountId'])
            return {'result': 0}
        if cmd == 'deleteAccountInfo':
            if contents['accountId'] in self.accounts:
                self.accounts.remove(contents['accountId'])
            return {'result': 0}
        if cmd == 'setAirconStat':
            if self.v2:
                assert body.get('opemode') == 0
            elif self.aws_only:
                if body['operatorId'] != 'aws':
                    return {'result': 2}
            elif body['operatorId'] not in self.accounts:
                return {'result': 2}
            raw = base64.b64decode(contents['airconStat'])
            command, receive = raw[:25], raw[25:]
            self.sets.append(command)
            self.c2 = (receive[2] & 0x3D) | (receive[2] & 0x40) | (0 if receive[2] & 0x40 else 0x80)
            self.c3, self.c4 = receive[3], receive[4]
            if not self.legacy_bus:
                self.c11, self.c12 = receive[11], (receive[12] or 0x02)
            return {'result': 0}
        return {'result': 99}

    def commands(self, name):
        return [b for b in self.log if b['command'] == name]


class _Resp:
    def __init__(self, data):
        self._data = data
        self.status_code = 200
        self.text = json.dumps(data)

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


@pytest.fixture
def unit(monkeypatch):
    sim = FakeUnit()
    monkeypatch.setattr(requests.Session, 'post', lambda self, url, json=None, **kw: _Resp(sim.handle(json)))
    _no_rate_limit(monkeypatch)
    return sim


def _no_rate_limit(monkeypatch):
    """Skip the client's 1 s spacing between requests (only inside wfrac)."""
    import time as real_time
    monkeypatch.setattr(wfrac, 'time', types.SimpleNamespace(time=real_time.time, sleep=lambda s: None))


@pytest.fixture(autouse=True)
def fake_mqtt(monkeypatch, tmp_path):
    monkeypatch.setattr(bridge_mod.mqtt, 'Client', FakeMqttClient)
    monkeypatch.setattr(bridge_mod, 'HEALTH_FILE', tmp_path / 'health.json')


def registry_yaml(**overrides) -> str:
    entry = {
        'id': MAC, 'name': 'Wohnzimmer', 'ip': '10.0.0.5', 'port': 51443, 'device_id': MAC,
        'aircon_id': MAC, 'operator_id': 'own-uuid', 'area': 'WZ', 'adopted': True,
        'schema_version': 2, 'account_mode': 'v1', 'mac': MAC,
    }
    entry.update(overrides)
    lines = ['devices:']
    for i, (k, v) in enumerate(entry.items()):
        lines.append(('- ' if i == 0 else '  ') + f'{k}: {json.dumps(v)}')
    return '\n'.join(lines) + '\n'


@pytest.fixture
def make_bridge(tmp_path):
    """Factory: make_bridge(mode='device', raw=False, registry=<yaml>|None, write=True)."""

    def factory(mode='device', raw=False, registry=None, write=True, auto_discovery=False, mdns=False):
        reg = tmp_path / 'registry.yaml'
        if write:
            reg.write_text(registry if registry is not None else registry_yaml())
        cfg = tmp_path / 'config.yaml'
        cfg.write_text(
            f'mqtt:\n  host: localhost\n  discovery_mode: "{mode}"\n'
            f'bridge:\n  operator_id: own-uuid\n  persistence_file: {reg}\n  poll_interval_seconds: 1\n'
            f'  publish_raw: {str(raw).lower()}\n'
            f'  auto_discovery:\n    enabled: {str(auto_discovery).lower()}\n'
            f'    use_mdns: {str(mdns).lower()}\n')
        br = bridge_mod.MqttBridge(load_config(str(cfg)))
        br.registry.load()
        br._migrate_registry()
        br._load_registry_devices()
        return br

    return factory


def flush(br):
    """Send combined commands now and wait for them, bridge requests and discovery."""
    br._requests.submit(lambda: None).result()
    br._discovery.submit(lambda: None).result()
    br.flush_pending_commands()
    br._commands.submit(lambda: None).result()
