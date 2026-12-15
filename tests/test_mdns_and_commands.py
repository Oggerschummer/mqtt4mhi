"""2.2.0: mDNS discovery, discovery off the poll loop, stoppable scan, combined commands."""
import json
import threading
import time
import types

from conftest import MAC, flush
from mqtt4mhi import bridge as B
from mqtt4mhi import mdns as M
from mqtt4mhi.config import DiscoveryConfig, load_config
from mqtt4mhi.discovery import DeviceDiscovery

S = f'mqtt4mhi/{MAC}'


# ── combined commands ───────────────────────────────────────────────────────

def test_commands_within_delay_are_one_write(unit, make_bridge):
    br = make_bridge()
    br.poll_device(br.devices[MAC])
    # Home Assistant sends these as separate messages
    br.handle_message(f'{S}/set/hvac_mode', 'cool')
    br.handle_message(f'{S}/set/target_temperature', '23')
    br.handle_message(f'{S}/set/fan', 'low')
    flush(br)
    st = br.client.last_json(f'{S}/state')
    assert len(unit.sets) == 1
    assert st['mode'] == 'cool' and st['target_temperature'] == 23 and st['fan'] == 'low'


def test_later_value_for_same_field_wins(unit, make_bridge):
    br = make_bridge()
    br.handle_message(f'{S}/set/target_temperature', '20')
    br.handle_message(f'{S}/set/target_temperature', '24')
    flush(br)
    assert len(unit.sets) == 1 and br.client.last_json(f'{S}/state')['target_temperature'] == 24


def test_combined_command_is_sent_after_delay_without_flush(unit, make_bridge):
    br = make_bridge()
    br.handle_message(f'{S}/set/fan', 'high')
    br.handle_message(f'{S}/set/target_temperature', '22')
    deadline = time.time() + 3
    while not unit.sets and time.time() < deadline:
        time.sleep(0.05)
    br._commands.submit(lambda: None).result()
    assert len(unit.sets) == 1 and br.client.last_json(f'{S}/state')['fan'] == 'high'


def test_shutdown_sends_waiting_commands(unit, make_bridge):
    br = make_bridge()
    br.handle_message(f'{S}/set/power', 'OFF')
    br._shutdown()
    assert len(unit.sets) == 1


# ── discovery off the poll loop ─────────────────────────────────────────────

def test_rescan_runs_in_background_and_is_not_queued_twice(unit, make_bridge, monkeypatch):
    br = make_bridge(auto_discovery=True)
    release, calls = threading.Event(), []

    def slow_discover(force=False):
        calls.append(force)
        release.wait(5)

    monkeypatch.setattr(br, 'maybe_discover', slow_discover)
    br.last_discovery_scan = time.time() - 31 * 60
    started = time.time()
    br._maybe_rescan()          # returns while the scan runs
    br._maybe_rescan()          # one already running: nothing queued
    assert time.time() - started < 1
    release.set()
    flush(br)
    assert calls == [True]


def test_scan_stops_when_asked(monkeypatch):
    stop = threading.Event()
    scan = DeviceDiscovery(DiscoveryConfig(scan_subnets=['10.0.0.0/24']), 5, stop)
    probed = []

    def is_open(host, port):
        probed.append(host)
        stop.set()
        return False

    monkeypatch.setattr(scan, '_is_open', is_open)
    assert scan.scan() == []
    assert len(probed) < 254  # the rest was dropped


# ── mDNS ────────────────────────────────────────────────────────────────────

class FakeProber:
    def __init__(self, aircon_id=MAC):
        self.aircon_id = aircon_id
        self.calls = []

    def probe(self, host, port):
        self.calls.append((host, port))
        return {'id': f'wfrac_{host}', 'ip': host, 'port': port, 'device_id': self.aircon_id,
                'discovered': True, 'adopted': False, 'unlinked': False} if self.aircon_id else None


def _listener(prober, found):
    md = M.MdnsDiscovery(prober, found.append)
    md._zc = object()  # pretend to be running; no network
    return md


