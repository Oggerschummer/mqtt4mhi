"""Home Assistant MQTT discovery payloads.

Two layouts, chosen with MQTT_DISCOVERY_MODE:

- ``device``: one retained message per device on
  ``<prefix>/device/<node_id>/config`` with all entities under ``cmps``.
- ``component``: one retained message per entity on
  ``<prefix>/<component>/<node_id>/<key>/config``.

All entities of an air conditioner read the single JSON document on
``<topic_prefix>/<id>/state`` (or ``/info``) through a ``value_template`` and
are available only while both the bridge and the device are online.
"""
from __future__ import annotations

from typing import Any

from . import __version__
from .wfrac import (
    FAN_OPTIONS,
    HVAC_MODE_OPTIONS,
    SETPOINT_MAX,
    SETPOINT_MIN,
    VANE_HORIZONTAL_OPTIONS,
    VANE_VERTICAL_OPTIONS,
)

ORIGIN = {
    'name': 'mqtt4mhi',
    'sw_version': __version__,
    'support_url': 'https://github.com/Oggerschummer/mqtt4mhi',
}

ON_OFF = {'payload_on': 'ON', 'payload_off': 'OFF', 'state_on': 'ON', 'state_off': 'OFF'}


def node_id(device_id: str) -> str:
    return f'mqtt4mhi_{device_id}'


def bridge_node_id(client_id: str) -> str:
    return f'mqtt4mhi_bridge_{client_id}'


def _tpl(field: str) -> str:
    return '{{ value_json.%s }}' % field


def _on_off_tpl(field: str) -> str:
    return "{{ 'ON' if value_json.%s else 'OFF' }}" % field


def _mac(mac: str) -> str:
    mac = (mac or '').replace(':', '').replace('-', '').lower()
    if len(mac) != 12:
        return ''
    return ':'.join(mac[i:i + 2] for i in range(0, 12, 2))


