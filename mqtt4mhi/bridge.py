"""MQTT bridge between WF-RAC air conditioners and an MQTT broker.

Topic layout (prefix = MQTT_TOPIC_PREFIX, default ``mqtt4mhi``)::

    <prefix>/bridge/availability        online|offline (last will)       retained
    <prefix>/bridge/info                bridge status JSON               retained
    <prefix>/bridge/devices             registry JSON array              retained
    <prefix>/bridge/request/<action>    scan|reannounce|adopt|unlink|relink|deregister|enroll
    <prefix>/bridge/response/<action>   {"ok": ..., "id": ..., "error": ...}
    <prefix>/<id>/availability          online|offline                   retained
    <prefix>/<id>/state                 unit state JSON (on change)      retained
    <prefix>/<id>/info                  diagnostics JSON (on change)     retained
    <prefix>/<id>/raw                   debug JSON per poll (opt-in)
    <prefix>/<id>/set                   JSON object with writable fields
    <prefix>/<id>/set/<field>           single value
"""
from __future__ import annotations

import json
import logging
import shutil
import signal
import threading
import time
import uuid as _uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

from . import __version__
from . import ha_discovery as ha
from .config import AppConfig, DeviceConfig
from .discovery import DeviceDiscovery
from .mdns import MdnsDiscovery
from .registry import REGISTRY_SCHEMA_VERSION, Registry, registry_device_from_dict
from .wfrac import (
    ACCOUNT_V1,
    ACCOUNT_V2,
    FAN_OPTIONS,
    HVAC_MODE_OPTIONS,
    MODE_OPTIONS,
    VANE_HORIZONTAL_OPTIONS,
    VANE_VERTICAL_OPTIONS,
    WRITE_REFUSALS,
    WFRACClient,
    account_mode_for,
    ACCOUNT_AWS,
    build_update,
    debug_blob,
    debug_command,
    extract_aircon_id,
    extract_firmware,
    extract_info,
    extract_mac,
    extract_operator_id,
    normalize_status,
    result_code,
)

_LOG = logging.getLogger(__name__)

# Heartbeat for the Docker healthcheck (app.py --healthcheck).
HEALTH_FILE = Path('/tmp/mqtt4mhi-health.json')

# Fields of <id>/state, in publishing order.
STATE_FIELDS = (
    'power', 'mode', 'hvac_mode', 'target_temperature', 'current_temperature',
    'outdoor_temperature', 'fan', 'vane_vertical', 'vane_horizontal', 'auto_3d',
    'error_code', 'energy_run_kwh', 'energy_total_kwh',
)
# Fields accepted on <id>/set and <id>/set/<field>.
WRITABLE_FIELDS = (
    'power', 'hvac_mode', 'mode', 'target_temperature', 'fan', 'vane_vertical',
    'vane_horizontal', 'auto_3d',
)
# Fields sent with every command (the unit takes a full state block).
COMMAND_FIELDS = ('power', 'mode', 'fan', 'vane_vertical', 'vane_horizontal', 'target_temperature', 'auto_3d')
# Registry fields published on bridge/devices.
PUBLIC_REGISTRY_FIELDS = (
    'id', 'name', 'ip', 'port', 'aircon_id', 'mac', 'model', 'area', 'discovered', 'adopted',
    'unlinked', 'account_mode', 'account_fallback', 'firm_type', 'wireless_ver', 'mcu_ver',
    'byte12_legacy',
)
REQUEST_ACTIONS = ('scan', 'reannounce', 'adopt', 'unlink', 'relink', 'deregister', 'enroll')

