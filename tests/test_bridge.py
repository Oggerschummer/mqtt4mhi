"""MQTT interface: state, info, availability, commands, requests, energy, raw, lifecycle."""
import json
import threading
import time

import pytest

from conftest import MAC, FakeUnit, flush, registry_yaml
from mqtt4mhi import __version__
from mqtt4mhi import bridge as B

S = f'mqtt4mhi/{MAC}'


# ── state / info / availability ─────────────────────────────────────────────

def test_state_document(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    br.poll_device(rt)
    st = br.client.last_json(f'{S}/state')
    assert list(st) == list(B.STATE_FIELDS)
    assert st['power'] is True and st['mode'] == st['hvac_mode'] == 'cool'
    assert len(br.client.values(f'{S}/state')) == 1  # unchanged -> not republished
    assert all(r for t, _, r in br.client.pub if t == f'{S}/state')
    assert not any(t.startswith(f'{S}/state/') for t, _, _ in br.client.pub)


def test_info_document(unit, make_bridge):
    br = make_bridge()
    br.poll_device(br.devices[MAC])
    info = br.client.last_json(f'{S}/info')
    assert (info['mcu'], info['account_mode'], info['ip'], info['mac']) == ('131', 'v1', '10.0.0.5', MAC)


def test_availability_on_change_and_after_three_failures(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    assert br.client.values(f'{S}/availability') == ['online']
    unit.fail = True
    br.poll_device(rt)
    br.poll_device(rt)
    assert br.client.values(f'{S}/availability') == ['online']
    br.poll_device(rt)
    assert br.client.values(f'{S}/availability') == ['online', 'offline']
    unit.fail = False
    br.poll_device(rt)
    assert br.client.last(f'{S}/availability') == 'online'


# ── commands ────────────────────────────────────────────────────────────────

def test_set_json_and_fields(unit, make_bridge):
    br = make_bridge()
    br.poll_device(br.devices[MAC])
    br.handle_message(f'{S}/set', json.dumps({'target_temperature': 22.5, 'fan': 'high'}))
    flush(br)
    st = br.client.last_json(f'{S}/state')
    assert len(unit.sets) == 1 and st['target_temperature'] == 22.5 and st['fan'] == 'high'
    br.handle_message(f'{S}/set/hvac_mode', 'off')
    flush(br)
    st = br.client.last_json(f'{S}/state')
    assert st['power'] is False and st['hvac_mode'] == 'off'
    br.handle_message(f'{S}/set/hvac_mode', 'heat')
    flush(br)
    st = br.client.last_json(f'{S}/state')
    assert st['power'] is True and st['mode'] == st['hvac_mode'] == 'heat'
    br.handle_message(f'{S}/set/auto_3d', 'ON')
    flush(br)
    assert br.client.last_json(f'{S}/state')['auto_3d'] is True


@pytest.mark.parametrize('topic,payload', [
    ('set/fan', 'powerful'), ('set/vane_vertical', 'swing'), ('set/entrust', 'ON'), ('set/3d_auto', 'ON'),
    ('set', '{"mode": "turbo"}'), ('set', 'not json'), ('set', '[1]'), ('set/power', 'maybe'),
    ('command', '{"power": true}'), ('ha/climate/set', 'heat'),
])
def test_invalid_or_removed_inputs_send_nothing(unit, make_bridge, topic, payload):
    br = make_bridge()
    br.handle_message(f'{S}/{topic}', payload)
    flush(br)
    assert unit.sets == []


def test_valid_part_of_json_is_applied(unit, make_bridge):
    br = make_bridge()
    br.handle_message(f'{S}/set', json.dumps({'power': False, 'mode': 'turbo'}))
    flush(br)
    assert len(unit.sets) == 1 and br.client.last_json(f'{S}/state')['power'] is False


def test_coerce_changes():
    changes, errors = B.coerce_changes({'power': 'OFF', 'hvac_mode': 'cool', 'x': 1})
    assert changes == {'power': True, 'mode': 'cool'}  # hvac_mode wins over power, applied after it
    assert len(errors) == 1


# ── V2 account management through the bridge ───────────────────────────────

def test_v2_unit_is_registered_and_written_in_v2(unit, make_bridge):
    unit.mcu = '142'
    br = make_bridge(registry=registry_yaml(account_mode=''))
    rt = br.devices[MAC]
    br.poll_device(rt)
    br.apply_changes(rt, {'power': True})
    write = unit.commands('setAirconStat')[-1]
    assert (write['apiVer'], write['operatorId'], write['opemode']) == ('2.0', MAC, 0)
    assert br.client.last_json(f'{S}/info')['account_mode'] == 'v2'


def test_firmware_update_while_running_switches_to_v2(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    unit.mcu = '142'
    br.poll_device(rt)
    assert rt.account_mode == 'v2' and MAC in unit.accounts


def test_https_refusal_on_write_switches_to_v2(unit, make_bridge):
    unit.mcu, unit.https_refusal = '222', True
    br = make_bridge(registry=registry_yaml(account_mode='v1', account_fallback=True))
    rt = br.devices[MAC]
    br.apply_changes(rt, {'power': True})
    assert rt.account_mode == 'v2' and unit.sets


def test_migration_from_1_0_0(unit, make_bridge, tmp_path):
    br = make_bridge(registry=registry_yaml(schema_version=1, operator_id='app-uuid', account_mode=''))
    assert (tmp_path / 'registry.yaml.bak-1.0.0').exists()
    assert br.registry.get(MAC)['operator_id'] == 'own-uuid'


# ── legacy byte 12 ──────────────────────────────────────────────────────────

def test_legacy_bus_reports_commanded_values(monkeypatch, make_bridge):
    import requests
    from conftest import _Resp, _no_rate_limit
    sim = FakeUnit(legacy_bus=True)
    monkeypatch.setattr(requests.Session, 'post', lambda self, url, json=None, **kw: _Resp(sim.handle(json)))
    _no_rate_limit(monkeypatch)
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    br.handle_message(f'{S}/set', json.dumps({'vane_horizontal': 'left', 'auto_3d': True}))
    flush(br)
    br.poll_device(rt)
    st = br.client.last_json(f'{S}/state')
    assert rt.byte12_legacy and st['vane_horizontal'] == 'left' and st['auto_3d'] is True
    br.handle_message(f'{S}/set/target_temperature', '22')
    flush(br)
    assert sim.sets[-1][12] & 0x0F == 0x0E and sim.sets[-1][11] == 0x10  # LR left + 3D on re-sent


def test_extended_bus_is_not_flagged(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    br.handle_message(f'{S}/set', json.dumps({'vane_horizontal': 'left', 'auto_3d': True}))
    flush(br)
    br.poll_device(rt)
    br.poll_device(rt)
    assert rt.byte12_legacy is False


# ── bridge requests ─────────────────────────────────────────────────────────

def test_unknown_request(unit, make_bridge):
    br = make_bridge()
    br.handle_message('mqtt4mhi/bridge/request/bogus', '')
    assert json.loads(br.client.last('mqtt4mhi/bridge/response/bogus'))['ok'] is False


def test_unlink_relink(unit, make_bridge):
    br = make_bridge()
    br.handle_message('mqtt4mhi/bridge/request/unlink', json.dumps({'id': MAC}))
    flush(br)
    assert json.loads(br.client.last('mqtt4mhi/bridge/response/unlink')) == {'ok': True, 'id': MAC}
    assert not any(r for t, _, r in br.client.pub if t.endswith('/response/unlink'))
    assert MAC not in br.devices and br.client.last(f'{S}/availability') == 'offline'
    assert br.client.last(f'homeassistant/device/mqtt4mhi_{MAC}/config') == ''
    br.handle_message('mqtt4mhi/bridge/request/relink', MAC)  # plain id payload
    flush(br)
    assert MAC in br.devices and br.client.last(f'homeassistant/device/mqtt4mhi_{MAC}/config') not in (None, '')


def test_adopt_unknown_device(unit, make_bridge):
    br = make_bridge()
    br.handle_message('mqtt4mhi/bridge/request/adopt', json.dumps({'id': 'nope'}))
    flush(br)
    assert 'unknown device' in json.loads(br.client.last('mqtt4mhi/bridge/response/adopt'))['error']


def test_bridge_devices_without_internals(unit, make_bridge):
    br = make_bridge()
    br.publish_devices()
    devices = br.client.last_json('mqtt4mhi/bridge/devices')
    assert devices[0]['id'] == MAC
    assert 'operator_id' not in devices[0] and 'energy_run_last_kwh' not in devices[0]


def test_deregister_v1(unit, make_bridge):
    br = make_bridge()
    unit.accounts.append('own-uuid')
    br.poll_device(br.devices[MAC])
    br.handle_message('mqtt4mhi/bridge/request/deregister', json.dumps({'id': MAC}))
    flush(br)
    cleared = {t for t, p, r in br.client.pub if p == '' and r}
    assert {f'{S}/state', f'{S}/info', f'{S}/availability', f'homeassistant/device/mqtt4mhi_{MAC}/config'} <= cleared
    assert 'own-uuid' not in unit.accounts
    assert br.registry.get(MAC) is None and br.client.last_json('mqtt4mhi/bridge/devices') == []


def test_deregister_v2_keeps_shared_account(unit, make_bridge):
    unit.mcu = '142'
    unit.accounts.append(MAC)
    br = make_bridge(registry=registry_yaml(account_mode='v2'))
    br.handle_message('mqtt4mhi/bridge/request/deregister', MAC)
    flush(br)
    assert MAC in unit.accounts and not unit.commands('deleteAccountInfo')


def test_scan_follows_ip_change_and_keeps_name(unit, make_bridge, monkeypatch):
    br = make_bridge(auto_discovery=True)
    rt = br.devices[MAC]

    class FakeScan:
        def __init__(self, *a):
            pass

        def scan(self):
            return [
                {'id': 'wfrac_10_0_0_5', 'name': 'x', 'ip': '10.0.0.5', 'port': 51443, 'device_id': 'OTHERUNIT01',
                 'discovered': True, 'adopted': False, 'unlinked': False},
                {'id': 'wfrac_10_0_0_77', 'name': 'x', 'ip': '10.0.0.77', 'port': 51443, 'device_id': MAC,
                 'discovered': True, 'adopted': False, 'unlinked': False},
            ]

    monkeypatch.setattr(B, 'DeviceDiscovery', FakeScan)
    br.config.bridge.auto_discovery.auto_adopt = False
    br.handle_message('mqtt4mhi/bridge/request/scan', '{}')
    flush(br)
    entry = br.registry.get(MAC)
    assert rt.client.ip == '10.0.0.77' and entry['name'] == 'Wohnzimmer' and entry['area'] == 'WZ'
    assert br.registry.get('wfrac_10_0_0_5')['aircon_id'] == 'OTHERUNIT01'  # different unit, not merged
    assert json.loads(br.client.last('mqtt4mhi/bridge/response/scan'))['ok']
    assert br.client.last_json('mqtt4mhi/bridge/info')['last_scan']


def test_early_rescan_when_unreachable(unit, make_bridge, monkeypatch):
    br = make_bridge(auto_discovery=True)
    calls = []
    monkeypatch.setattr(br, 'maybe_discover', lambda force=False: calls.append(force))
    br.last_discovery_scan = time.time() - 400
    br._maybe_rescan()
    flush(br)
    assert calls == []
    br.devices[MAC].consecutive_failures = 3
    br._maybe_rescan()
    flush(br)
    assert calls == [True]


# ── energy ──────────────────────────────────────────────────────────────────

def test_energy_total_accumulates_and_persists(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    for value in (1.0, 1.0, 2.5, 3.0, 0.25, 0.75):  # 0.25: new run after power-on
        unit.energy = value
        br.poll_device(rt)
    st = br.client.last_json(f'{S}/state')
    assert st['energy_total_kwh'] == 2.75 and st['energy_run_kwh'] == 0.75
    br2 = make_bridge(write=False)
    unit.energy = 1.25
    br2.poll_device(br2.devices[MAC])
    assert br2.client.last_json(f'{S}/state')['energy_total_kwh'] == 3.25


# ── raw debug topic ─────────────────────────────────────────────────────────

def test_raw_topic_off_by_default(unit, make_bridge):
    br = make_bridge()
    br.poll_device(br.devices[MAC])
    assert br.client.values(f'{S}/raw') == []


def test_raw_topic(unit, make_bridge):
    br = make_bridge(raw=True)
    rt = br.devices[MAC]
    br.poll_device(rt)
    raw = br.client.last_json(f'{S}/raw')
    assert raw['status']['airconStat'] and raw['blob']['segments'][0] == '80 20 9A 00'
    assert not any(r for t, _, r in br.client.pub if t == f'{S}/raw')
    br.apply_changes(rt, {'power': True})
    cmd = br.client.last_json(f'{S}/raw')['last_command']
    assert cmd['result'] == 0 and len(cmd['command'].split()) == 25


# ── polling ─────────────────────────────────────────────────────────────────

def test_offline_device_uses_short_timeout(unit, make_bridge):
    br = make_bridge()
    rt = br.devices[MAC]
    br.poll_device(rt)
    assert rt.client.timeout == br.config.bridge.command_timeout_seconds
    rt.consecutive_failures = 3
    br.poll_device(rt)
    assert rt.client.timeout == br._OFFLINE_TIMEOUT_SECONDS


def test_poll_all_runs_devices_in_parallel(make_bridge, monkeypatch):
    br = make_bridge()
    active, peak = [0], [0]
    lock = threading.Lock()

    def slow_poll(rt):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1

    for i in range(4):
        br.devices[f'X{i}'] = br.devices[MAC]
        br.registry.patch(f'X{i}', adopted=True)
    monkeypatch.setattr(br, 'poll_device', slow_poll)
    br.poll_all()
    assert peak[0] >= 4


# ── lifecycle ───────────────────────────────────────────────────────────────

def test_run_forever_subscriptions_health_and_shutdown(unit, make_bridge):
    br = make_bridge()
    thread = threading.Thread(target=br.run_forever)
    thread.start()
    time.sleep(0.3)
    br.on_connect(br.client, None, None, 0, None)
    assert {'mqtt4mhi/bridge/request/+', 'mqtt4mhi/+/set', 'mqtt4mhi/+/set/+', 'homeassistant/status'} <= set(br.client.subs)
    assert br.client.will == ('mqtt4mhi/bridge/availability', 'offline')
    health = json.loads(B.HEALTH_FILE.read_text())
    assert health['devices'] == 1
    br.stop_event.set()
    thread.join(5)
    assert br.client.last(f'{S}/availability') == 'offline'
    assert br.client.last('mqtt4mhi/bridge/availability') == 'offline'
    assert br.client.last_json('mqtt4mhi/bridge/info')['version'] == __version__


def test_legacy_topics_cleared_once(unit, make_bridge):
    br = make_bridge()
    br._clear_legacy_topics()
    cleared = {t for t, p, r in br.client.pub if p == '' and r}
    assert {f'{S}/state/power', f'{S}/state/power_consumption_w', f'{S}/firmware', f'{S}/enroll/result',
            'mqtt4mhi/registry/state', f'mqtt4mhi/registry/{MAC}/config',
            f'homeassistant/switch/mqtt4mhi_{MAC}_entrust/config',
            f'homeassistant/climate/mqtt4mhi_{MAC}_climate/config'} <= cleared
    assert f'{S}/state' not in cleared and f'{S}/availability' not in cleared
    br2 = make_bridge(write=False)
    br2._clear_legacy_topics()
    assert br2.client.pub == []
