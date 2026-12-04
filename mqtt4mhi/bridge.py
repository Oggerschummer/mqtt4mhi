from __future__ import annotations

import json
import logging
import shutil
import signal
import threading
import time
import uuid as _uuid
from typing import Any

import paho.mqtt.client as mqtt

from .config import AppConfig, DeviceConfig
from .discovery import DeviceDiscovery
from .registry import REGISTRY_SCHEMA_VERSION, Registry, RegistryDevice, registry_device_from_dict
from .wfrac import (
    ACCOUNT_V1,
    ACCOUNT_V2,
    FAN_OPTIONS,
    VANE_HORIZONTAL_OPTIONS,
    VANE_VERTICAL_ALIASES,
    VANE_VERTICAL_OPTIONS,
    WRITE_REFUSALS,
    WFRACClient,
    account_mode_for,
    build_update,
    extract_aircon_id,
    extract_firmware,
    extract_mac,
    extract_operator_id,
    normalize_status,
    result_code,
)

_LOG = logging.getLogger(__name__)

STATE_FIELDS = (
    'power', 'mode', 'hvac_mode', 'fan', 'target_temperature', 'vane_vertical',
    'vane_horizontal', '3d_auto', 'entrust', 'error', 'error_code', 'model_nr',
    'vacant', 'current_temperature', 'outdoor_temperature', 'power_consumption_w',
    'aircon_id', 'led', 'auto_heating', 'firmware_wireless', 'firmware_mcu',
    'timezone', 'remote_list', 'num_accounts', 'updated_by', 'ip', 'raw',
)