def aircon_components(base: str, bridge_avty: str) -> dict[str, dict[str, Any]]:
    """Entities of one air conditioner, keyed by a stable entity key."""
    state = f'{base}/state'
    info = f'{base}/info'
    avty = {
        'availability': [{'topic': bridge_avty}, {'topic': f'{base}/availability'}],
        'availability_mode': 'all',
    }

    def ent(platform: str, key: str, uid: str, **cfg: Any) -> dict[str, Any]:
        return {'platform': platform, 'unique_id': f'{uid}_{key}', **cfg}

    def sensor(key: str, uid: str, field: str, **cfg: Any) -> dict[str, Any]:
        return ent('sensor', key, uid, state_topic=state, value_template=_tpl(field), **avty, **cfg)

    return {
        'climate': lambda uid: ent(
            'climate', 'climate', uid, name=None, **avty,
            mode_command_topic=f'{base}/set/hvac_mode',
            mode_state_topic=state, mode_state_template=_tpl('hvac_mode'),
            modes=list(HVAC_MODE_OPTIONS),
            temperature_command_topic=f'{base}/set/target_temperature',
            temperature_state_topic=state, temperature_state_template=_tpl('target_temperature'),
            current_temperature_topic=state, current_temperature_template=_tpl('current_temperature'),
            fan_mode_command_topic=f'{base}/set/fan',
            fan_mode_state_topic=state, fan_mode_state_template=_tpl('fan'),
            fan_modes=list(FAN_OPTIONS),
            swing_mode_command_topic=f'{base}/set/vane_vertical',
            swing_mode_state_topic=state, swing_mode_state_template=_tpl('vane_vertical'),
            swing_modes=list(VANE_VERTICAL_OPTIONS),
            min_temp=SETPOINT_MIN, max_temp=SETPOINT_MAX, temp_step=0.5, precision=0.5,
            temperature_unit='C',
        ),
        'power': lambda uid: ent(
            'switch', 'power', uid, name='Power', icon='mdi:power', **avty, **ON_OFF,
            state_topic=state, value_template=_on_off_tpl('power'),
            command_topic=f'{base}/set/power',
        ),
        'auto_3d': lambda uid: ent(
            'switch', 'auto_3d', uid, name='3D auto', icon='mdi:axis-arrow', **avty, **ON_OFF,
            state_topic=state, value_template=_on_off_tpl('auto_3d'),
            command_topic=f'{base}/set/auto_3d',
        ),
        'vane_horizontal': lambda uid: ent(
            'select', 'vane_horizontal', uid, name='Horizontal vane', icon='mdi:arrow-left-right',
            **avty, state_topic=state, value_template=_tpl('vane_horizontal'),
            command_topic=f'{base}/set/vane_horizontal', options=list(VANE_HORIZONTAL_OPTIONS),
        ),
        'indoor_temperature': lambda uid: sensor(
            'indoor_temperature', uid, 'current_temperature', name='Indoor temperature',
            device_class='temperature', state_class='measurement', unit_of_measurement='°C',
        ),
        'outdoor_temperature': lambda uid: sensor(
            'outdoor_temperature', uid, 'outdoor_temperature', name='Outdoor temperature',
            device_class='temperature', state_class='measurement', unit_of_measurement='°C',
        ),
        'energy_run': lambda uid: sensor(
            'energy_run', uid, 'energy_run_kwh', name='Energy current run',
            device_class='energy', state_class='total_increasing', unit_of_measurement='kWh',
        ),
        'energy_total': lambda uid: sensor(
            'energy_total', uid, 'energy_total_kwh', name='Energy total',
            device_class='energy', state_class='total_increasing', unit_of_measurement='kWh',
        ),
        'error_code': lambda uid: sensor(
            'error_code', uid, 'error_code', name='Error code', icon='mdi:alert-circle-outline',
            entity_category='diagnostic',
        ),
        'firmware': lambda uid: ent(
            'sensor', 'firmware', uid, name='Firmware', icon='mdi:chip', entity_category='diagnostic',
            **avty, state_topic=info,
            value_template='{{ value_json.firm_type }} {{ value_json.wireless }}/{{ value_json.mcu }}',
            json_attributes_topic=info,
        ),
        'connectivity': lambda uid: ent(
            # Deliberately without availability: it must show the offline state.
            'binary_sensor', 'connectivity', uid, name='Connectivity', device_class='connectivity',
            entity_category='diagnostic', state_topic=f'{base}/availability',
            payload_on='online', payload_off='offline',
        ),
    }


AIRCON_KEYS = tuple(aircon_components('x', 'x').keys())
BRIDGE_KEYS = ('connectivity', 'version', 'scan')


def aircon_device(device: dict[str, Any], bridge_ident: str) -> dict[str, Any]:
    """HA device block for an air conditioner registry entry (+ live firmware)."""
    dev: dict[str, Any] = {
        'identifiers': [node_id(device['id'])],
        'name': device.get('name') or f"WF-RAC {device['id']}",
        'manufacturer': device.get('manufacturer') or 'Mitsubishi Heavy Industries',
        'model': device.get('model') or 'WF-RAC',
        'via_device': bridge_ident,
    }
    if device.get('firm_type'):
        dev['hw_version'] = device['firm_type']
    if device.get('wireless_ver') or device.get('mcu_ver'):
        dev['sw_version'] = f"{device.get('wireless_ver', '')}/{device.get('mcu_ver', '')}"
    if device.get('area'):
        dev['suggested_area'] = device['area']
    mac = _mac(device.get('mac', ''))
    if mac:
        dev['connections'] = [['mac', mac]]
    return dev


def aircon_messages(mode: str, discovery_prefix: str, base: str, bridge_avty: str,
                    device: dict[str, Any], bridge_ident: str) -> list[tuple[str, dict[str, Any]]]:
    """(topic, payload) pairs announcing one air conditioner."""
    uid = node_id(device['id'])
    dev = aircon_device(device, bridge_ident)
    cmps = {key: build(uid) for key, build in aircon_components(base, bridge_avty).items()}
    return _messages(mode, discovery_prefix, uid, dev, cmps)


