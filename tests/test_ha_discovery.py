"""Home Assistant discovery payloads in all three modes."""
import json

import pytest

from conftest import MAC
from mqtt4mhi import __version__
from mqtt4mhi import ha_discovery as HA
from mqtt4mhi import wfrac as W

S = f'mqtt4mhi/{MAC}'
DEVICE_TOPIC = f'homeassistant/device/mqtt4mhi_{MAC}/config'


def test_device_mode_message(unit, make_bridge):
    br = make_bridge(mode='device')
    br.publish_all_discovery(force=True)
    msg = br.client.last_json(DEVICE_TOPIC)
    assert set(msg['components']) == set(HA.AIRCON_KEYS)
    dev = msg['device']
    assert dev['identifiers'] == [f'mqtt4mhi_{MAC}'] and dev['name'] == 'Wohnzimmer'
    assert dev['suggested_area'] == 'WZ' and dev['via_device'] == 'mqtt4mhi_bridge_mqtt4mhi'
    assert dev['connections'] == [['mac', 'aa:bb:cc:dd:ee:ff']]
    assert msg['origin']['sw_version'] == __version__
    climate = msg['components']['climate']
    assert climate['modes'][0] == 'off' and climate['mode_command_topic'] == f'{S}/set/hvac_mode'
    assert climate['mode_state_template'] == '{{ value_json.hvac_mode }}'
    assert climate['swing_modes'] == W.VANE_VERTICAL_OPTIONS and climate['fan_modes'] == W.FAN_OPTIONS
    assert climate['availability_mode'] == 'all'
    assert [a['topic'] for a in climate['availability']] == ['mqtt4mhi/bridge/availability', f'{S}/availability']
    assert 'availability' not in msg['components']['connectivity']
    energy = msg['components']['energy_total']
    assert (energy['unit_of_measurement'], energy['state_class']) == ('kWh', 'total_increasing')
    assert len({c['unique_id'] for c in msg['components'].values()}) == len(HA.AIRCON_KEYS)
    bridge = br.client.last_json('homeassistant/device/mqtt4mhi_bridge_mqtt4mhi/config')
    assert bridge['components']['scan']['command_topic'] == 'mqtt4mhi/bridge/request/scan'
    assert br.client.last(f'homeassistant/climate/mqtt4mhi_{MAC}/climate/config') == ''  # other layout cleared


def test_unchanged_discovery_not_republished_but_on_ha_birth(unit, make_bridge):
    br = make_bridge()
    br.publish_all_discovery(force=True)
    count = len(br.client.pub)
    br.publish_discovery(br.devices[MAC])
    assert len(br.client.pub) == count
    br.handle_message('homeassistant/status', 'online')
    assert len(br.client.pub) > count


def test_templates_render_against_state_and_info(unit, make_bridge):
    jinja2 = pytest.importorskip('jinja2')
    br = make_bridge()
    br.publish_all_discovery(force=True)
    br.poll_device(br.devices[MAC])
    state, info = br.client.last_json(f'{S}/state'), br.client.last_json(f'{S}/info')
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    for key, cfg in br.client.last_json(DEVICE_TOPIC)['components'].items():
        source = info if cfg.get('state_topic', '').endswith('/info') else state
        for option, value in cfg.items():
            if isinstance(value, str) and '{{' in value:
                assert env.from_string(value).render(value_json=source) not in ('', 'None'), (key, option)


def test_component_mode(unit, make_bridge):
    br = make_bridge(mode='component')
    br.publish_all_discovery(force=True)
    climate = br.client.last_json(f'homeassistant/climate/mqtt4mhi_{MAC}/climate/config')
    assert 'platform' not in climate and climate['device']['identifiers'] == [f'mqtt4mhi_{MAC}']
    for key, platform in HA.aircon_platforms().items():
        assert br.client.last(f'homeassistant/{platform}/mqtt4mhi_{MAC}/{key}/config') not in (None, '')
    assert br.client.last(DEVICE_TOPIC) == ''


def test_off_mode(unit, make_bridge):
    br = make_bridge(mode='off')
    br.publish_all_discovery(force=True)
    assert all(p == '' for t, p, _ in br.client.pub if t.startswith('homeassistant/'))
    assert br.client.values(DEVICE_TOPIC) == ['']
    br.on_connect(br.client, None, None, 0, None)
    assert 'homeassistant/status' not in br.client.subs


def test_yaml_bare_off_is_off(tmp_path):
    from mqtt4mhi.config import load_config
    cfg = tmp_path / 'c.yaml'
    cfg.write_text('mqtt:\n  host: x\n  discovery_mode: off\n')
    assert load_config(str(cfg)).mqtt.discovery_mode == 'off'
    cfg.write_text('mqtt:\n  host: x\n  discovery_mode: bogus\n')
    with pytest.raises(ValueError):
        load_config(str(cfg))


def test_example_config_loads():
    from pathlib import Path
    from mqtt4mhi.config import load_config
    cfg = load_config(str(Path(__file__).resolve().parents[1] / 'config.example.yaml'))
    assert cfg.mqtt.discovery_mode == 'device' and cfg.bridge.auto_discovery.scan_ports == [51443]