def test_mdns_announcement_is_probed_and_repeats_are_skipped():
    prober, found = FakeProber(), []
    md = _listener(prober, found)
    md._probe('10.0.0.9', 51443, False)
    md._probe('10.0.0.9', 51443, False)  # announced again a moment later
    assert prober.calls == [('10.0.0.9', 51443)] and found[0]['ip'] == '10.0.0.9'
    md._probe('10.0.0.9', 51443, True)   # answer to a query
    assert len(prober.calls) == 2


def test_mdns_module_without_aircon_id_is_not_reported():
    prober, found = FakeProber(aircon_id=''), []
    _listener(prober, found)._probe('10.0.0.9', 51443, False)
    assert prober.calls and found == []


def test_mdns_resolve_uses_ipv4_and_default_port(monkeypatch):
    prober, found = FakeProber(), []
    md = _listener(prober, found)
    info = types.SimpleNamespace(port=0, parsed_addresses=lambda version=None: ['10.0.0.42'])
    md._zc = types.SimpleNamespace(get_service_info=lambda t, n, timeout=0: info)
    md._resolve(M.SERVICE_TYPE, 'beaver-1._beaver._tcp.local.')
    assert prober.calls == [('10.0.0.42', M.DEFAULT_PORT)]
    assert md._known['beaver-1._beaver._tcp.local.'] == ('10.0.0.42', M.DEFAULT_PORT)


def test_mdns_handler_hands_over_and_ignores_removal():
    md = _listener(FakeProber(), [])
    submitted = []
    md._submit = lambda fn, *args: submitted.append(args)
    change = lambda name: types.SimpleNamespace(name=name)  # noqa: E731
    md._on_change(None, M.SERVICE_TYPE, 'a', change('Added'))
    md._on_change(None, M.SERVICE_TYPE, 'a', change('Updated'))
    md._on_change(None, M.SERVICE_TYPE, 'a', change('Removed'))
    assert submitted == [(M.SERVICE_TYPE, 'a'), (M.SERVICE_TYPE, 'a')]


def test_mdns_found_follows_ip_change(unit, make_bridge):
    br = make_bridge(auto_discovery=True, mdns=True)
    br.config.bridge.auto_discovery.auto_adopt = False
    br._on_mdns_found({'id': 'wfrac_10_0_0_88', 'ip': '10.0.0.88', 'port': 51443, 'device_id': MAC,
                       'discovered': True, 'adopted': False, 'unlinked': False})
    assert br.devices[MAC].client.ip == '10.0.0.88'
    assert br.registry.get(MAC)['name'] == 'Wohnzimmer' and br.registry.get('wfrac_10_0_0_88') is None
    assert any(d['id'] == MAC and d['ip'] == '10.0.0.88' for d in br.client.last_json('mqtt4mhi/bridge/devices'))


def test_scan_request_with_mdns_sends_query_and_no_network_scan(unit, make_bridge, monkeypatch):
    br = make_bridge(auto_discovery=True, mdns=True)
    queries = []
    fake = types.SimpleNamespace(query=lambda: queries.append(1), close=lambda: None)
    monkeypatch.setattr(br, '_mdns_listener', lambda: fake)
    monkeypatch.setattr(B, 'DeviceDiscovery', lambda *a: (_ for _ in ()).throw(AssertionError('network scan')))
    br.handle_message('mqtt4mhi/bridge/request/scan', '{}')
    flush(br)
    assert queries == [1] and json.loads(br.client.last('mqtt4mhi/bridge/response/scan'))['ok']
    assert br.client.last_json('mqtt4mhi/bridge/info')['use_mdns'] is True


def test_mdns_start_failure_is_logged_not_fatal(unit, make_bridge, monkeypatch, caplog):
    br = make_bridge(auto_discovery=True, mdns=True)

    def broken():
        raise OSError('no multicast')

    monkeypatch.setattr(br, '_mdns_listener', lambda: types.SimpleNamespace(query=broken))
    br.start_discovery()
    assert 'DISCOVERY_USE_MDNS=false' in caplog.text


def test_use_mdns_config(tmp_path, monkeypatch):
    cfg = tmp_path / 'c.yaml'
    cfg.write_text('mqtt:\n  host: x\n')
    assert load_config(str(cfg)).bridge.auto_discovery.use_mdns is True
    monkeypatch.setenv('DISCOVERY_USE_MDNS', 'false')
    assert load_config(str(cfg)).bridge.auto_discovery.use_mdns is False