def bridge_messages(mode: str, discovery_prefix: str, topic_prefix: str,
                    client_id: str) -> list[tuple[str, dict[str, Any]]]:
    uid = bridge_node_id(client_id)
    dev = {
        'identifiers': [uid],
        'name': 'mqtt4mhi Bridge',
        'manufacturer': 'mqtt4mhi',
        'model': 'WF-RAC MQTT bridge',
        'sw_version': __version__,
    }
    avty_topic = f'{topic_prefix}/bridge/availability'
    cmps = {
        'connectivity': {
            'platform': 'binary_sensor', 'unique_id': f'{uid}_connectivity', 'name': 'Connectivity',
            'device_class': 'connectivity', 'entity_category': 'diagnostic',
            'state_topic': avty_topic, 'payload_on': 'online', 'payload_off': 'offline',
        },
        'version': {
            'platform': 'sensor', 'unique_id': f'{uid}_version', 'name': 'Version',
            'entity_category': 'diagnostic', 'icon': 'mdi:tag',
            'state_topic': f'{topic_prefix}/bridge/info', 'value_template': _tpl('version'),
            'json_attributes_topic': f'{topic_prefix}/bridge/info',
            'availability_topic': avty_topic,
        },
        'scan': {
            'platform': 'button', 'unique_id': f'{uid}_scan', 'name': 'Scan for devices',
            'icon': 'mdi:magnify', 'command_topic': f'{topic_prefix}/bridge/request/scan',
            'payload_press': '{}', 'availability_topic': avty_topic,
        },
    }
    return _messages(mode, discovery_prefix, uid, dev, cmps)


def _messages(mode: str, discovery_prefix: str, uid: str, dev: dict[str, Any],
              cmps: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    if mode == 'device':
        payload = {
            'device': dev,
            'origin': ORIGIN,
            'components': cmps,
        }
        return [(f'{discovery_prefix}/device/{uid}/config', payload)]
    if mode == 'component':
        out = []
        for key, cfg in cmps.items():
            cfg = dict(cfg)
            platform = cfg.pop('platform')
            cfg.update({'device': dev, 'origin': ORIGIN})
            out.append((f'{discovery_prefix}/{platform}/{uid}/{key}/config', cfg))
        return out
    return []


def all_topics(discovery_prefix: str, uid: str, platforms: dict[str, str]) -> list[str]:
    """Every discovery topic a node may have used in either layout (for clearing)."""
    topics = [f'{discovery_prefix}/device/{uid}/config']
    topics += [f'{discovery_prefix}/{platform}/{uid}/{key}/config' for key, platform in platforms.items()]
    return topics


def aircon_platforms() -> dict[str, str]:
    return {key: build('x')['platform'] for key, build in aircon_components('x', 'x').items()}


def bridge_platforms() -> dict[str, str]:
    return {'connectivity': 'binary_sensor', 'version': 'sensor', 'scan': 'button'}


# Discovery topics of mqtt4mhi 1.x: <prefix>/<component>/mqtt4mhi_<id>_<key>/config
LEGACY_ENTITIES = (
    ('climate', 'climate'), ('sensor', 'indoor_temp'), ('sensor', 'outdoor_temp'),
    ('sensor', 'power_consumption'), ('sensor', 'error'), ('binary_sensor', 'availability'),
    ('switch', 'power'), ('switch', '3d_auto'), ('switch', 'entrust'), ('select', 'fan'),
    ('select', 'vane_vertical'), ('select', 'vane_horizontal'),
)


def legacy_topics(discovery_prefix: str, device_id: str) -> list[str]:
    return [f'{discovery_prefix}/{comp}/mqtt4mhi_{device_id}_{key}/config' for comp, key in LEGACY_ENTITIES]
