"""2.1.1: units that take no account (WF-RAC-HTTPS 025/200), scan timeouts, rescan interval 0."""
import logging
import time

import requests

from conftest import MAC, flush, registry_yaml
from mqtt4mhi.config import DiscoveryConfig
from mqtt4mhi.discovery import DeviceDiscovery

S = f'mqtt4mhi/{MAC}'


def _aws_unit(unit):
    unit.mcu, unit.wireless, unit.aws_only = '200', '025', True
    unit.accounts = ['app-uuid']
    return unit


def test_enroll_without_account_adopts_in_aws_mode(unit, make_bridge):
    _aws_unit(unit)
    br = make_bridge(registry=registry_yaml(id='wfrac_10_0_0_5', device_id='', aircon_id='', operator_id='',
                                            account_mode='', adopted=False, mac=''))
    assert br._auto_enroll('wfrac_10_0_0_5') == MAC
    rt = br.devices[MAC]
    assert rt.account_mode == 'aws' and br.registry.get(MAC)['account_mode'] == 'aws'
    br.apply_changes(rt, {'target_temperature': 23.0})
    write = unit.commands('setAirconStat')[-1]
    assert (write['apiVer'], write['operatorId']) == ('1.0', 'aws') and unit.c4 == 46
    assert br.client.last_json(f'{S}/info')['account_mode'] == 'aws'
    assert br.client.last_json(f'{S}/state')['target_temperature'] == 23.0


def test_refused_write_falls_back_to_aws_and_stays(unit, make_bridge):
    _aws_unit(unit)
    br = make_bridge()  # registered as v1 with own-uuid, which the unit does not know
    rt = br.devices[MAC]
    br.apply_changes(rt, {'power': True})
    assert rt.account_mode == 'aws' and unit.sets
    assert unit.commands('setAirconStat')[-1]['operatorId'] == 'aws'
    br.poll_device(rt)
    assert rt.account_mode == 'aws'
    br.apply_changes(rt, {'power': False})
    assert unit.commands('setAirconStat')[-1]['operatorId'] == 'aws'


def test_aws_mode_reads_keep_own_operator_id(unit, make_bridge):
    _aws_unit(unit)
    br = make_bridge(registry=registry_yaml(account_mode='aws', account_fallback=True))
    br.poll_device(br.devices[MAC])
    assert unit.commands('getAirconStat')[-1]['operatorId'] != 'aws'


def test_deregister_aws_sends_no_delete(unit, make_bridge):
    _aws_unit(unit)
    br = make_bridge(registry=registry_yaml(account_mode='aws', account_fallback=True))
    br.deregister_device(MAC)
    assert not unit.commands('deleteAccountInfo') and br.registry.get(MAC) is None


def test_read_result_1_with_state_is_not_a_warning(unit, make_bridge, caplog):
    _aws_unit(unit)
    br = make_bridge(registry=registry_yaml(account_mode='aws', account_fallback=True))
    with caplog.at_level(logging.DEBUG, logger='mqtt4mhi'):
        br.poll_device(br.devices[MAC])
    hits = [r for r in caplog.records if 'non-zero result for getAirconStat' in r.getMessage()]
    assert hits and all(r.levelno == logging.DEBUG for r in hits)


def test_rescan_interval_zero_disables_periodic_scan(unit, make_bridge, monkeypatch):
    br = make_bridge(auto_discovery=True)
    br.config.bridge.auto_discovery.rescan_interval_minutes = 0
    calls = []
    monkeypatch.setattr(br, 'maybe_discover', lambda force=False: calls.append(force))
    br.last_discovery_scan = time.time() - 10_000
    br._maybe_rescan()
    assert calls == []
    br.devices[MAC].consecutive_failures = 3  # the early rescan for lost devices stays
    br._maybe_rescan()
    assert calls == [True]


def test_probe_waits_command_timeout_for_the_answer(monkeypatch):
    seen = []

    class R:
        def json(self):
            return {'contents': {'airconId': 'AABB'}}

    monkeypatch.setattr(requests, 'post', lambda url, **kw: seen.append(kw['timeout']) or R())
    scan = DeviceDiscovery(DiscoveryConfig(connect_timeout_seconds=1.5), 10)
    assert scan._probe_device_info('10.0.0.1', 51443) == 'AABB'
    assert seen == [(1.5, 10.0)]