class DeviceRuntime:
    def __init__(self, config: DeviceConfig, operator_id_global: str, timeout: int,
                 account_mode: str = '', mac: str = '', account_fallback: bool = False,
                 vane_horizontal_cmd: str = '', auto_3d_cmd: bool | None = None,
                 byte12_legacy: bool = False) -> None:
        self.config = config
        self.timeout = timeout
        self.operator_id_global = operator_id_global
        self.last_state: dict[str, Any] = {}
        # '' = not determined yet (e.g. entry migrated from 1.0.0); the first
        # poll decides and registers in that format.
        self.account_mode = account_mode
        self.mac = mac
        self.account_fallback = account_fallback
        # Serialises poll, command and re-configuration of this device across
        # the MQTT callback thread and the poll loop (re-entrant: a command
        # polls right after it).
        self.lock = threading.RLock()
        self.consecutive_failures = 0
        # Horizontal vane and 3D auto live in byte 12, which units on the
        # legacy bus report as a constant 1: remember what was commanded.
        self.vane_horizontal_cmd = vane_horizontal_cmd
        self.auto_3d_cmd = auto_3d_cmd
        self.byte12_legacy = byte12_legacy
        self.byte12_mismatches = 0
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
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.registry = Registry(config.bridge.persistence_file)
        self.devices: dict[str, DeviceRuntime] = {}

        self._operator_id_generated = not bool(config.bridge.operator_id)
        self._operator_id = config.bridge.operator_id or str(_uuid.uuid4())
        if self._operator_id_generated:
            _LOG.warning(
                'No operator_id configured; generated %s — will persist to data volume.',
                self._operator_id,
            )
            try:
                from pathlib import Path as _Path
                op_file = _Path(self.config.bridge.persistence_file).with_name('operator_id.txt')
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

        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=config.mqtt.client_id,
            clean_session=True,
        )
        if config.mqtt.username:
            self.client.username_pw_set(config.mqtt.username, config.mqtt.password)
        self.client.will_set(
            self.topic('bridge', 'availability'), payload='offline', qos=config.mqtt.qos, retain=True
        )
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def _load_registry_devices(self) -> None:
        for entry in self.registry.all():
            if not entry.get('adopted') or entry.get('unlinked'):
                continue
            device_id = entry.get('id')
            if not device_id or device_id in self.devices:
                continue
            runtime = DeviceRuntime(
                self._cfg_from_entry(entry),
                self._operator_id,
                self.config.bridge.command_timeout_seconds,
                **self._account_kwargs(entry),
            )
            self.devices[device_id] = runtime

    @staticmethod
    def _account_kwargs(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            'account_mode': entry.get('account_mode', '') or '',
            'mac': entry.get('mac', '') or entry.get('aircon_id', '') or '',
            'account_fallback': bool(entry.get('account_fallback', False)),
            'vane_horizontal_cmd': entry.get('vane_horizontal_cmd', '') or '',
            'auto_3d_cmd': {'on': True, 'off': False}.get(entry.get('auto_3d_cmd', '')),
            'byte12_legacy': bool(entry.get('byte12_legacy', False)),
        }

    def _migrate_registry(self) -> None:
        """Upgrade registry entries written by 1.0.0 (schema_version 1).

        - back up the registry file once (registry.yaml.bak-1.0.0)
        - operator_id: 1.0.0 copied the first remoteList entry into it, which can
          be the app's id or (after a firmware update) the unit's MAC. Reset it to
          the bridge's own operator_id; read commands keep using that.
        - account_mode stays '' so the first poll determines it from the
          firmware and registers once in that format.
        Topics and ids are unchanged.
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
            device_id = entry['id']
            old_op = entry.get('operator_id', '')
            changes: dict[str, Any] = {
                'schema_version': REGISTRY_SCHEMA_VERSION,
                'operator_id': self._operator_id,
                'account_mode': '',
                'account_fallback': False,
            }
            if not entry.get('mac'):
                changes['mac'] = entry.get('aircon_id', '') or ''
            self.registry.patch(device_id, **changes)
            _LOG.info('Registry entry %s migrated to schema %s (operator_id %s -> %s)',
                      device_id, REGISTRY_SCHEMA_VERSION, old_op or '<empty>', self._operator_id)

    def _cfg_from_entry(self, entry: dict[str, Any]) -> DeviceConfig:
        mqtt_id = entry.get('aircon_id') or entry.get('device_id') or entry['id']
        return DeviceConfig(
            id=mqtt_id,
            name=entry.get('name') or f'WF_RAC_{mqtt_id}',
            ip=entry['ip'],
            port=int(entry.get('port', 51443)),
            device_id=entry.get('device_id') or mqtt_id,
            operator_id=entry.get('operator_id', ''),
            manufacturer=entry.get('manufacturer', 'Mitsubishi Heavy Industries'),
            model=entry.get('model', 'WF-RAC'),
            area=entry.get('area', ''),
        )

    def topic(self, *parts: str) -> str:
        return '/'.join([self.config.mqtt.topic_prefix.strip('/'), *[p.strip('/') for p in parts]])

    def discovery_topic(self, component: str, object_id: str, suffix: str = 'config') -> str:
        return f'{self.config.mqtt.discovery_prefix}/{component}/{object_id}/{suffix}'

    def run_forever(self) -> None:
        self.registry.attach(self.client, self.config.mqtt.topic_prefix)
        self.registry.load()
        self._migrate_registry()
        self._load_registry_devices()
        _LOG.info(
            'Starting bridge; broker=%s:%s registry-devices=%s auto_discovery=%s',
            self.config.mqtt.host,
            self.config.mqtt.port,
            list(self.devices.keys()),
            self.config.bridge.auto_discovery.enabled,
        )
        self.client.connect(self.config.mqtt.host, self.config.mqtt.port, 60)
        self.client.loop_start()
        for device_id in self.devices:
            self.subscribe_device_topics(device_id)
        self.client.publish(self.topic('bridge', 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
        self.publish_registry_state()
        self.publish_all_discovery()
        self.maybe_discover()
        try:
            signal.signal(signal.SIGTERM, lambda *_: self.stop_event.set())
        except ValueError:
            pass  # not in the main thread
        try:
            while not self.stop_event.is_set():
                for device_id, runtime in list(self.devices.items()):
                    reg = self.registry.get(device_id) or {}
                    if not reg.get('adopted') or reg.get('unlinked'):
                        continue
                    self.poll_device(runtime)
                self._maybe_rescan()
                self.stop_event.wait(self.config.bridge.poll_interval_seconds)
        finally:
            _LOG.info('Stopping bridge; marking devices offline')
            infos = [self.client.publish(self.topic(device_id, 'availability'), 'offline',
                                         retain=True, qos=self.config.mqtt.qos)
                     for device_id in list(self.devices)]
            infos.append(self.client.publish(self.topic('bridge', 'availability'), 'offline',
                                             retain=True, qos=self.config.mqtt.qos))
            for info in infos:
                try:
                    info.wait_for_publish(timeout=2)
                except Exception:
                    pass
            self.client.disconnect()
            self.client.loop_stop()

    # A device unreachable for this many polls in a row triggers an early rescan
    # (e.g. its IP changed via DHCP), at most every _EARLY_RESCAN_MIN_SECONDS.
    _UNREACHABLE_POLLS = 3
    _EARLY_RESCAN_MIN_SECONDS = 300

    def _maybe_rescan(self) -> None:
        """Rescan periodically, and early when an adopted device stays unreachable."""
        cfg = self.config.bridge.auto_discovery
        if not cfg.enabled:
            return
        elapsed = time.time() - self.last_discovery_scan
        lost = [rt.config.id for rt in list(self.devices.values())
                if rt.consecutive_failures >= self._UNREACHABLE_POLLS]
        if elapsed >= cfg.rescan_interval_minutes * 60:
            _LOG.debug('Periodic discovery rescan')
        elif lost and elapsed >= self._EARLY_RESCAN_MIN_SECONDS:
            _LOG.info('Device(s) %s unreachable for %d polls; rescanning for new IPs',
                      lost, self._UNREACHABLE_POLLS)
        else:
            return
        self.maybe_discover(force=True)

    def _find_registry_by_aircon_id(self, aircon_id: str):
        """Return the first registry entry whose id, device_id, or aircon_id matches."""
        if not aircon_id:
            return None
        for entry in self.registry.all():
            if entry.get('id') == aircon_id or entry.get('device_id') == aircon_id or entry.get('aircon_id') == aircon_id:
                return entry
        return None

    def _find_registry_by_ip(self, ip: str, port=None):
        """Return the first registry entry matching ip (and optionally port)."""
        if not ip:
            return None
        for entry in self.registry.all():
            if entry.get('ip') == ip:
                if port is None or int(entry.get('port', 51443)) == int(port):
                    return entry
        return None

    def maybe_discover(self, force: bool = False) -> None:
        cfg = self.config.bridge.auto_discovery
        if not cfg.enabled:
            return

        active_registry = [
            entry for entry in self.registry.all()
            if entry.get('adopted') and not entry.get('unlinked')
        ]
        if active_registry and not force:
            _LOG.debug('Skipping discovery scan; %d active device(s) already loaded from registry', len(active_registry))
            return

        now = time.time()
        if not force and now - self.last_discovery_scan < cfg.rescan_interval_minutes * 60:
            return
        if not self._discovery_lock.acquire(blocking=False):
            _LOG.info('Discovery scan already running; skipping')
            return
        try:
            self._run_discovery(cfg)
        finally:
            self._discovery_lock.release()

    def _match_known(self, item: dict[str, Any]) -> dict[str, Any]:
        """Registry entry a scan result belongs to, or {}.

        By id, then by airconId, then by IP - the IP only when it cannot be a
        different unit (no airconId on one side, or the same one).
        """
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
        _LOG.info('Device %s moved from %s:%s to %s:%s', device_id,
                  runtime.config.ip, runtime.config.port, ip, port)
        with runtime.lock:
            runtime.config.ip = ip
            runtime.config.port = int(port)
            runtime.refresh_client(self._operator_id, self.config.bridge.command_timeout_seconds)
            runtime.consecutive_failures = 0
        reg = self.registry.get(device_id) or {}
        if reg.get('adopted') and not reg.get('unlinked'):
            self.publish_discovery(runtime)

    def _run_discovery(self, cfg) -> None:
        self.last_discovery_scan = time.time()
        _LOG.debug('Running discovery scan on subnets=%s', cfg.scan_subnets)
        found = DeviceDiscovery(cfg, self.config.bridge.command_timeout_seconds).scan()
        _LOG.info('Discovery finished; found %s host(s)', len(found))

        for item in found:
            candidate_id = item['id']
            aircon_id = item.get('device_id') or ''
            known = self._match_known(item)
            known_id = known.get('id') if known else candidate_id

            if known:
                _LOG.info(
                    'Known WF-RAC rediscovered: id=%s ip=%s airconId=%s',
                    known_id,
                    item.get('ip'),
                    aircon_id or '<none>',
                )
            else:
                _LOG.info(
                    'New WF-RAC discovered: id=%s ip=%s airconId=%s',
                    candidate_id,
                    item.get('ip'),
                    aircon_id or '<none>',
                )

            if known:
                # Only address and identity come from the scan; name, model,
                # area, operator_id and account data stay as registered.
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
                merged = {**item, 'device_id': aircon_id, 'aircon_id': aircon_id, 'schema_version': 2}
            self.registry.upsert(registry_device_from_dict(merged))
            if known:
                self._apply_new_address(known_id, merged['ip'], merged['port'])

            if known and candidate_id != known_id:
                self.registry.delete(candidate_id)

            if cfg.auto_adopt and not merged.get('adopted') and not merged.get('unlinked'):
                _LOG.debug('auto_adopt=true: enrolling %s', known_id)
                self._auto_enroll(known_id)

        self._clear_discovery_state()
        self.publish_registry_state()

    def _clear_discovery_state(self) -> None:
        """Discovery candidates are transient; do not retain them on MQTT."""
        self.client.publish(self.topic('discovery', 'state'), payload='', retain=True, qos=self.config.mqtt.qos)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        _LOG.info('Connected to MQTT broker: %s', reason_code)
        client.subscribe(self.topic('discovery', 'scan'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('discovery', 'reannounce'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('registry', 'get'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('+', 'adopt'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('+', 'unlink'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('+', 'relink'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('+', 'deregister'), qos=self.config.mqtt.qos)
        client.subscribe(self.topic('+', 'enroll'), qos=self.config.mqtt.qos)
        for device_id in self.devices:
            self.subscribe_device_topics(device_id)
            client.publish(self.topic(device_id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)

    def subscribe_device_topics(self, device_id: str) -> None:
        self.client.subscribe(self.topic(device_id, 'command'), qos=self.config.mqtt.qos)
        self.client.subscribe(self.topic(device_id, 'set', '+'), qos=self.config.mqtt.qos)
        self.client.subscribe(self.topic(device_id, 'set'), qos=self.config.mqtt.qos)
        self.client.subscribe(self.topic(device_id, 'ha', 'climate', 'set'), qos=self.config.mqtt.qos)
        self.client.subscribe(self.topic(device_id, 'ha', 'climate', '+', 'set'), qos=self.config.mqtt.qos)

    def on_message(self, client, userdata, msg):
        try:
            self.handle_message(msg.topic, msg.payload.decode())
        except Exception as exc:
            _LOG.exception('Failed to handle MQTT message on %s: %s', msg.topic, exc)

    def handle_message(self, topic: str, payload: str) -> None:
        parts = topic.split('/')
        prefix_parts = self.config.mqtt.topic_prefix.strip('/').split('/')
        if parts[:len(prefix_parts)] != prefix_parts:
            return
        rel = parts[len(prefix_parts):]

        if rel == ['discovery', 'scan']:
            self.maybe_discover(force=True)
            return
        if rel == ['discovery', 'reannounce']:
            _LOG.info('MQTT command: reannounce — republishing discovery for all adopted devices')
            self.publish_all_discovery()
            return
        if rel == ['registry', 'get']:
            self.publish_registry_state()
            return
        if len(rel) < 2:
            return

        device_id, action = rel[0], rel[1]
        if action == 'adopt' and self._truthy(payload):
            self.adopt_device(device_id)
            return
        if action == 'unlink' and self._truthy(payload):
            self.unlink_device(device_id)
            return
        if action == 'relink' and self._truthy(payload):
            self.relink_device(device_id)
            return
        if action == 'deregister' and self._truthy(payload):
            self.deregister_device(device_id)
            return
        if action == 'enroll':
            self._auto_enroll(device_id)
            return

        runtime = self.devices.get(device_id)
        reg = self.registry.get(device_id) or {}
        if not runtime or not reg.get('adopted') or reg.get('unlinked'):
            return

        if action == 'set' and len(rel) == 2:
            changes = json.loads(payload)
        elif action == 'command':
            changes = json.loads(payload)
        elif action == 'ha' and rel[2:] == ['climate', 'set']:
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                raw = str(payload).strip()
                low = raw.lower()
                parsed = None
                if low in {'heat', 'cool', 'dry', 'fan', 'fan_only'}:
                    parsed = {'mode': 'fan_only' if low == 'fan' else low}
                elif low == 'auto':
                    parsed = {'mode': 'auto'}
                elif low in set(FAN_OPTIONS[1:]) | {'powerful'}:
                    parsed = {'fan_mode': low}
                elif low in {'swing'} or low in VANE_VERTICAL_OPTIONS[1:]:
                    parsed = {'swing_mode': low}
                elif low in {'on'}:
                    parsed = {'power': True}
                elif low in {'off'}:
                    parsed = {'power': False}
                elif low in {'stop'}:
                    parsed = {'swing_mode': 'auto'}
                else:
                    try:
                        temp = float(raw)
                        parsed = {'temperature': temp}
                    except ValueError:
                        raise
            changes = self._translate_ha_climate(parsed)
        elif action == 'ha' and len(rel) == 5 and rel[2] == 'climate' and rel[4] == 'set' \
                and rel[3] in {'mode', 'temperature', 'fan_mode', 'swing_mode'}:
            # One command topic per attribute: a value like 'high' or 'auto'
            # is unambiguous here (fan vs. vane vs. mode).
            value: Any = payload.strip()
            if rel[3] == 'temperature':
                value = float(value)
            changes = self._translate_ha_climate({rel[3]: value})
        elif action == 'set' and len(rel) == 3:
            changes = {rel[2]: payload}
        else:
            return
        _LOG.info('MQTT command: device=%s action=%s rel=%s payload=%s -> changes=%s',
                  device_id, action, rel, payload, changes)
        self.apply_changes(runtime, changes)

    def _migrate_identity(self, old_id: str, aircon_id: str, operator_id: str,
                          **account: Any) -> dict[str, Any]:
        old = self.registry.get(old_id) or {}
        new = self.registry.get(aircon_id) or {}
        merged = {
            'id': aircon_id,
            'name': old.get('name') or new.get('name') or f'WF_RAC_{aircon_id}',
            'ip': old.get('ip') or new.get('ip', ''),
            'port': int(old.get('port') or new.get('port', 51443)),
            'device_id': aircon_id,
            'aircon_id': aircon_id,
            'operator_id': operator_id or old.get('operator_id', '') or new.get('operator_id', ''),
            'manufacturer': old.get('manufacturer') or new.get('manufacturer', 'Mitsubishi Heavy Industries'),
            'model': old.get('model') or new.get('model', 'WF-RAC'),
            'area': old.get('area') or new.get('area', ''),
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

    def _auto_enroll(self, device_id: str) -> None:
        entry = self.registry.get(device_id)
        if not entry:
            return
        ip = entry.get('ip')
        port = int(entry.get('port', 51443))
        operator_id = self._operator_id
        _LOG.info('=== Auto-enroll start for %s at %s:%s ===', device_id, ip, port)
        try:
            probe_timeout = max(int(self.config.bridge.command_timeout_seconds), 10)
            probe_client = WFRACClient(ip, port, '1234567890ABCDEF', operator_id, probe_timeout)
            info_raw = probe_client.get_device_info()
            aircon_id = info_raw.get('contents', {}).get('airconId', '')
            mac = extract_mac(info_raw)
            if not aircon_id:
                raw = probe_client.get_status()
                aircon_id = extract_aircon_id(raw)
            if not aircon_id:
                raise ValueError('no airconId returned')
            mac = mac or aircon_id

            reg_client = WFRACClient(ip, port, aircon_id, operator_id, probe_timeout, mac=mac)
            raw1 = reg_client.get_status()
            firmware = extract_firmware(raw1)
            mode = account_mode_for((normalize_status(raw1) or {}).get('model_nr'), firmware)
            reg_client.account_mode = mode
            code, used_mode, fallback = reg_client.register(aircon_id)
            _LOG.info('Enroll %s: firmware=%s account management=%s result=%s%s',
                      aircon_id, firmware, used_mode, code, ' (fallback)' if fallback else '')
            if code != 0:
                raise ValueError(f'updateAccountInfo refused with result {code}')
            raw2 = reg_client.get_status()
            learned_op = operator_id
            merged = self._migrate_identity(
                device_id, aircon_id, learned_op,
                mac=mac, account_mode=used_mode, account_fallback=fallback,
                firm_type=firmware['firm_type'], wireless_ver=firmware['wireless'],
                mcu_ver=firmware['mcu'],
            )
            runtime = DeviceRuntime(
                self._cfg_from_entry(merged),
                self._operator_id,
                self.config.bridge.command_timeout_seconds,
                **self._account_kwargs(merged),
            )
            self.publish_firmware(runtime, firmware)
            self.devices[aircon_id] = runtime
            self.subscribe_device_topics(aircon_id)
            self.publish_discovery(runtime)
            state = normalize_status(raw2)
            if state:
                runtime.last_state = state
                self.publish_state(runtime, state)
            self.client.publish(self.topic(aircon_id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
            self.client.publish(self.topic(aircon_id, 'enroll', 'result'), json.dumps({'ok': True, 'aircon_id': aircon_id, 'operator_id': learned_op, 'ip': ip}), retain=True, qos=self.config.mqtt.qos)
            self.publish_registry_state()
            self._clear_discovery_state()
            _LOG.info('=== Auto-enroll SUCCESS for %s -> %s (ip=%s) ===', device_id, aircon_id, ip)
        except Exception as exc:
            _LOG.warning('=== Auto-enroll FAILED for %s: %s ===', device_id, exc)
            self.client.publish(self.topic(device_id, 'enroll', 'result'), json.dumps({'ok': False, 'error': str(exc)}), retain=True, qos=self.config.mqtt.qos)

    def adopt_device(self, device_id: str) -> None:
        entry = self.registry.get(device_id)
        if not entry:
            raise ValueError(f'Unknown device for adopt: {device_id}')
        self.registry.patch(device_id, adopted=True, unlinked=False)
        if device_id not in self.devices:
            self._activate_device(device_id)
        self.publish_discovery(self.devices[device_id])
        self.client.publish(self.topic(device_id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
        self.publish_registry_state()

    def unlink_device(self, device_id: str) -> None:
        entry = self.registry.get(device_id)
        if not entry:
            return
        self.registry.patch(device_id, adopted=False, unlinked=True)
        self.client.publish(self.topic(device_id, 'availability'), 'offline', retain=True, qos=self.config.mqtt.qos)
        self.clear_discovery(device_id)
        self.publish_registry_state()

    def relink_device(self, device_id: str) -> None:
        entry = self.registry.get(device_id)
        if not entry:
            raise ValueError(f'Unknown device for relink: {device_id}')
        self.registry.patch(device_id, adopted=True, unlinked=False)
        if device_id not in self.devices:
            self._activate_device(device_id)
        self.publish_discovery(self.devices[device_id])
        self.client.publish(self.topic(device_id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
        self.publish_registry_state()

    def deregister_device(self, device_id: str) -> None:
        """
        Combined forget + deregister:
        1. Try deleteAccountInfo on the physical device (best-effort; device may be offline).
           Skipped under account management V2: the MAC account is shared with
           the official app and every other client.
        2. Purge ALL retained MQTT topics: state subtopics, availability, enroll/result,
           ha climate set, registry entry, all HA discovery topics.
        3. Remove from in-memory runtime and registry.
        Rediscovery and re-enroll remain possible at any time.
        """
        entry = self.registry.get(device_id)
        if not entry:
            _LOG.warning('deregister: unknown device %s — nothing to do', device_id)
            return
        ip          = entry.get('ip', '')
        port        = int(entry.get('port', 51443))
        aircon_id   = entry.get('aircon_id') or entry.get('device_id') or device_id
        operator_id = entry.get('operator_id') or self._operator_id
        _LOG.info('=== Deregister start: device=%s ip=%s aircon_id=%s ===', device_id, ip, aircon_id)
        # Step 1: best-effort physical deregistration
        if entry.get('account_mode') == ACCOUNT_V2:
            # Under V2 every client (the official app included) shares the
            # unit's MAC as account; deleting it would log them all out.
            _LOG.info('deregister: %s uses account management V2 - keeping the shared '
                      'account, skipping deleteAccountInfo', device_id)
        elif ip:
            try:
                from .wfrac import WFRACClient
                cli = WFRACClient(ip, port, aircon_id, operator_id,
                                  self.config.bridge.command_timeout_seconds)
                result = cli.delete_account(aircon_id)
                _LOG.info('deleteAccountInfo result=%s for %s', result.get('result'), device_id)
            except Exception as exc:
                _LOG.warning(
                    'deleteAccountInfo failed for %s (%s) — device may be offline; '
                    'continuing with MQTT and registry cleanup anyway',
                    device_id, exc,
                )
        else:
            _LOG.warning('deregister: no IP for %s — skipping physical deregistration', device_id)
        # Step 2/3: stop polling, wipe retained MQTT topics, remove from state.
        runtime = self.devices.pop(device_id, None)
        if runtime:
            with runtime.lock:  # wait for an in-flight poll/command
                pass
        self._purge_mqtt(device_id)
        self.registry.delete(device_id)
        self.publish_registry_state()
        _LOG.info('=== Deregister complete: device=%s ===', device_id)

    def _purge_mqtt(self, device_id: str) -> None:
        """Publish empty retained payload to every topic this device ever used."""
        prefix = self.config.mqtt.topic_prefix.strip('/')
        # State subtopics
        state_keys = [
            'state', 'availability', 'command', 'set',
            'enroll/result', 'ha/climate/set', 'firmware',
            'ha/climate/mode/set', 'ha/climate/temperature/set',
            'ha/climate/fan_mode/set', 'ha/climate/swing_mode/set',
        ]
        runtime = self.devices.get(device_id)
        fields = set(STATE_FIELDS) | set((runtime.last_state if runtime else {}).keys())
        state_keys += [f'state/{f}' for f in sorted(fields) if not f.startswith('_')]
        for key in state_keys:
            self.client.publish(self.topic(device_id, key), payload='', retain=True, qos=self.config.mqtt.qos)
        # Registry retained topic
        self.client.publish(f'{prefix}/registry/{device_id}/config', payload='', retain=True, qos=self.config.mqtt.qos)
        # HA Discovery topics
        self.clear_discovery(device_id)
        _LOG.info('Purged all retained MQTT topics for %s', device_id)

    def _activate_device(self, device_id: str) -> None:
        entry = self.registry.get(device_id)
        if not entry:
            return
        runtime = DeviceRuntime(
            self._cfg_from_entry(entry),
            self._operator_id,
            self.config.bridge.command_timeout_seconds,
            **self._account_kwargs(entry),
        )
        self.devices[device_id] = runtime
        self.subscribe_device_topics(device_id)

    def clear_discovery(self, device_id: str) -> None:
        for component, object_id in self._discovery_ids(device_id):
            self.client.publish(self.discovery_topic(component, object_id), payload='', retain=True, qos=self.config.mqtt.qos)

    @staticmethod
    def _discovery_ids(device_id: str) -> list[tuple[str, str]]:
        return [
            ('climate', f'mqtt4mhi_{device_id}_climate'),
            ('sensor', f'mqtt4mhi_{device_id}_indoor_temp'),
            ('sensor', f'mqtt4mhi_{device_id}_outdoor_temp'),
            ('sensor', f'mqtt4mhi_{device_id}_power_consumption'),
            ('sensor', f'mqtt4mhi_{device_id}_error'),
            ('binary_sensor', f'mqtt4mhi_{device_id}_availability'),
            ('switch', f'mqtt4mhi_{device_id}_power'),
            ('switch', f'mqtt4mhi_{device_id}_3d_auto'),
            ('switch', f'mqtt4mhi_{device_id}_entrust'),
            ('select', f'mqtt4mhi_{device_id}_fan'),
            ('select', f'mqtt4mhi_{device_id}_vane_vertical'),
            ('select', f'mqtt4mhi_{device_id}_vane_horizontal'),
        ]

    def publish_registry_state(self) -> None:
        self.client.publish(self.topic('registry', 'state'), json.dumps(self.registry.all()), retain=True, qos=self.config.mqtt.qos)

    def _translate_ha_climate(self, data: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if 'power' in data:
            out['power'] = data['power']
        if 'temperature' in data:
            out['target_temperature'] = data['temperature']
        if 'mode' in data:
            mode = str(data['mode']).lower()
            if mode == 'off':
                out['power'] = False
            else:
                out['power'] = True
                out['mode'] = mode
        if 'fan_mode' in data:
            out['fan'] = data['fan_mode']
        if 'swing_mode' in data:
            swing = str(data['swing_mode']).lower()
            swing = {'on': 'auto', 'swing': 'auto', 'off': 'auto', 'stop': 'auto'}.get(swing, swing)
            swing = VANE_VERTICAL_ALIASES.get(swing, swing)
            if swing in VANE_VERTICAL_OPTIONS:
                out['vane_vertical'] = swing
        return out

    def apply_changes(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        changes = dict(changes)
        if 'entrust' in changes:
            # 'entrust' is an alias of '3d_auto' (same bits on the wire).
            value = changes.pop('entrust')
            changes.setdefault('3d_auto', value)
        with runtime.lock:
            self._apply_changes_locked(runtime, changes)

    def _apply_changes_locked(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        # Always refresh from the physical device immediately before building an
        # outbound command. This avoids stale-state side effects when the unit
        # is also controlled by IR remotes or other controllers.
        state = runtime.last_state or {}
        try:
            raw = runtime.client.get_status()
            fresh_state = self._read_state(runtime, raw)
            if fresh_state:
                runtime.last_state = fresh_state
                state = fresh_state
                _LOG.debug('Refreshed live state before update for %s: %s', runtime.config.id, fresh_state)
            else:
                _LOG.warning('Live state refresh before update returned empty state for %s; falling back to cached state', runtime.config.id)
        except Exception as exc:
            _LOG.warning('Live state refresh before update failed for %s: %s; falling back to cached state', runtime.config.id, exc)

        merged = dict(changes)
        for key in ('power', 'mode', 'fan', 'vane_vertical', 'vane_horizontal', 'target_temperature', '3d_auto'):
            if key not in merged and key in state:
                merged[key] = state[key]
        _LOG.debug('Applying merged state overlay for %s: base=%s changes=%s merged=%s', runtime.config.id, state, changes, merged)
        self._remember_byte12_command(runtime, merged)
        payload = build_update(merged)
        payload['airconId'] = runtime.config.id
        _LOG.info('Applying state command to %s (ip=%s): %s', runtime.config.id, runtime.config.ip, merged)
        result = runtime.client.set_status(payload)
        code = result_code(result)
        _LOG.info('setAirconStat result for %s: %s', runtime.config.id, code)
        if code in WRITE_REFUSALS and self._recover_write(runtime, code):
            result = runtime.client.set_status(payload)
            _LOG.info('setAirconStat retry result for %s: %s', runtime.config.id, result_code(result))
        self.poll_device(runtime)

    def _set_account_mode(self, runtime: DeviceRuntime, mode: str, fallback: bool) -> None:
        runtime.account_mode = mode
        runtime.account_fallback = fallback
        runtime.client.account_mode = mode
        runtime.client.mac = runtime.mac
        self.registry.patch(runtime.config.id, account_mode=mode, account_fallback=fallback,
                            mac=runtime.mac)
        self.publish_registry_state()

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
        aircon_id = runtime.config.id
        code, used_mode, fallback = runtime.client.register(aircon_id)
        if code != 0:
            _LOG.warning('Registration of %s as %s failed with result %s', aircon_id, mode, code)
            runtime.client.account_mode = runtime.account_mode or ACCOUNT_V1
            return False
        self._set_account_mode(runtime, used_mode, fallback or force_fallback)
        _LOG.info('Registered %s with account management %s%s', aircon_id, used_mode,
                  ' (fallback; firmware rule overridden)' if (fallback or force_fallback) else '')
        return True

    def _recover_write(self, runtime: DeviceRuntime, code: int | None) -> bool:
        """setAirconStat was refused (2/20): switch V1 -> V2 once, or register again."""
        if runtime.client.account_mode != ACCOUNT_V2:
            _LOG.warning('setAirconStat refused on %s with result %s in V1 format; '
                         'switching to account management V2', runtime.config.id, code)
            # The firmware rule missed this unit: keep V2 regardless of it.
            return self._register(runtime, ACCOUNT_V2, force_fallback=True)
        _LOG.warning('setAirconStat refused on %s with result %s; registering again',
                     runtime.config.id, code)
        return self._register(runtime, ACCOUNT_V2, force_fallback=runtime.account_fallback)

    def _follow_firmware(self, runtime: DeviceRuntime, raw: dict[str, Any],
                         state: dict[str, Any]) -> None:
        """Track firmware; (re-)register when the account format it calls for changes."""
        firmware = extract_firmware(raw)
        entry = self.registry.get(runtime.config.id) or {}
        stored = {'firm_type': entry.get('firm_type', ''), 'wireless': entry.get('wireless_ver', ''),
                  'mcu': entry.get('mcu_ver', '')}
        if firmware != stored:
            if any(stored.values()):
                _LOG.info('Firmware of %s changed: %s -> %s', runtime.config.id, stored, firmware)
            self.registry.patch(runtime.config.id, firm_type=firmware['firm_type'],
                                wireless_ver=firmware['wireless'], mcu_ver=firmware['mcu'])
            self.publish_registry_state()
        if runtime.account_fallback and runtime.account_mode:
            desired = runtime.account_mode
        else:
            desired = account_mode_for(state.get('model_nr'), firmware)
        if desired != runtime.account_mode:
            _LOG.info('Account management for %s: %s -> %s (firmware %s)', runtime.config.id,
                      runtime.account_mode or '<undetermined>', desired, firmware)
            if not self._register(runtime, desired):
                # Do not retry on every poll; a refused write triggers
                # registration again (_recover_write).
                self._set_account_mode(runtime, desired, runtime.account_fallback)
        self.publish_firmware(runtime, firmware)

    def publish_firmware(self, runtime: DeviceRuntime, firmware: dict[str, str]) -> None:
        payload = {
            **firmware,
            'account_mode': runtime.account_mode,
            'account_fallback': runtime.account_fallback,
        }
        self.client.publish(self.topic(runtime.config.id, 'firmware'), json.dumps(payload),
                            retain=True, qos=self.config.mqtt.qos)

    def poll_device(self, runtime: DeviceRuntime) -> None:
        with runtime.lock:
            if not any(rt is runtime for rt in list(self.devices.values())):
                return  # deregistered or replaced meanwhile
            self._poll_device_locked(runtime)

    def _poll_device_locked(self, runtime: DeviceRuntime) -> None:
        try:
            raw = runtime.client.get_status()
            state = self._read_state(runtime, raw)
            mode_before = runtime.account_mode
            if state:
                self._follow_firmware(runtime, raw, state)
            # V1 only: if our own operator_id is no longer registered, use one
            # the unit knows. Under V2 the list holds the shared MAC account,
            # and reads keep our own operator_id. Skipped in the poll that just
            # registered: this answer predates the registration.
            if mode_before == ACCOUNT_V1 and runtime.account_mode == ACCOUNT_V1:
                contents = raw.get('contents', raw)
                remote_list = [e.strip() for e in (contents.get('remoteList') or []) if e and e.strip()]
                current = runtime.config.operator_id or self._operator_id
                learned_operator_id = extract_operator_id(raw)
                if learned_operator_id and current not in remote_list:
                    runtime.config.operator_id = learned_operator_id
                    runtime.refresh_client(self._operator_id, self.config.bridge.command_timeout_seconds)
                    self.registry.patch(runtime.config.id, operator_id=learned_operator_id)
                    self.publish_registry_state()
            runtime.last_state = state
            self.publish_state(runtime, state)
            runtime.consecutive_failures = 0
            self.client.publish(self.topic(runtime.config.id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
        except Exception as exc:
            runtime.consecutive_failures += 1
            _LOG.warning('Polling failed for %s (%d in a row): %s',
                         runtime.config.id, runtime.consecutive_failures, exc)
            if runtime.consecutive_failures == self._UNREACHABLE_POLLS:
                self.client.publish(self.topic(runtime.config.id, 'availability'), 'offline', retain=True, qos=self.config.mqtt.qos)

    @staticmethod
    def _bool(value: Any) -> bool:
        if isinstance(value, str):
            return value.strip().lower() in {'true', '1', 'on', 'yes'}
        return bool(value)

    def _remember_byte12_command(self, runtime: DeviceRuntime, merged: dict[str, Any]) -> None:
        lr = str(merged.get('vane_horizontal', 'auto')).strip().lower()
        lr = lr if lr in VANE_HORIZONTAL_OPTIONS else 'auto'
        auto_3d = self._bool(merged.get('3d_auto', False))
        runtime.byte12_mismatches = 0
        if (lr, auto_3d) != (runtime.vane_horizontal_cmd, runtime.auto_3d_cmd):
            runtime.vane_horizontal_cmd, runtime.auto_3d_cmd = lr, auto_3d
            self.registry.patch(runtime.config.id, vane_horizontal_cmd=lr,
                                auto_3d_cmd='on' if auto_3d else 'off')

    def _read_state(self, runtime: DeviceRuntime, raw: dict[str, Any]) -> dict[str, Any]:
        """Decode a status answer; fill in byte-12 fields the unit cannot report.

        Units on the legacy bus report byte 12 as a constant 1, so horizontal
        vane and 3D auto read back as auto/off whatever was set. When the
        readback disagrees with the last command twice in a row while byte 12
        is 1, the unit is treated as legacy and the commanded values are
        reported (and re-sent with the next command) instead. Any other value
        of byte 12 proves the extended bus and clears the flag.
        """
        state = normalize_status(raw)
        if not state:
            return state
        b12 = state.pop('_byte12', None)
        has_cmd = bool(runtime.vane_horizontal_cmd) and runtime.auto_3d_cmd is not None
        mismatch = has_cmd and (state.get('vane_horizontal') != runtime.vane_horizontal_cmd
                                or bool(state.get('3d_auto')) != runtime.auto_3d_cmd)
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
            state['3d_auto'] = state['entrust'] = runtime.auto_3d_cmd
        return state

    def publish_state(self, runtime: DeviceRuntime, state: dict[str, Any]) -> None:
        device_id = runtime.config.id
        state = {k: v for k, v in state.items() if not k.startswith('_')}
        state['ip'] = runtime.config.ip
        if 'power' in state:
            state['hvac_mode'] = state.get('mode', 'auto') if state['power'] else 'off'
        self.client.publish(self.topic(device_id, 'state'), json.dumps(state), retain=True, qos=self.config.mqtt.qos)
        for key, value in state.items():
            if key == 'raw' and not self.config.bridge.publish_raw_attributes:
                continue
            payload = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
            self.client.publish(self.topic(device_id, 'state', key), payload, retain=True, qos=self.config.mqtt.qos)

    def publish_all_discovery(self) -> None:
        for device_id, runtime in self.devices.items():
            reg = self.registry.get(device_id) or {}
            if reg.get('adopted') and not reg.get('unlinked'):
                self.publish_discovery(runtime)

    def publish_discovery(self, runtime: DeviceRuntime) -> None:
        d = runtime.config
        base = self.topic(d.id)
        device_info = {
            'identifiers': [f'mqtt4mhi_{d.id}'],
            'manufacturer': d.manufacturer,
            'model': d.model,
            'name': d.name,
            'configuration_url': f'http://{d.ip}:{d.port}',
            'suggested_area': d.area,
        }
        # Available only while both the bridge and the device are online.
        availability = {
            'availability': [{'topic': self.topic('bridge', 'availability')},
                             {'topic': f'{base}/availability'}],
            'availability_mode': 'all',
        }
        climate = {
            'name': d.name,
            'uniq_id': f'mqtt4mhi_{d.id}_climate',
            'dev': device_info,
            **availability,
            'mode_cmd_t': f'{base}/ha/climate/mode/set',
            'mode_stat_t': f'{base}/state/hvac_mode',
            'temp_cmd_t': f'{base}/ha/climate/temperature/set',
            'temp_stat_t': f'{base}/state/target_temperature',
            'curr_temp_t': f'{base}/state/current_temperature',
            'fan_mode_cmd_t': f'{base}/ha/climate/fan_mode/set',
            'fan_mode_stat_t': f'{base}/state/fan',
            'swing_mode_cmd_t': f'{base}/ha/climate/swing_mode/set',
            'swing_mode_stat_t': f'{base}/state/vane_vertical',
            'json_attr_t': f'{base}/state',
            'temp_unit': 'C',
            'min_temp': 18,
            'max_temp': 30,
            'temp_step': 0.5,
            'modes': ['off', 'auto', 'heat', 'cool', 'dry', 'fan_only'],
            'fan_modes': list(FAN_OPTIONS),
            'swing_modes': list(VANE_VERTICAL_OPTIONS),
        }
        self._pub_discovery('climate', f'mqtt4mhi_{d.id}_climate', climate)
        entities = [
            ('sensor', f'mqtt4mhi_{d.id}_indoor_temp', {'name': 'Indoor Temperature', 'state_topic': f'{base}/state/current_temperature', 'device_class': 'temperature', 'unit_of_measurement': '°C'}),
            ('sensor', f'mqtt4mhi_{d.id}_outdoor_temp', {'name': 'Outdoor Temperature', 'state_topic': f'{base}/state/outdoor_temperature', 'device_class': 'temperature', 'unit_of_measurement': '°C'}),
            ('sensor', f'mqtt4mhi_{d.id}_power_consumption', {'name': 'Power Consumption', 'state_topic': f'{base}/state/power_consumption_w', 'device_class': 'power', 'unit_of_measurement': 'W'}),
            ('sensor', f'mqtt4mhi_{d.id}_error', {'name': 'Error Code', 'state_topic': f'{base}/state/error_code', 'icon': 'mdi:alert-circle-outline'}),
            ('binary_sensor', f'mqtt4mhi_{d.id}_availability', {'name': 'Availability', 'state_topic': f'{base}/availability', 'payload_on': 'online', 'payload_off': 'offline'}),
            ('switch', f'mqtt4mhi_{d.id}_power', {'name': 'Power', 'state_topic': f'{base}/state/power', 'command_topic': f'{base}/set/power', 'payload_on': 'true', 'payload_off': 'false', 'state_on': 'True', 'state_off': 'False'}),
            ('switch', f'mqtt4mhi_{d.id}_3d_auto', {'name': '3D Auto', 'state_topic': f'{base}/state/3d_auto', 'command_topic': f'{base}/set/3d_auto', 'payload_on': 'true', 'payload_off': 'false', 'state_on': 'True', 'state_off': 'False'}),
            ('select', f'mqtt4mhi_{d.id}_fan', {'name': 'Fan', 'state_topic': f'{base}/state/fan', 'command_topic': f'{base}/set/fan', 'options': list(FAN_OPTIONS)}),
            ('select', f'mqtt4mhi_{d.id}_vane_vertical', {'name': 'Vertical Vane', 'state_topic': f'{base}/state/vane_vertical', 'command_topic': f'{base}/set/vane_vertical', 'options': list(VANE_VERTICAL_OPTIONS)}),
            ('select', f'mqtt4mhi_{d.id}_vane_horizontal', {'name': 'Horizontal Vane', 'state_topic': f'{base}/state/vane_horizontal', 'command_topic': f'{base}/set/vane_horizontal', 'options': list(VANE_HORIZONTAL_OPTIONS)}),
        ]
        for component, object_id, payload in entities:
            payload.update({'uniq_id': object_id, 'dev': device_info})
            if not object_id.endswith('_availability'):
                payload.update(availability)
            self._pub_discovery(component, object_id, payload)
        # Entrust duplicated 3D auto; remove a previously published entity.
        self.client.publish(self.discovery_topic('switch', f'mqtt4mhi_{d.id}_entrust'), payload='',
                            retain=True, qos=self.config.mqtt.qos)

    def _pub_discovery(self, component: str, object_id: str, payload: dict[str, Any]) -> None:
        self.client.publish(self.discovery_topic(component, object_id), json.dumps(payload), retain=self.config.mqtt.retain_discovery, qos=self.config.mqtt.qos)

    @staticmethod
    def _truthy(value: str) -> bool:
        return str(value).strip().lower() in {'1', 'true', 'on', 'yes'}
