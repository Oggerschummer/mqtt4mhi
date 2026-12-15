"""Configuration loader for mqtt4mhi.

Priority (highest → lowest):
  1. Environment variables  (names below)
  2. Config file            (--config path, default config.yaml)
  3. Built-in defaults

Environment variable reference
──────────────────────────────
MQTT_HOST                    MQTT broker hostname/IP          (required if no file)
MQTT_PORT                    MQTT broker port                 (default: 1883)
MQTT_USERNAME                MQTT username
MQTT_PASSWORD                MQTT password
MQTT_CLIENT_ID               MQTT client ID                   (default: mqtt4mhi)
MQTT_TOPIC_PREFIX            Base topic prefix                (default: mqtt4mhi)
MQTT_DISCOVERY_PREFIX        HA discovery prefix              (default: homeassistant)
MQTT_QOS                     QoS level 0/1/2                  (default: 1)
MQTT_DISCOVERY_MODE          device / component / off         (default: device)

BRIDGE_OPERATOR_ID           WF-RAC operator UUID             (auto-generated if blank)
BRIDGE_POLL_INTERVAL         Poll interval in seconds         (default: 30)
BRIDGE_COMMAND_TIMEOUT       Command timeout in seconds       (default: 10)
BRIDGE_PERSISTENCE_FILE      Path to registry file            (default: /data/registry.yaml)
BRIDGE_PUBLISH_RAW           true/false: <id>/raw debug topic (default: false)

DISCOVERY_ENABLED            true/false                       (default: true)
DISCOVERY_AUTO_ADOPT         true/false                       (default: true)
DISCOVERY_USE_MDNS           true/false: listen for mDNS      (default: true)
                             announcements instead of scanning the network
DISCOVERY_SCAN_SUBNETS       Comma-separated CIDRs            (default: 192.168.0.0/24,192.168.1.0/24)
DISCOVERY_SCAN_PORTS         Comma-separated ports            (default: 51443)
DISCOVERY_RESCAN_INTERVAL    Rescan interval in minutes       (default: 30)
DISCOVERY_CONNECT_TIMEOUT    TCP connect timeout in seconds   (default: 1.5)
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# ── helpers ──────────────────────────────────────────────────────────────

def _env(key: str, default: Any = None) -> Any:
    return os.environ.get(key, default)

def _bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in {'true', '1', 'yes', 'on'}

def _int(val: Any, default: int) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default

def _float(val: Any, default: float) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default

def _list_str(val: Any, default: list[str]) -> list[str]:
    if val is None:
        return default
    if isinstance(val, list):
        return [str(x) for x in val]
    return [x.strip() for x in str(val).split(',') if x.strip()]

def _list_int(val: Any, default: list[int]) -> list[int]:
    items = _list_str(val, [])
    if not items:
        return default
    return [int(x) for x in items]


def _discovery_mode(val: Any) -> str:
    if val is False:  # YAML reads a bare `off` as false
        return 'off'
    mode = str(val or 'device').strip().lower()
    if mode not in {'device', 'component', 'off'}:
        raise ValueError(f'MQTT_DISCOVERY_MODE must be device, component or off, not {val!r}')
    return mode


# ── dataclasses ───────────────────────────────────────────────────────────

@dataclass
class MqttConfig:
    host: str
    port: int = 1883
    username: str = ''
    password: str = ''
    client_id: str = 'mqtt4mhi'
    topic_prefix: str = 'mqtt4mhi'
    discovery_prefix: str = 'homeassistant'
    qos: int = 1
    # Home Assistant discovery: one message per device ('device'), one per
    # entity ('component') or none ('off').
    discovery_mode: str = 'device'


@dataclass
class DiscoveryConfig:
    enabled: bool = True
    auto_adopt: bool = True
    # Units announce themselves by mDNS (_beaver._tcp.local.); with this on,
    # no network scan runs and the scan settings below are not used.
    use_mdns: bool = True
    scan_subnets: list[str] = field(default_factory=lambda: ['192.168.0.0/24', '192.168.1.0/24'])
    scan_ports: list[int] = field(default_factory=lambda: [51443])
    connect_timeout_seconds: float = 1.5
    rescan_interval_minutes: int = 30


@dataclass
class BridgeConfig:
    poll_interval_seconds: int = 30
    command_timeout_seconds: int = 10
    publish_raw: bool = False
    operator_id: str = ''
    persistence_file: str = '/data/registry.yaml'
    auto_discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)


@dataclass
class DeviceConfig:
    id: str
    name: str
    ip: str
    port: int = 51443
    device_id: str = ''
    operator_id: str = ''
    manufacturer: str = 'Mitsubishi Heavy Industries'
    model: str = 'WF-RAC'
    area: str = ''


@dataclass
class AppConfig:
    mqtt: MqttConfig
    bridge: BridgeConfig


# ── loader ────────────────────────────────────────────────────────────────

def load_config(path: str | Path | None = None) -> AppConfig:
    """Load config from file (if it exists) then overlay environment variables.

    If *path* is given but the file does not exist and MQTT_HOST is set via
    env, the file is optional.  If neither file nor MQTT_HOST is available a
    ValueError is raised.
    """
    raw: dict[str, Any] = {}
    if path is not None:
        p = Path(path)
        if p.exists():
            raw = yaml.safe_load(p.read_text()) or {}

    mqtt_raw = raw.get('mqtt', {})
    bridge_raw = raw.get('bridge', {})
    discovery_raw = bridge_raw.get('auto_discovery') or {}

    persistence_file = str(
        _env('BRIDGE_PERSISTENCE_FILE')
        or bridge_raw.get('persistence_file')
        or '/data/registry.yaml'
    )

    operator_id = str(
        _env('BRIDGE_OPERATOR_ID')
        or bridge_raw.get('operator_id')
        or ''
    ).strip()
    if not operator_id:
        try:
            op_file = Path(persistence_file).with_name('operator_id.txt')
            if op_file.exists():
                operator_id = op_file.read_text().strip()
        except Exception:
            pass

    # ── MQTT ──────────────────────────────────────────────────────────────
    host = _env('MQTT_HOST') or mqtt_raw.get('host')
    if not host:
        raise ValueError(
            'MQTT broker host is required. Set MQTT_HOST env var or mqtt.host in config.yaml'
        )

    mqtt = MqttConfig(
        host=str(host),
        port=_int(_env('MQTT_PORT') or mqtt_raw.get('port'), 1883),
        username=str(_env('MQTT_USERNAME') or mqtt_raw.get('username') or ''),
        password=str(_env('MQTT_PASSWORD') or mqtt_raw.get('password') or ''),
        client_id=str(_env('MQTT_CLIENT_ID') or mqtt_raw.get('client_id') or 'mqtt4mhi'),
        topic_prefix=str(_env('MQTT_TOPIC_PREFIX') or mqtt_raw.get('topic_prefix') or 'mqtt4mhi').strip('/'),
        discovery_prefix=str(_env('MQTT_DISCOVERY_PREFIX') or mqtt_raw.get('discovery_prefix') or 'homeassistant').strip('/'),
        qos=_int(_env('MQTT_QOS') or mqtt_raw.get('qos'), 1),
        discovery_mode=_discovery_mode(_env('MQTT_DISCOVERY_MODE') or mqtt_raw.get('discovery_mode')),
    )

    # ── Discovery ─────────────────────────────────────────────────────────
    discovery = DiscoveryConfig(
        enabled=_bool(_env('DISCOVERY_ENABLED') if _env('DISCOVERY_ENABLED') else discovery_raw.get('enabled', True)),
        auto_adopt=_bool(_env('DISCOVERY_AUTO_ADOPT') if _env('DISCOVERY_AUTO_ADOPT') else discovery_raw.get('auto_adopt', True)),
        use_mdns=_bool(_env('DISCOVERY_USE_MDNS') if _env('DISCOVERY_USE_MDNS') else discovery_raw.get('use_mdns', True)),
        scan_subnets=_list_str(
            _env('DISCOVERY_SCAN_SUBNETS') or discovery_raw.get('scan_subnets'),
            ['192.168.0.0/24', '192.168.1.0/24']
        ),
        scan_ports=_list_int(
            _env('DISCOVERY_SCAN_PORTS') or discovery_raw.get('scan_ports'),
            [51443]
        ),
        connect_timeout_seconds=_float(
            _env('DISCOVERY_CONNECT_TIMEOUT') or discovery_raw.get('connect_timeout_seconds'), 1.5
        ),
        rescan_interval_minutes=_int(
            _env('DISCOVERY_RESCAN_INTERVAL') or discovery_raw.get('rescan_interval_minutes'), 30
        ),
    )

    # ── Bridge ────────────────────────────────────────────────────────────
    bridge = BridgeConfig(
        poll_interval_seconds=_int(_env('BRIDGE_POLL_INTERVAL') or bridge_raw.get('poll_interval_seconds'), 30),
        command_timeout_seconds=_int(_env('BRIDGE_COMMAND_TIMEOUT') or bridge_raw.get('command_timeout_seconds'), 10),
        publish_raw=_bool(_env('BRIDGE_PUBLISH_RAW') if _env('BRIDGE_PUBLISH_RAW') else bridge_raw.get('publish_raw', False)),
        operator_id=operator_id,
        persistence_file=persistence_file,
        auto_discovery=discovery,
    )

    return AppConfig(mqtt=mqtt, bridge=bridge)