# Retained per-device topics of mqtt4mhi 1.x, cleared once on the first 2.x start.
LEGACY_DEVICE_TOPICS = (
    'firmware', 'enroll/result', 'command', 'ha/climate/set', 'ha/climate/mode/set',
    'ha/climate/temperature/set', 'ha/climate/fan_mode/set', 'ha/climate/swing_mode/set',
)
LEGACY_STATE_FIELDS = (
    'power', 'mode', 'hvac_mode', 'fan', 'target_temperature', 'vane_vertical',
    'vane_horizontal', '3d_auto', 'entrust', 'error', 'error_code', 'model_nr', 'vacant',
    'current_temperature', 'outdoor_temperature', 'power_consumption_w', 'aircon_id', 'led',
    'auto_heating', 'firmware_wireless', 'firmware_mcu', 'timezone', 'remote_list',
    'num_accounts', 'updated_by', 'ip', 'raw',
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {'on', 'true', '1', 'yes'}:
        return True
    if text in {'off', 'false', '0', 'no'}:
        return False
    raise ValueError(f'not a boolean: {value!r}')


def coerce_changes(changes: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate and normalise a set request. Returns (changes, errors)."""
    out: dict[str, Any] = {}
    errors: list[str] = []
    choices = {
        'mode': MODE_OPTIONS, 'fan': FAN_OPTIONS, 'vane_vertical': VANE_VERTICAL_OPTIONS,
        'vane_horizontal': VANE_HORIZONTAL_OPTIONS,
    }
    for key, value in changes.items():
        try:
            if key not in WRITABLE_FIELDS:
                raise ValueError('not writable')
            if key in ('power', 'auto_3d'):
                out[key] = _parse_bool(value)
            elif key == 'target_temperature':
                out[key] = float(value)
            elif key == 'hvac_mode':
                mode = str(value).strip().lower()
                if mode not in HVAC_MODE_OPTIONS:
                    raise ValueError(f'expected one of {HVAC_MODE_OPTIONS}')
                if mode == 'off':
                    out['power'] = False
                else:
                    out['power'] = True
                    out['mode'] = mode
            else:
                text = str(value).strip().lower()
                if text not in choices[key]:
                    raise ValueError(f'expected one of {choices[key]}')
                out[key] = text
        except (TypeError, ValueError) as exc:
            errors.append(f'{key}={value!r}: {exc}')
    return out, errors


class DeviceRuntime:
    def __init__(self, config: DeviceConfig, operator_id_global: str, timeout: int,
                 account_mode: str = '', mac: str = '', account_fallback: bool = False,
                 vane_horizontal_cmd: str = '', auto_3d_cmd: bool | None = None,
                 byte12_legacy: bool = False, energy_total_kwh: float = 0.0,
                 energy_run_last_kwh: float | None = None) -> None:
        self.config = config
        self.timeout = timeout
        self.operator_id_global = operator_id_global
        self.last_state: dict[str, Any] = {}
        # '' = not determined yet; the first poll decides and registers in that format.
        self.account_mode = account_mode
        self.mac = mac
        self.account_fallback = account_fallback
        # Serialises poll, command and re-configuration of this device across
        # threads (re-entrant: a command polls right after it).
        self.lock = threading.RLock()
        self.consecutive_failures = 0
        self.available: bool | None = None
        # Horizontal vane and 3D auto live in byte 12, which units on the
        # legacy bus report as a constant 1: remember what was commanded.
        self.vane_horizontal_cmd = vane_horizontal_cmd
        self.auto_3d_cmd = auto_3d_cmd
        self.byte12_legacy = byte12_legacy
        self.byte12_mismatches = 0
        self.energy_total_kwh = float(energy_total_kwh or 0.0)
        self.energy_run_last_kwh = energy_run_last_kwh
        # Last published payloads (publish on change) and debug data.
        self.published: dict[str, str] = {}
        self.last_command: dict[str, Any] | None = None
        # Commands arriving within MqttBridge._COMMAND_DELAY_SECONDS are combined
        # into one write (Home Assistant sends mode, setpoint and fan separately).
        self.pending_changes: dict[str, Any] = {}
        self.pending_timer: threading.Timer | None = None
        self.refresh_client(operator_id_global, timeout)

    def refresh_client(self, operator_id_global: str, timeout: int) -> None:
        operator_id = self.config.operator_id or operator_id_global
        self.client = WFRACClient(
            self.config.ip,
            self.config.port,
            self.config.device_id or self.config.id or 'probe',
            operator_id,
            timeout,
            account_mode=self.account_mode or ACCOUNT_V1,
            mac=self.mac,
        )


class MqttBridge:
    # A device is reported offline after this many failed polls in a row; the
    # same count triggers an early rescan (IP change), at most every
    # _EARLY_RESCAN_MIN_SECONDS.
    _UNREACHABLE_POLLS = 3
    _EARLY_RESCAN_MIN_SECONDS = 300
    # Request timeout while a device is offline, so it does not hold up a
    # poll round; the configured timeout applies again once it answers.
    _OFFLINE_TIMEOUT_SECONDS = 3
    # Devices polled in parallel per round.
    _POLL_WORKERS = 8
    # Commands for one device within this time go to the unit as one write.
    _COMMAND_DELAY_SECONDS = 0.3

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.registry = Registry(config.bridge.persistence_file)
        self.devices: dict[str, DeviceRuntime] = {}

        self._operator_id_generated = not bool(config.bridge.operator_id)
        self._operator_id = config.bridge.operator_id or str(_uuid.uuid4())
        if self._operator_id_generated:
            _LOG.warning('No operator_id configured; generated %s - will persist to data volume.',
                         self._operator_id)
            try:
                op_file = Path(self.config.bridge.persistence_file).with_name('operator_id.txt')
                op_file.parent.mkdir(parents=True, exist_ok=True)
                op_file.write_text(self._operator_id + '\n')
                _LOG.info('Persisted generated operator_id %s to %s', self._operator_id, op_file)
            except Exception as exc:
                _LOG.warning('Could not persist operator_id to data volume: %s', exc)
        else:
            _LOG.info('Bridge operator_id: %s', self._operator_id)

        self.stop_event = threading.Event()
        self.last_discovery_scan = 0.0
        self._discovery_lock = threading.Lock()
        # Bridge requests (scan, enroll, ...) can take seconds: run them off the
        # MQTT network thread, one at a time.
        self._requests = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mqtt4mhi-request')
        # Device commands: off the network thread too, in arrival order.
        self._commands = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mqtt4mhi-command')
        self._polls = ThreadPoolExecutor(max_workers=self._POLL_WORKERS, thread_name_prefix='mqtt4mhi-poll')
        # Network scans run here, so polling goes on while they take their time.
        self._discovery = ThreadPoolExecutor(max_workers=1, thread_name_prefix='mqtt4mhi-discovery')
        self._discovery_pending = None
        self._pending_lock = threading.Lock()
        # Scan results from the network scan and from mDNS are applied one at a time.
        self._found_lock = threading.Lock()
        self._mdns: MdnsDiscovery | None = None
        self.mqtt_connected = False

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.mqtt.client_id,
            clean_session=True,
        )
        if config.mqtt.username:
            self.client.username_pw_set(config.mqtt.username, config.mqtt.password)
        self.client.will_set(self.topic('bridge', 'availability'), payload='offline',
                             qos=config.mqtt.qos, retain=True)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message

    # ── helpers ───────────────────────────────────────────────────────────────

    def topic(self, *parts: str) -> str:
        return '/'.join([self.config.mqtt.topic_prefix.strip('/'), *[p.strip('/') for p in parts]])

    def _publish(self, topic: str, payload: Any, retain: bool = True):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload)
        return self.client.publish(topic, payload, retain=retain, qos=self.config.mqtt.qos)

    def _publish_if_changed(self, runtime: DeviceRuntime, key: str, payload: dict[str, Any],
                            force: bool = False) -> None:
        text = json.dumps(payload)
        if force or runtime.published.get(key) != text:
            runtime.published[key] = text
            self._publish(self.topic(runtime.config.id, key), text)

    def _set_available(self, runtime: DeviceRuntime, available: bool) -> None:
        if runtime.available is not available:
            runtime.available = available
            self._publish(self.topic(runtime.config.id, 'availability'), 'online' if available else 'offline')

    @property
    def _bridge_ident(self) -> str:
        return ha.bridge_node_id(self.config.mqtt.client_id)

    # ── registry → runtime ────────────────────────────────────────────────────

    def _load_registry_devices(self) -> None:
        for entry in self.registry.all():
            if not entry.get('adopted') or entry.get('unlinked'):
                continue
            device_id = entry.get('id')
            if not device_id or device_id in self.devices:
                continue
            self.devices[device_id] = self._runtime_from_entry(entry)

    def _runtime_from_entry(self, entry: dict[str, Any]) -> DeviceRuntime:
        return DeviceRuntime(
            self._cfg_from_entry(entry),
            self._operator_id,
            self.config.bridge.command_timeout_seconds,
            **self._runtime_kwargs(entry),
        )

    @staticmethod
    def _runtime_kwargs(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            'account_mode': entry.get('account_mode', '') or '',
            'mac': entry.get('mac', '') or entry.get('aircon_id', '') or '',
            'account_fallback': bool(entry.get('account_fallback', False)),
            'vane_horizontal_cmd': entry.get('vane_horizontal_cmd', '') or '',
            'auto_3d_cmd': {'on': True, 'off': False}.get(entry.get('auto_3d_cmd', '')),
            'byte12_legacy': bool(entry.get('byte12_legacy', False)),
            'energy_total_kwh': float(entry.get('energy_total_kwh') or 0.0),
            'energy_run_last_kwh': entry.get('energy_run_last_kwh'),
        }

    def _cfg_from_entry(self, entry: dict[str, Any]) -> DeviceConfig:
        mqtt_id = entry.get('aircon_id') or entry.get('device_id') or entry['id']
        return DeviceConfig(
            id=mqtt_id,
            name=entry.get('name') or f'WF-RAC {mqtt_id}',
            ip=entry['ip'],
            port=int(entry.get('port', 51443)),
            device_id=entry.get('device_id') or mqtt_id,
            operator_id=entry.get('operator_id', ''),
            manufacturer=entry.get('manufacturer', 'Mitsubishi Heavy Industries'),
            model=entry.get('model', 'WF-RAC'),
            area=entry.get('area', ''),
        )

    def _migrate_registry(self) -> None:
        """Upgrade registry entries written by 1.0.0 (schema_version 1).

        Backs the file up once, resets operator_id to the bridge's own id (1.0.0
        could have copied another client's id into it) and leaves account_mode
        undetermined so the first poll decides it from the firmware.
        """
        stale = [e for e in self.registry.all()
                 if int(e.get('schema_version', 1) or 1) < REGISTRY_SCHEMA_VERSION]
        if not stale:
            return
        path = self.registry.path
        backup = path.with_name(path.name + '.bak-1.0.0')
        try:
            if path.exists() and not backup.exists():
                shutil.copy2(path, backup)
                _LOG.info('Registry backup written to %s', backup)
        except Exception as exc:
            _LOG.warning('Could not back up registry to %s: %s', backup, exc)
        for entry in stale:
            changes: dict[str, Any] = {
                'schema_version': REGISTRY_SCHEMA_VERSION,
                'operator_id': self._operator_id,
                'account_mode': '',
                'account_fallback': False,
            }
            if not entry.get('mac'):
                changes['mac'] = entry.get('aircon_id', '') or ''
            self.registry.patch(entry['id'], **changes)
            _LOG.info('Registry entry %s migrated to schema %s (operator_id %s -> %s)', entry['id'],
                      REGISTRY_SCHEMA_VERSION, entry.get('operator_id') or '<empty>', self._operator_id)

    # ── lifecycle ─────────────────────────────────────────────────────────────

    def run_forever(self) -> None:
        self.registry.load()
        self._migrate_registry()
        self._load_registry_devices()
        _LOG.info('mqtt4mhi %s: broker=%s:%s devices=%s discovery=%s auto_discovery=%s',
                  __version__, self.config.mqtt.host, self.config.mqtt.port, list(self.devices),
                  self.config.mqtt.discovery_mode, self.config.bridge.auto_discovery.enabled)
        self.client.connect(self.config.mqtt.host, self.config.mqtt.port, 60)
        self.client.loop_start()
        self._clear_legacy_topics()
        self.publish_bridge_info()
        self.publish_devices()
        self.publish_all_discovery(force=True)
        self.start_discovery()
        self.write_health()
        try:
            signal.signal(signal.SIGTERM, lambda *_: self.stop_event.set())
        except ValueError:
            pass  # not in the main thread
        try:
            while not self.stop_event.is_set():
                self.poll_all()
                self._maybe_rescan()
                self.write_health()
                self.stop_event.wait(self.config.bridge.poll_interval_seconds)
        finally:
            self._shutdown()

    def poll_all(self) -> None:
        """Poll all active devices in parallel; return when every poll is done."""
        active = []
        for device_id, runtime in list(self.devices.items()):
            reg = self.registry.get(device_id) or {}
            if reg.get('adopted') and not reg.get('unlinked'):
                active.append(runtime)
        for future in [self._polls.submit(self.poll_device, rt) for rt in active]:
            try:
                future.result()
            except Exception as exc:  # poll_device handles its own errors
                _LOG.warning('Poll worker failed: %s', exc)

    def write_health(self) -> None:
        try:
            HEALTH_FILE.write_text(json.dumps({
                'ts': time.time(),
                'mqtt_connected': self.mqtt_connected,
                'poll_interval_seconds': self.config.bridge.poll_interval_seconds,
                'devices_online': sum(1 for rt in list(self.devices.values()) if rt.available),
                'devices': len(self.devices),
            }))
        except Exception as exc:
            _LOG.debug('Could not write %s: %s', HEALTH_FILE, exc)

    def _shutdown(self) -> None:
        _LOG.info('Stopping bridge; marking devices offline')
        self.stop_event.set()  # ends a running network scan early
        if self._mdns is not None:
            self._mdns.close()
        self._discovery.shutdown(wait=False, cancel_futures=True)
        self._requests.shutdown(wait=False, cancel_futures=True)
        self.flush_pending_commands()  # commands still waiting to be combined are sent
        self._polls.shutdown(wait=True, cancel_futures=True)
        self._commands.shutdown(wait=True, cancel_futures=False)
        infos = [self._publish(self.topic(device_id, 'availability'), 'offline') for device_id in list(self.devices)]
        infos.append(self._publish(self.topic('bridge', 'availability'), 'offline'))
        for info in infos:
            try:
                info.wait_for_publish(timeout=2)
            except Exception:
                pass
        self.client.disconnect()
        self.client.loop_stop()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        _LOG.info('Connected to MQTT broker: %s', reason_code)
        qos = self.config.mqtt.qos
        client.subscribe(self.topic('bridge', 'request', '+'), qos=qos)
        client.subscribe(self.topic('+', 'set'), qos=qos)
        client.subscribe(self.topic('+', 'set', '+'), qos=qos)
        if self.config.mqtt.discovery_mode != 'off':
            client.subscribe(f'{self.config.mqtt.discovery_prefix}/status', qos=qos)
        # Also after a reconnect: the broker may have published the last will.
        self._publish(self.topic('bridge', 'availability'), 'online')
        self.mqtt_connected = True

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.mqtt_connected = False
        if not self.stop_event.is_set():
            _LOG.warning('Disconnected from MQTT broker: %s (paho reconnects)', reason_code)

    def _clear_legacy_topics(self) -> None:
        """Remove retained topics of mqtt4mhi 1.x once (marker file in the data dir)."""
        marker = self.registry.path.with_name('.mqtt4mhi-2-topics-migrated')
        if marker.exists():
            return
        dp = self.config.mqtt.discovery_prefix
        ids = {e.get('aircon_id') or e.get('id') for e in self.registry.all()} | \
              {e.get('id') for e in self.registry.all()}
        count = 0
        for device_id in sorted(i for i in ids if i):
            topics = [self.topic(device_id, t) for t in LEGACY_DEVICE_TOPICS]
            topics += [self.topic(device_id, 'state', f) for f in LEGACY_STATE_FIELDS]
            topics += [self.topic(device_id, 'set', f) for f in ('power', 'mode', 'fan', 'target_temperature',
                                                                  'vane_vertical', 'vane_horizontal', '3d_auto', 'entrust')]
            topics += [self.topic('registry', device_id, 'config')]
            topics += ha.legacy_topics(dp, device_id)
            for t in topics:
                self._publish(t, '')
            count += len(topics)
        for t in (self.topic('registry', 'state'), self.topic('discovery', 'state')):
            self._publish(t, '')
            count += 1
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(_now_iso() + '\n')
        except Exception as exc:
            _LOG.warning('Could not write %s: %s', marker, exc)
        _LOG.info('Cleared %d retained topic(s) of mqtt4mhi 1.x', count)

    # ── bridge topics ─────────────────────────────────────────────────────────

    def publish_bridge_info(self) -> None:
        cfg = self.config.bridge.auto_discovery
        self._publish(self.topic('bridge', 'info'), {
            'version': __version__,
            'discovery_mode': self.config.mqtt.discovery_mode,
            'poll_interval_seconds': self.config.bridge.poll_interval_seconds,
            'auto_discovery': cfg.enabled,
            'auto_adopt': cfg.auto_adopt,
            'use_mdns': cfg.use_mdns,
            'scan_subnets': cfg.scan_subnets,
            'last_scan': (datetime.fromtimestamp(self.last_discovery_scan, timezone.utc).isoformat(timespec='seconds')
                          if self.last_discovery_scan else None),
            'devices': len(self.devices),
            'publish_raw': self.config.bridge.publish_raw,
        })

    def publish_devices(self) -> None:
        devices = [{k: e.get(k) for k in PUBLIC_REGISTRY_FIELDS} for e in self.registry.all()]
        self._publish(self.topic('bridge', 'devices'), devices)

    def _respond(self, action: str, ok: bool, device_id: str | None = None, **extra: Any) -> None:
        payload = {'ok': ok, **({'id': device_id} if device_id else {}), **extra}
        self._publish(self.topic('bridge', 'response', action), payload, retain=False)

    # ── incoming messages ─────────────────────────────────────────────────────

    def on_message(self, client, userdata, msg):
        try:
            self.handle_message(msg.topic, msg.payload.decode())
        except Exception as exc:
            _LOG.exception('Failed to handle MQTT message on %s: %s', msg.topic, exc)

    def handle_message(self, topic: str, payload: str) -> None:
        if topic == f'{self.config.mqtt.discovery_prefix}/status':
            if payload.strip().lower() == 'online':
                _LOG.info('Home Assistant came online; republishing discovery')
                self.publish_all_discovery(force=True)
            return
        parts = topic.split('/')
        prefix_parts = self.config.mqtt.topic_prefix.strip('/').split('/')
        if parts[:len(prefix_parts)] != prefix_parts:
            return
        rel = parts[len(prefix_parts):]

        if len(rel) == 3 and rel[:2] == ['bridge', 'request']:
            action = rel[2]
            if action not in REQUEST_ACTIONS:
                self._respond(action, False, error=f'unknown action; expected one of {list(REQUEST_ACTIONS)}')
                return
            self._requests.submit(self._run_request, action, payload)
            return
        if len(rel) < 2 or rel[0] == 'bridge' or rel[1] != 'set':
            return

        device_id = rel[0]
        runtime = self.devices.get(device_id)
        reg = self.registry.get(device_id) or {}
        if not runtime or not reg.get('adopted') or reg.get('unlinked'):
            _LOG.warning('Command for unknown or inactive device %s ignored', device_id)
            return
        if len(rel) == 2:
            try:
                requested = json.loads(payload)
            except json.JSONDecodeError:
                _LOG.warning('%s/set: payload is not JSON: %r', device_id, payload)
                return
            if not isinstance(requested, dict):
                _LOG.warning('%s/set: expected a JSON object, got %r', device_id, payload)
                return
        elif len(rel) == 3:
            requested = {rel[2]: payload.strip()}
        else:
            return
        changes, errors = coerce_changes(requested)
        for err in errors:
            _LOG.warning('%s/set: rejected %s', device_id, err)
        if not changes:
            return
        _LOG.info('Command for %s: %s', device_id, changes)
        self._queue_changes(runtime, changes)

    def _queue_changes(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        """Combine changes arriving within _COMMAND_DELAY_SECONDS into one write."""
        with self._pending_lock:
            runtime.pending_changes.update(changes)
            if runtime.pending_timer is None:
                timer = threading.Timer(self._COMMAND_DELAY_SECONDS, self._submit_pending, args=(runtime,))
                timer.daemon = True
                runtime.pending_timer = timer
                timer.start()

    def _submit_pending(self, runtime: DeviceRuntime) -> None:
        with self._pending_lock:
            changes, runtime.pending_changes = runtime.pending_changes, {}
            runtime.pending_timer = None
        if not changes:
            return
        try:
            self._commands.submit(self._apply_logged, runtime, changes)
        except RuntimeError:
            _LOG.warning('Command for %s dropped: bridge is stopping', runtime.config.id)

    def flush_pending_commands(self) -> None:
        """Send combined commands now instead of after the delay (shutdown, tests)."""
        for runtime in list(self.devices.values()):
            with self._pending_lock:
                timer = runtime.pending_timer
            if timer is not None:
                timer.cancel()
                self._submit_pending(runtime)

    def _apply_logged(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        try:
            self.apply_changes(runtime, changes)
        except Exception as exc:
            _LOG.warning('Command for %s failed: %s', runtime.config.id, exc)

    def _run_request(self, action: str, payload: str) -> None:
        device_id = ''
        text = payload.strip()
        if text:
            try:
                data = json.loads(text)
                device_id = str(data.get('id', '')) if isinstance(data, dict) else str(data)
            except json.JSONDecodeError:
                device_id = text
        try:
            if action == 'scan':
                self.maybe_discover(force=True)
                self._respond(action, True, found=len(self.registry.all()))
            elif action == 'reannounce':
                self.publish_all_discovery(force=True)
                self.publish_devices()
                self._respond(action, True)
            else:
                if not device_id:
                    raise ValueError('payload must be {"id": "<device id>"}')
                if not self.registry.get(device_id):
                    raise ValueError(f'unknown device {device_id}')
                if action == 'enroll':
                    new_id = self._auto_enroll(device_id)
                    self._respond(action, True, new_id)
                    return
                {'adopt': self.adopt_device, 'unlink': self.unlink_device, 'relink': self.relink_device,
                 'deregister': self.deregister_device}[action](device_id)
                self._respond(action, True, device_id)
        except Exception as exc:
            _LOG.warning('Request %s for %s failed: %s', action, device_id or '-', exc)
            self._respond(action, False, device_id or None, error=str(exc))

    # ── discovery scan ────────────────────────────────────────────────────────

    def start_discovery(self) -> None:
        """At start: listen for mDNS announcements, or scan when the registry has no active device."""
        cfg = self.config.bridge.auto_discovery
        if not cfg.enabled:
            return
        if cfg.use_mdns:
            try:
                self._mdns_listener().query()
                self.last_discovery_scan = time.time()
            except Exception as exc:
                _LOG.warning('mDNS discovery could not start (%s); set DISCOVERY_USE_MDNS=false '
                             'to scan the network instead', exc)
            return
        self._discover_in_background(force=False)

    def _mdns_listener(self) -> MdnsDiscovery:
        if self._mdns is None:
            prober = DeviceDiscovery(self.config.bridge.auto_discovery,
                                     self.config.bridge.command_timeout_seconds, self.stop_event)
            self._mdns = MdnsDiscovery(prober, self._on_mdns_found)
        return self._mdns

    def _on_mdns_found(self, item: dict[str, Any]) -> None:
        self._handle_found(item, self.config.bridge.auto_discovery)
        self.publish_devices()

    def _discover_in_background(self, force: bool) -> None:
        """Run maybe_discover on the discovery thread; a scan already queued or running is enough."""
        pending = self._discovery_pending
        if pending is not None and not pending.done():
            return
        try:
            self._discovery_pending = self._discovery.submit(self._discover_logged, force)
        except RuntimeError:
            pass  # stopping

    def _discover_logged(self, force: bool) -> None:
        try:
            self.maybe_discover(force=force)
        except Exception as exc:
            _LOG.warning('Discovery failed: %s', exc)

    def _maybe_rescan(self) -> None:
        """Search periodically, and early when an adopted device stays unreachable."""
        cfg = self.config.bridge.auto_discovery
        if not cfg.enabled:
            return
        elapsed = time.time() - self.last_discovery_scan
        lost = [rt.config.id for rt in list(self.devices.values())
                if rt.consecutive_failures >= self._UNREACHABLE_POLLS]
        if cfg.rescan_interval_minutes > 0 and elapsed >= cfg.rescan_interval_minutes * 60:
            _LOG.debug('Periodic discovery rescan')
        elif lost and elapsed >= self._EARLY_RESCAN_MIN_SECONDS:
            _LOG.info('Device(s) %s unreachable for %d polls; searching for new IPs', lost, self._UNREACHABLE_POLLS)
        else:
            return
        self._discover_in_background(force=True)

    def _find_registry_by_aircon_id(self, aircon_id: str):
        if not aircon_id:
            return None
        for entry in self.registry.all():
            if aircon_id in (entry.get('id'), entry.get('device_id'), entry.get('aircon_id')):
                return entry
        return None

    def _find_registry_by_ip(self, ip: str, port=None):
        if not ip:
            return None
        for entry in self.registry.all():
            if entry.get('ip') == ip and (port is None or int(entry.get('port', 51443)) == int(port)):
                return entry
        return None

    def maybe_discover(self, force: bool = False) -> None:
        cfg = self.config.bridge.auto_discovery
        if not cfg.enabled:
            return
        if cfg.use_mdns:
            # Units announce themselves; a query asks all of them to answer now.
            self.last_discovery_scan = time.time()
            self._mdns_listener().query()
            self.publish_bridge_info()
            return
        active = [e for e in self.registry.all() if e.get('adopted') and not e.get('unlinked')]
        if active and not force:
            _LOG.debug('Skipping startup scan; %d active device(s) in the registry', len(active))
            return
        if not force and time.time() - self.last_discovery_scan < cfg.rescan_interval_minutes * 60:
            return
        if not self._discovery_lock.acquire(blocking=False):
            _LOG.info('Discovery scan already running; skipping')
            return
        try:
            self._run_discovery(cfg)
        finally:
            self._discovery_lock.release()

    def _match_known(self, item: dict[str, Any]) -> dict[str, Any]:
        """Registry entry a scan result belongs to: by id, airconId, or IP when unambiguous."""
        aircon_id = item.get('device_id') or ''
        known = self.registry.get(item['id']) or self._find_registry_by_aircon_id(aircon_id)
        if known:
            return known
        by_ip = self._find_registry_by_ip(item.get('ip', ''), item.get('port'))
        if by_ip and (not aircon_id or not by_ip.get('aircon_id') or by_ip.get('aircon_id') == aircon_id):
            return by_ip
        return {}

    def _apply_new_address(self, device_id: str, ip: str, port: int) -> None:
        runtime = self.devices.get(device_id)
        if not runtime or (runtime.config.ip == ip and int(runtime.config.port) == int(port)):
            return
        _LOG.info('Device %s moved from %s:%s to %s:%s', device_id, runtime.config.ip, runtime.config.port, ip, port)
        with runtime.lock:
            runtime.config.ip = ip
            runtime.config.port = int(port)
            runtime.refresh_client(self._operator_id, self.config.bridge.command_timeout_seconds)
            runtime.consecutive_failures = 0

    def _run_discovery(self, cfg) -> None:
        self.last_discovery_scan = time.time()
        found = DeviceDiscovery(cfg, self.config.bridge.command_timeout_seconds, self.stop_event).scan()
        _LOG.info('Discovery finished; found %s host(s)', len(found))
        for item in found:
            if self.stop_event.is_set():
                return
            self._handle_found(item, cfg)
        self.publish_devices()
        self.publish_bridge_info()

    def _handle_found(self, item: dict[str, Any], cfg) -> None:
        """Apply one scan or mDNS result: follow a new IP, add a new unit, enroll it."""
        with self._found_lock:
            candidate_id = item['id']
            aircon_id = item.get('device_id') or ''
            known = self._match_known(item)
            known_id = known.get('id') if known else candidate_id
            if known:
                # Only address and identity come from the scan.
                merged = {
                    **known,
                    'id': known_id,
                    'ip': item.get('ip') or known.get('ip', ''),
                    'port': int(item.get('port') or known.get('port', 51443)),
                    'device_id': aircon_id or known.get('device_id', ''),
                    'aircon_id': aircon_id or known.get('aircon_id', ''),
                    'discovered': True,
                }
            else:
                _LOG.info('New WF-RAC discovered: ip=%s airconId=%s', item.get('ip'), aircon_id or '<none>')
                merged = {**item, 'device_id': aircon_id, 'aircon_id': aircon_id,
                          'schema_version': REGISTRY_SCHEMA_VERSION}
            self.registry.upsert(registry_device_from_dict(merged))
            if known:
                self._apply_new_address(known_id, merged['ip'], merged['port'])
            if known and candidate_id != known_id:
                self.registry.delete(candidate_id)
            if cfg.auto_adopt and not merged.get('adopted') and not merged.get('unlinked'):
                try:
                    self._auto_enroll(known_id)
                except Exception as exc:
                    _LOG.warning('Auto-enroll of %s failed: %s', known_id, exc)

    # ── device management ─────────────────────────────────────────────────────

    def _migrate_identity(self, old_id: str, aircon_id: str, operator_id: str, **account: Any) -> dict[str, Any]:
        old = self.registry.get(old_id) or {}
        new = self.registry.get(aircon_id) or {}
        merged = {
            **new,
            **old,
            'id': aircon_id,
            'name': old.get('name') or new.get('name') or f'WF-RAC {aircon_id}',
            'ip': old.get('ip') or new.get('ip', ''),
            'port': int(old.get('port') or new.get('port', 51443)),
            'device_id': aircon_id,
            'aircon_id': aircon_id,
            'operator_id': operator_id,
            'discovered': True,
            'adopted': True,
            'unlinked': False,
            'schema_version': REGISTRY_SCHEMA_VERSION,
            **account,
        }
        self.registry.upsert(registry_device_from_dict(merged))
        if old_id != aircon_id:
            self.devices.pop(old_id, None)
            self.registry.delete(old_id)
        return merged

    def _auto_enroll(self, device_id: str) -> str:
        """Register with the unit at a registry entry's address and adopt it. Returns its id."""
        entry = self.registry.get(device_id)
        if not entry:
            raise ValueError(f'unknown device {device_id}')
        ip = entry.get('ip')
        port = int(entry.get('port', 51443))
        _LOG.info('Enrolling %s at %s:%s', device_id, ip, port)
        timeout = max(int(self.config.bridge.command_timeout_seconds), 10)
        probe = WFRACClient(ip, port, '1234567890ABCDEF', self._operator_id, timeout)
        info_raw = probe.get_device_info()
        aircon_id = info_raw.get('contents', {}).get('airconId', '')
        mac = extract_mac(info_raw)
        if not aircon_id:
            aircon_id = extract_aircon_id(probe.get_status())
        if not aircon_id:
            raise ValueError('no airconId returned')
        mac = mac or aircon_id

        client = WFRACClient(ip, port, aircon_id, self._operator_id, timeout, mac=mac)
        raw = client.get_status()
        firmware = extract_firmware(raw)
        client.account_mode = account_mode_for((normalize_status(raw) or {}).get('model_nr'), firmware)
        code, used_mode, fallback = client.register(aircon_id)
        _LOG.info('Enroll %s: firmware=%s account management=%s result=%s%s', aircon_id, firmware,
                  used_mode, code, ' (fallback)' if fallback else '')
        if code != 0:
            # The unit takes no new accounts (WF-RAC-HTTPS 025/200: result 2
            # in V1 and V2). Reading works without one; writes are sent with
            # operatorId "aws", which such units accept unregistered.
            _LOG.warning('Enroll %s: updateAccountInfo refused with result %s; adopting without '
                         'account (account management "aws")', aircon_id, code)
            used_mode, fallback = ACCOUNT_AWS, True
        merged = self._migrate_identity(
            device_id, aircon_id, self._operator_id,
            mac=mac, account_mode=used_mode, account_fallback=fallback,
            firm_type=firmware['firm_type'], wireless_ver=firmware['wireless'], mcu_ver=firmware['mcu'],
        )
        runtime = self._runtime_from_entry(merged)
        self.devices[aircon_id] = runtime
        self.publish_discovery(runtime, force=True)
        self.poll_device(runtime)
        self.publish_devices()
        self.publish_bridge_info()
        _LOG.info('Enrolled %s -> %s (ip=%s)', device_id, aircon_id, ip)
        return aircon_id

    def adopt_device(self, device_id: str) -> None:
        entry = self.registry.get(device_id) or {}
        if not entry.get('account_mode') or device_id != (entry.get('aircon_id') or device_id):
            # Never registered with the unit (a scan candidate): enroll it.
            self._auto_enroll(device_id)
            return
        self.registry.patch(device_id, adopted=True, unlinked=False)
        self._activate(device_id)

    def relink_device(self, device_id: str) -> None:
        self.adopt_device(device_id)

    def _activate(self, device_id: str) -> None:
        if device_id not in self.devices:
            self.devices[device_id] = self._runtime_from_entry(self.registry.get(device_id))
        runtime = self.devices[device_id]
        runtime.available = None
        runtime.published.clear()
        self.publish_discovery(runtime, force=True)
        self.poll_device(runtime)
        self.publish_devices()

    def unlink_device(self, device_id: str) -> None:
        """Stop polling and remove the discovery entities; keep the registry entry."""
        self.registry.patch(device_id, adopted=False, unlinked=True)
        runtime = self.devices.pop(device_id, None)
        if runtime:
            with runtime.lock:
                pass
        self._publish(self.topic(device_id, 'availability'), 'offline')
        self.clear_discovery(device_id)
        self.publish_devices()

    def deregister_device(self, device_id: str) -> None:
        """Forget a device: unregister (V1 only), purge its retained topics, drop it from the registry."""
        entry = self.registry.get(device_id) or {}
        ip = entry.get('ip', '')
        aircon_id = entry.get('aircon_id') or entry.get('device_id') or device_id
        if entry.get('account_mode') == ACCOUNT_V2:
            # Under V2 every client (the official app included) shares the
            # unit's MAC as account; deleting it would log them all out.
            _LOG.info('deregister %s: account management V2, keeping the shared account', device_id)
        elif entry.get('account_mode') == ACCOUNT_AWS:
            _LOG.info('deregister %s: no account registered on the unit', device_id)
        elif ip:
            try:
                cli = WFRACClient(ip, int(entry.get('port', 51443)), aircon_id,
                                  entry.get('operator_id') or self._operator_id,
                                  self.config.bridge.command_timeout_seconds)
                _LOG.info('deleteAccountInfo result=%s for %s', cli.delete_account(aircon_id).get('result'), device_id)
            except Exception as exc:
                _LOG.warning('deleteAccountInfo failed for %s (%s); continuing with cleanup', device_id, exc)
        runtime = self.devices.pop(device_id, None)
        if runtime:
            with runtime.lock:  # wait for an in-flight poll/command
                pass
        for key in ('state', 'info', 'availability', 'set'):
            self._publish(self.topic(device_id, key), '')
        self.clear_discovery(device_id)
        self.registry.delete(device_id)
        self.publish_devices()
        self.publish_bridge_info()
        _LOG.info('Deregistered %s', device_id)

    # ── Home Assistant discovery ──────────────────────────────────────────────

    def publish_all_discovery(self, force: bool = False) -> None:
        mode = self.config.mqtt.discovery_mode
        dp = self.config.mqtt.discovery_prefix
        # Remove what the other layouts may have left behind.
        other = [m for m in ('device', 'component') if m != mode]
        stale = set(ha.all_topics(dp, self._bridge_ident, ha.bridge_platforms()))
        for runtime in list(self.devices.values()):
            stale |= set(ha.all_topics(dp, ha.node_id(runtime.config.id), ha.aircon_platforms()))
        keep: set[str] = set()
        if mode != 'off':
            keep = {t for t, _ in ha.bridge_messages(mode, dp, self.config.mqtt.topic_prefix, self.config.mqtt.client_id)}
            for runtime in list(self.devices.values()):
                keep |= {t for t, _ in self._aircon_messages(runtime)}
        if other or mode == 'off':
            for t in sorted(stale - keep):
                self._publish(t, '')
        if mode == 'off':
            return
        for t, payload in ha.bridge_messages(mode, dp, self.config.mqtt.topic_prefix, self.config.mqtt.client_id):
            self._publish(t, payload)
        for device_id, runtime in list(self.devices.items()):
            reg = self.registry.get(device_id) or {}
            if reg.get('adopted') and not reg.get('unlinked'):
                self.publish_discovery(runtime, force=force)

    def _aircon_messages(self, runtime: DeviceRuntime) -> list[tuple[str, dict[str, Any]]]:
        entry = dict(self.registry.get(runtime.config.id) or {})
        entry.update({'id': runtime.config.id, 'name': runtime.config.name, 'mac': runtime.mac or entry.get('mac', '')})
        return ha.aircon_messages(self.config.mqtt.discovery_mode, self.config.mqtt.discovery_prefix,
                                  self.topic(runtime.config.id), self.topic('bridge', 'availability'),
                                  entry, self._bridge_ident)

    def publish_discovery(self, runtime: DeviceRuntime, force: bool = False) -> None:
        if self.config.mqtt.discovery_mode == 'off':
            return
        messages = self._aircon_messages(runtime)
        text = json.dumps(messages)
        if not force and runtime.published.get('_discovery') == text:
            return
        runtime.published['_discovery'] = text
        for t, payload in messages:
            self._publish(t, payload)

    def clear_discovery(self, device_id: str) -> None:
        for t in ha.all_topics(self.config.mqtt.discovery_prefix, ha.node_id(device_id), ha.aircon_platforms()):
            self._publish(t, '')

    # ── commands ──────────────────────────────────────────────────────────────

    def apply_changes(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        with runtime.lock:
            self._apply_changes_locked(runtime, changes)

    def _apply_changes_locked(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        # Refresh from the unit right before building the command: it takes a
        # full state block, and the IR remote may have changed things.
        state = runtime.last_state or {}
        try:
            fresh = self._read_state(runtime, runtime.client.get_status())
            if fresh:
                runtime.last_state = state = fresh
            else:
                _LOG.warning('State refresh before command returned no state for %s; using cached state', runtime.config.id)
        except Exception as exc:
            _LOG.warning('State refresh before command failed for %s: %s; using cached state', runtime.config.id, exc)

        merged = dict(changes)
        for key in COMMAND_FIELDS:
            if key not in merged and key in state:
                merged[key] = state[key]
        self._remember_byte12_command(runtime, merged)
        payload = build_update(merged)
        payload['airconId'] = runtime.config.id
        _LOG.info('Sending to %s (%s): %s', runtime.config.id, runtime.config.ip, merged)
        result = runtime.client.set_status(payload)
        code = result_code(result)
        if code in WRITE_REFUSALS and self._recover_write(runtime, code):
            result = runtime.client.set_status(payload)
            code = result_code(result)
        if code != 0:
            _LOG.warning('setAirconStat for %s answered result %s', runtime.config.id, code)
        if self.config.bridge.publish_raw:
            runtime.last_command = {'ts': _now_iso(), 'fields': merged, 'result': code,
                                    **debug_command(payload['airconStat'])}
        self.poll_device(runtime)

    # ── account management ────────────────────────────────────────────────────

    def _set_account_mode(self, runtime: DeviceRuntime, mode: str, fallback: bool) -> None:
        runtime.account_mode = mode
        runtime.account_fallback = fallback
        runtime.client.account_mode = mode
        runtime.client.mac = runtime.mac
        self.registry.patch(runtime.config.id, account_mode=mode, account_fallback=fallback, mac=runtime.mac)

    def _ensure_mac(self, runtime: DeviceRuntime) -> str:
        if not runtime.mac:
            try:
                runtime.mac = extract_mac(runtime.client.get_device_info())
            except Exception as exc:
                _LOG.warning('getDeviceInfo for MAC failed on %s: %s', runtime.config.id, exc)
            runtime.mac = runtime.mac or runtime.config.id
        runtime.client.mac = runtime.mac
        return runtime.mac

    def _register(self, runtime: DeviceRuntime, mode: str, force_fallback: bool = False) -> bool:
        """Register in `mode` (with one try in the other format); True on result 0."""
        self._ensure_mac(runtime)
        runtime.client.account_mode = mode
        code, used_mode, fallback = runtime.client.register(runtime.config.id)
        if code != 0:
            _LOG.warning('Registration of %s as %s failed with result %s', runtime.config.id, mode, code)
            runtime.client.account_mode = runtime.account_mode or ACCOUNT_V1
            return False
        self._set_account_mode(runtime, used_mode, fallback or force_fallback)
        _LOG.info('Registered %s with account management %s%s', runtime.config.id, used_mode,
                  ' (fallback; firmware rule overridden)' if (fallback or force_fallback) else '')
        return True

    def _recover_write(self, runtime: DeviceRuntime, code: int | None) -> bool:
        """setAirconStat was refused (2/20): switch V1 -> V2 once, or register again.

        When the unit takes no registration at all, fall back to operatorId
        "aws" (account management "aws"). True when the write should be retried.
        """
        if runtime.account_mode == ACCOUNT_AWS:
            # E.g. after a firmware update to V2 (033/222 answers "aws" with
            # 20). V2 writes work there even when registration is refused.
            _LOG.warning('setAirconStat refused on %s with result %s (account management "aws"); '
                         'switching to V2', runtime.config.id, code)
            if not self._register(runtime, ACCOUNT_V2, force_fallback=True):
                self._ensure_mac(runtime)
                self._set_account_mode(runtime, ACCOUNT_V2, True)
            return True
        if runtime.client.account_mode != ACCOUNT_V2:
            _LOG.warning('setAirconStat refused on %s with result %s in V1 format; switching to V2',
                         runtime.config.id, code)
            ok = self._register(runtime, ACCOUNT_V2, force_fallback=True)
        else:
            _LOG.warning('setAirconStat refused on %s with result %s; registering again', runtime.config.id, code)
            ok = self._register(runtime, ACCOUNT_V2, force_fallback=runtime.account_fallback)
        if ok:
            return True
        _LOG.warning('Registration refused on %s; sending writes with operatorId "aws"', runtime.config.id)
        self._set_account_mode(runtime, ACCOUNT_AWS, True)
        return True

    def _follow_firmware(self, runtime: DeviceRuntime, raw: dict[str, Any], state: dict[str, Any]) -> None:
        """Track firmware; (re-)register when the account format it calls for changes."""
        firmware = extract_firmware(raw)
        entry = self.registry.get(runtime.config.id) or {}
        stored = {'firm_type': entry.get('firm_type', ''), 'wireless': entry.get('wireless_ver', ''),
                  'mcu': entry.get('mcu_ver', '')}
        if firmware != stored:
            if any(stored.values()):
                _LOG.info('Firmware of %s changed: %s -> %s', runtime.config.id, stored, firmware)
                if runtime.account_mode == ACCOUNT_AWS:
                    # "aws" was a workaround for the old firmware; after an
                    # update (e.g. 025/200 -> 033/222, V2) follow the rule again.
                    _LOG.info('Account management "aws" of %s dropped after firmware change', runtime.config.id)
                    runtime.account_fallback = False
            self.registry.patch(runtime.config.id, firm_type=firmware['firm_type'],
                                wireless_ver=firmware['wireless'], mcu_ver=firmware['mcu'])
            self.publish_discovery(runtime)  # sw/hw version in the device block
            self.publish_devices()
        if runtime.account_fallback and runtime.account_mode:
            desired = runtime.account_mode
        else:
            desired = account_mode_for(state.get('model_nr'), firmware)
        if desired != runtime.account_mode:
            _LOG.info('Account management for %s: %s -> %s (firmware %s)', runtime.config.id,
                      runtime.account_mode or '<undetermined>', desired, firmware)
            if not self._register(runtime, desired):
                # No retry on every poll; a refused write registers again.
                self._set_account_mode(runtime, desired, runtime.account_fallback)
            self.publish_devices()

    # ── polling and state ─────────────────────────────────────────────────────

    def poll_device(self, runtime: DeviceRuntime) -> None:
        with runtime.lock:
            if not any(rt is runtime for rt in list(self.devices.values())):
                return  # deregistered or replaced meanwhile
            self._poll_device_locked(runtime)

    def _poll_device_locked(self, runtime: DeviceRuntime) -> None:
        offline = runtime.consecutive_failures >= self._UNREACHABLE_POLLS
        runtime.client.timeout = (min(self._OFFLINE_TIMEOUT_SECONDS, self.config.bridge.command_timeout_seconds)
                                  if offline else self.config.bridge.command_timeout_seconds)
        try:
            raw = runtime.client.get_status()
            state = self._read_state(runtime, raw)
            mode_before = runtime.account_mode
            if state:
                self._follow_firmware(runtime, raw, state)
            # V1 only: if our own operator_id is no longer registered, use one
            # the unit knows. Skipped in the poll that just registered.
            if mode_before == ACCOUNT_V1 and runtime.account_mode == ACCOUNT_V1:
                contents = raw.get('contents', raw)
                remote_list = [e.strip() for e in (contents.get('remoteList') or []) if e and e.strip()]
                current = runtime.config.operator_id or self._operator_id
                learned = extract_operator_id(raw)
                if learned and current not in remote_list:
                    runtime.config.operator_id = learned
                    runtime.refresh_client(self._operator_id, self.config.bridge.command_timeout_seconds)
                    self.registry.patch(runtime.config.id, operator_id=learned)
            if state:
                runtime.last_state = state
                self._accumulate_energy(runtime, state)
                self.publish_state(runtime, state)
            self.publish_info(runtime, raw, state)
            if self.config.bridge.publish_raw:
                self.publish_raw(runtime, raw)
            runtime.consecutive_failures = 0
            self._set_available(runtime, True)
        except Exception as exc:
            runtime.consecutive_failures += 1
            _LOG.warning('Polling failed for %s (%d in a row): %s', runtime.config.id, runtime.consecutive_failures, exc)
            if runtime.consecutive_failures >= self._UNREACHABLE_POLLS:
                self._set_available(runtime, False)

    def _accumulate_energy(self, runtime: DeviceRuntime, state: dict[str, Any]) -> None:
        """Lifetime energy from the per-run counter (reset by the unit at power-on)."""
        value = state.get('energy_run_kwh')
        if value is None:
            return
        last = runtime.energy_run_last_kwh
        if last is None:
            delta = 0.0  # first value seen: start counting from here
        elif value >= last:
            delta = value - last
        else:
            delta = value  # new run started from 0
        if last != value or delta:
            runtime.energy_total_kwh = round(runtime.energy_total_kwh + delta, 2)
            runtime.energy_run_last_kwh = value
            self.registry.patch(runtime.config.id, energy_total_kwh=runtime.energy_total_kwh,
                                energy_run_last_kwh=value)

    @staticmethod
    def _bool(value: Any) -> bool:
        try:
            return _parse_bool(value)
        except ValueError:
            return False

    def _remember_byte12_command(self, runtime: DeviceRuntime, merged: dict[str, Any]) -> None:
        lr = str(merged.get('vane_horizontal', 'auto')).strip().lower()
        lr = lr if lr in VANE_HORIZONTAL_OPTIONS else 'auto'
        auto_3d = self._bool(merged.get('auto_3d', False))
        runtime.byte12_mismatches = 0
        if (lr, auto_3d) != (runtime.vane_horizontal_cmd, runtime.auto_3d_cmd):
            runtime.vane_horizontal_cmd, runtime.auto_3d_cmd = lr, auto_3d
            self.registry.patch(runtime.config.id, vane_horizontal_cmd=lr, auto_3d_cmd='on' if auto_3d else 'off')

    def _read_state(self, runtime: DeviceRuntime, raw: dict[str, Any]) -> dict[str, Any]:
        """Decode a status answer; fill in byte-12 fields legacy-bus units cannot report.

        Units on the legacy bus report byte 12 as a constant 1, so horizontal
        vane and 3D auto read back as auto/off whatever was set. When the
        readback disagrees with the last command twice in a row while byte 12
        is 1, the unit is treated as legacy and the commanded values are
        reported (and re-sent with the next command). Any other value of
        byte 12 proves the extended bus and clears the flag.
        """
        state = normalize_status(raw)
        if not state:
            return state
        b12 = state.pop('_byte12', None)
        has_cmd = bool(runtime.vane_horizontal_cmd) and runtime.auto_3d_cmd is not None
        mismatch = has_cmd and (state.get('vane_horizontal') != runtime.vane_horizontal_cmd
                                or bool(state.get('auto_3d')) != runtime.auto_3d_cmd)
        legacy = runtime.byte12_legacy
        if b12 is not None and b12 != 0x01:
            runtime.byte12_mismatches = 0
            legacy = False
        elif b12 == 0x01 and mismatch:
            runtime.byte12_mismatches += 1
            if runtime.byte12_mismatches >= 2:
                legacy = True
        elif not mismatch:
            runtime.byte12_mismatches = 0
        if legacy != runtime.byte12_legacy:
            runtime.byte12_legacy = legacy
            _LOG.info('%s: byte 12 %s; horizontal vane / 3D auto %s', runtime.config.id,
                      'is constant (legacy bus)' if legacy else 'is reported',
                      'taken from the last command' if legacy else 'read from the unit')
            self.registry.patch(runtime.config.id, byte12_legacy=legacy)
        if runtime.byte12_legacy and has_cmd:
            state['vane_horizontal'] = runtime.vane_horizontal_cmd
            state['auto_3d'] = runtime.auto_3d_cmd
        return state

    def public_state(self, runtime: DeviceRuntime, state: dict[str, Any]) -> dict[str, Any]:
        out = {k: state.get(k) for k in STATE_FIELDS if k in state}
        out['hvac_mode'] = state.get('mode', 'auto') if state.get('power') else 'off'
        out['energy_total_kwh'] = runtime.energy_total_kwh
        return {k: out.get(k) for k in STATE_FIELDS}

    def publish_state(self, runtime: DeviceRuntime, state: dict[str, Any]) -> None:
        self._publish_if_changed(runtime, 'state', self.public_state(runtime, state))

    def publish_info(self, runtime: DeviceRuntime, raw: dict[str, Any], state: dict[str, Any]) -> None:
        info = extract_info(raw)
        info.update({
            'ip': runtime.config.ip,
            'port': runtime.config.port,
            'mac': runtime.mac,
            'model': runtime.config.model,
            'model_nr': state.get('model_nr') if state else None,
            'vacant': state.get('vacant') if state else None,
            'account_mode': runtime.account_mode,
            'account_fallback': runtime.account_fallback,
            'byte12_legacy': runtime.byte12_legacy,
        })
        self._publish_if_changed(runtime, 'info', info)

    def publish_raw(self, runtime: DeviceRuntime, raw: dict[str, Any]) -> None:
        contents = raw.get('contents', raw)
        payload = {
            'ts': _now_iso(),
            'status': contents,
            'blob': debug_blob(contents.get('airconStat', '')) if contents.get('airconStat') else None,
            'last_command': runtime.last_command,
        }
        self._publish(self.topic(runtime.config.id, 'raw'), payload, retain=False)
