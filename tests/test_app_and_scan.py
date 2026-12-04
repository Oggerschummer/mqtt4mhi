"""Docker healthcheck and network scan."""
import json
import time

import app
from mqtt4mhi.config import DiscoveryConfig
from mqtt4mhi.discovery import DeviceDiscovery


def write(path, **data):
    path.write_text(json.dumps({'poll_interval_seconds': 30, 'mqtt_connected': True, 'devices': 2,
                                'devices_online': 1, 'ts': time.time(), **data}))


def test_healthcheck_ok(tmp_path):
    f = tmp_path / 'h.json'
    write(f)
    ok, msg = app.healthcheck(f)
    assert ok and '1/2' in msg


def test_healthcheck_stale_or_disconnected_or_missing(tmp_path):
    f = tmp_path / 'h.json'
    write(f, ts=time.time() - 1000)
    assert app.healthcheck(f)[0] is False
    write(f, mqtt_connected=False)
    assert app.healthcheck(f)[0] is False
    assert app.healthcheck(tmp_path / 'missing.json')[0] is False


def test_healthcheck_ignores_offline_air_conditioners(tmp_path):
    f = tmp_path / 'h.json'
    write(f, devices_online=0)
    assert app.healthcheck(f)[0] is True


def test_scan_ignores_hosts_without_aircon_id(monkeypatch):
    scan = DeviceDiscovery(DiscoveryConfig(scan_subnets=['10.0.0.0/30']), 5)
    monkeypatch.setattr(scan, '_is_open', lambda host, port: True)
    monkeypatch.setattr(scan, '_probe_device_info', lambda host, port: 'AABB' if host == '10.0.0.1' else '')
    found = scan.scan()
    assert [f['ip'] for f in found] == ['10.0.0.1'] and found[0]['device_id'] == 'AABB'
