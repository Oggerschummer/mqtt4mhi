from __future__ import annotations

import json
import logging
import threading
import time
import uuid as _uuid
from typing import Any

import paho.mqtt.client as mqtt

from .config import AppConfig, DeviceConfig
from .discovery import DeviceDiscovery
from .registry import Registry, RegistryDevice, registry_device_from_dict
from .wfrac import (
    WFRACClient,
    build_update,
    extract_aircon_id,
    extract_operator_id,
    normalize_status,
)

_LOG = logging.getLogger(__name__)


class DeviceRuntime:
    def __init__(self, config: DeviceConfig, operator_id_global: str, timeout: int) -> None:
        self.config = config
        self.timeout = timeout
        self.operator_id_global = operator_id_global
        self.last_state: dict[str, Any] = {}
        self.refresh_client(operator_id_global, timeout)

    def refresh_client(self, operator_id_global: str, timeout: int) -> None:
        operator_id = self.config.operator_id or operator_id_global
        self.client = WFRACClient(
            self.config.ip,
            self.config.port,
            self.config.device_id or self.config.id or 'probe',
            operator_id,
            timeout,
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
                self.config.bridge.operator_id,
                self.config.bridge.command_timeout_seconds,
            )
            self.devices[device_id] = runtime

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
            while not self.stop_event.is_set():
                for device_id, runtime in list(self.devices.items()):
                    reg = self.registry.get(device_id) or {}
                    if not reg.get('adopted') or reg.get('unlinked'):
                        continue
                    self.poll_device(runtime)
                self.stop_event.wait(self.config.bridge.poll_interval_seconds)
        finally:
            self.client.loop_stop()
            self.client.disconnect()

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
        self.last_discovery_scan = now
        _LOG.debug('Running discovery scan on subnets=%s', cfg.scan_subnets)
        found = DeviceDiscovery(cfg, self.config.bridge.command_timeout_seconds).scan()
        _LOG.info('Discovery finished; found %s host(s)', len(found))

        for item in found:
            candidate_id = item['id']
            aircon_id = item.get('device_id') or ''
            current = self.registry.get(candidate_id) or {}
            known = current or self._find_registry_by_aircon_id(aircon_id) or self._find_registry_by_ip(item.get('ip', ''), item.get('port')) or {}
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

            merged = {
                **known,
                **item,
                'id': known_id,
                'device_id': aircon_id or known.get('device_id', ''),
                'aircon_id': aircon_id or known.get('aircon_id', ''),
                'adopted': known.get('adopted', False),
                'unlinked': known.get('unlinked', False),
            }
            self.registry.upsert(registry_device_from_dict(merged))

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
                elif low in {'quiet', 'low', 'medium', 'high', 'powerful'}:
                    parsed = {'fan_mode': low}
                elif low in {'swing'}:
                    parsed = {'swing_mode': 'swing'}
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
        elif action == 'set' and len(rel) == 3:
            changes = {rel[2]: payload}
        else:
            return
        _LOG.info('MQTT command: device=%s action=%s rel=%s payload=%s -> changes=%s',
                  device_id, action, rel, payload, changes)
        self.apply_changes(runtime, changes)

    def _migrate_identity(self, old_id: str, aircon_id: str, operator_id: str) -> dict[str, Any]:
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
        operator_id = self.config.bridge.operator_id or self._operator_id
        _LOG.info('=== Auto-enroll start for %s at %s:%s ===', device_id, ip, port)
        try:
            probe_timeout = max(int(self.config.bridge.command_timeout_seconds), 10)
            probe_client = WFRACClient(ip, port, '1234567890ABCDEF', operator_id, probe_timeout)
            info_raw = probe_client.get_device_info()
            aircon_id = info_raw.get('contents', {}).get('airconId', '')
            if not aircon_id:
                raw = probe_client.get_status()
                aircon_id = extract_aircon_id(raw)
            if not aircon_id:
                raise ValueError('no airconId returned')

            reg_client = WFRACClient(ip, port, aircon_id, operator_id, probe_timeout)
            reg_client.update_account(aircon_id)
            raw2 = reg_client.get_status()
            learned_op = extract_operator_id(raw2) or operator_id
            merged = self._migrate_identity(device_id, aircon_id, learned_op)
            runtime = DeviceRuntime(
                self._cfg_from_entry(merged),
                self.config.bridge.operator_id,
                self.config.bridge.command_timeout_seconds,
            )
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
        operator_id = entry.get('operator_id') or self.config.bridge.operator_id or self._operator_id
        _LOG.info('=== Deregister start: device=%s ip=%s aircon_id=%s ===', device_id, ip, aircon_id)
        # Step 1: best-effort physical deregistration
        if ip:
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
        # Step 2: wipe all retained MQTT topics
        self._purge_mqtt(device_id)
        # Step 3: remove from bridge state
        self.devices.pop(device_id, None)
        self.registry.delete(device_id)
        self.publish_registry_state()
        _LOG.info('=== Deregister complete: device=%s ===', device_id)

    def _purge_mqtt(self, device_id: str) -> None:
        """Publish empty retained payload to every topic this device ever used."""
        prefix = self.config.mqtt.topic_prefix.strip('/')
        # State subtopics
        state_keys = [
            'state', 'availability', 'command', 'set',
            'enroll/result', 'ha/climate/set',
        ]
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
            self.config.bridge.operator_id,
            self.config.bridge.command_timeout_seconds,
        )
        self.devices[device_id] = runtime
        self.subscribe_device_topics(device_id)

    def clear_discovery(self, device_id: str) -> None:
        topics = [
            self.discovery_topic('climate', f'mqtt4mhi_{device_id}_climate'),
            self.discovery_topic('sensor', f'mqtt4mhi_{device_id}_indoor_temp'),
            self.discovery_topic('sensor', f'mqtt4mhi_{device_id}_outdoor_temp'),
            self.discovery_topic('binary_sensor', f'mqtt4mhi_{device_id}_availability'),
            self.discovery_topic('switch', f'mqtt4mhi_{device_id}_power'),
            self.discovery_topic('switch', f'mqtt4mhi_{device_id}_3d_auto'),
            self.discovery_topic('switch', f'mqtt4mhi_{device_id}_entrust'),
            self.discovery_topic('select', f'mqtt4mhi_{device_id}_fan'),
            self.discovery_topic('select', f'mqtt4mhi_{device_id}_vane_vertical'),
            self.discovery_topic('select', f'mqtt4mhi_{device_id}_vane_horizontal'),
        ]
        for t in topics:
            self.client.publish(t, payload='', retain=True, qos=self.config.mqtt.qos)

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
            out['vane_vertical'] = 'swing' if swing in {'on', 'swing'} else 'auto'
        return out

    def apply_changes(self, runtime: DeviceRuntime, changes: dict[str, Any]) -> None:
        # Always refresh from the physical device immediately before building an
        # outbound command. This avoids stale-state side effects when the unit
        # is also controlled by IR remotes or other controllers.
        state = runtime.last_state or {}
        try:
            raw = runtime.client.get_status()
            fresh_state = normalize_status(raw)
            if fresh_state:
                runtime.last_state = fresh_state
                state = fresh_state
                _LOG.debug('Refreshed live state before update for %s: %s', runtime.config.id, fresh_state)
            else:
                _LOG.warning('Live state refresh before update returned empty state for %s; falling back to cached state', runtime.config.id)
        except Exception as exc:
            _LOG.warning('Live state refresh before update failed for %s: %s; falling back to cached state', runtime.config.id, exc)

        merged = dict(changes)
        for key in ('power', 'mode', 'fan', 'vane_vertical', 'vane_horizontal', 'target_temperature', '3d_auto', 'entrust'):
            if key not in merged and key in state:
                merged[key] = state[key]
        _LOG.debug('Applying merged state overlay for %s: base=%s changes=%s merged=%s', runtime.config.id, state, changes, merged)
        payload = build_update(merged)
        payload['airconId'] = runtime.config.id
        _LOG.info('Applying state command to %s (ip=%s): %s', runtime.config.id, runtime.config.ip, merged)
        result = runtime.client.set_status(payload)
        _LOG.info('setAirconStat result for %s: %s', runtime.config.id, result.get('result'))
        self.poll_device(runtime)

    def poll_device(self, runtime: DeviceRuntime) -> None:
        try:
            raw = runtime.client.get_status()
            learned_operator_id = extract_operator_id(raw)
            if learned_operator_id and learned_operator_id != runtime.config.operator_id:
                runtime.config.operator_id = learned_operator_id
                runtime.refresh_client(self.config.bridge.operator_id, self.config.bridge.command_timeout_seconds)
                self.registry.patch(runtime.config.id, operator_id=learned_operator_id)
                self.publish_registry_state()
            state = normalize_status(raw)
            runtime.last_state = state
            self.publish_state(runtime, state)
            self.client.publish(self.topic(runtime.config.id, 'availability'), 'online', retain=True, qos=self.config.mqtt.qos)
        except Exception as exc:
            _LOG.warning('Polling failed for %s: %s', runtime.config.id, exc)
            self.client.publish(self.topic(runtime.config.id, 'availability'), 'offline', retain=True, qos=self.config.mqtt.qos)

    def publish_state(self, runtime: DeviceRuntime, state: dict[str, Any]) -> None:
        device_id = runtime.config.id
        state = dict(state)
        state['ip'] = runtime.config.ip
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
        climate = {
            'name': d.name,
            'uniq_id': f'mqtt4mhi_{d.id}_climate',
            'dev': device_info,
            'avty_t': f'{base}/availability',
            'mode_cmd_t': f'{base}/ha/climate/set',
            'mode_stat_t': f'{base}/state/mode',
            'temp_cmd_t': f'{base}/ha/climate/set',
            'temp_stat_t': f'{base}/state/target_temperature',
            'curr_temp_t': f'{base}/state/current_temperature',
            'fan_mode_cmd_t': f'{base}/ha/climate/set',
            'fan_mode_stat_t': f'{base}/state/fan',
            'swing_mode_cmd_t': f'{base}/ha/climate/set',
            'swing_mode_stat_t': f'{base}/state/vane_vertical',
            'json_attr_t': f'{base}/state',
            'temp_unit': 'C',
            'min_temp': 18,
            'max_temp': 30,
            'temp_step': 0.5,
            'modes': ['off', 'auto', 'heat', 'cool', 'dry', 'fan_only'],
            'fan_modes': ['auto', 'quiet', 'low', 'medium', 'high', 'powerful'],
            'swing_modes': ['auto', 'swing'],
        }
        self._pub_discovery('climate', f'mqtt4mhi_{d.id}_climate', climate)
        entities = [
            ('sensor', f'mqtt4mhi_{d.id}_indoor_temp', {'name': 'Indoor Temperature', 'state_topic': f'{base}/state/current_temperature', 'device_class': 'temperature', 'unit_of_measurement': '°C'}),
            ('sensor', f'mqtt4mhi_{d.id}_outdoor_temp', {'name': 'Outdoor Temperature', 'state_topic': f'{base}/state/outdoor_temperature', 'device_class': 'temperature', 'unit_of_measurement': '°C'}),
            ('sensor', f'mqtt4mhi_{d.id}_power_consumption', {'name': 'Power Consumption', 'state_topic': f'{base}/state/power_consumption_w', 'device_class': 'power', 'unit_of_measurement': 'W'}),
            ('sensor', f'mqtt4mhi_{d.id}_error', {'name': 'Error Code', 'state_topic': f'{base}/state/error', 'icon': 'mdi:alert-circle-outline'}),
            ('binary_sensor', f'mqtt4mhi_{d.id}_availability', {'name': 'Availability', 'state_topic': f'{base}/availability', 'payload_on': 'online', 'payload_off': 'offline'}),
            ('switch', f'mqtt4mhi_{d.id}_power', {'name': 'Power', 'state_topic': f'{base}/state/power', 'command_topic': f'{base}/set/power', 'payload_on': 'true', 'payload_off': 'false', 'state_on': 'True', 'state_off': 'False'}),
            ('switch', f'mqtt4mhi_{d.id}_3d_auto', {'name': '3D Auto', 'state_topic': f'{base}/state/3d_auto', 'command_topic': f'{base}/set/3d_auto', 'payload_on': 'true', 'payload_off': 'false', 'state_on': 'True', 'state_off': 'False'}),
            ('switch', f'mqtt4mhi_{d.id}_entrust', {'name': 'Entrust', 'state_topic': f'{base}/state/entrust', 'command_topic': f'{base}/set/entrust', 'payload_on': 'true', 'payload_off': 'false', 'state_on': 'True', 'state_off': 'False'}),
            ('select', f'mqtt4mhi_{d.id}_fan', {'name': 'Fan', 'state_topic': f'{base}/state/fan', 'command_topic': f'{base}/set/fan', 'options': ['auto', 'quiet', 'low', 'medium', 'high', 'powerful']}),
            ('select', f'mqtt4mhi_{d.id}_vane_vertical', {'name': 'Vertical Vane', 'state_topic': f'{base}/state/vane_vertical', 'command_topic': f'{base}/set/vane_vertical', 'options': ['auto', 'high', 'up_mid', 'middle', 'down_mid', 'down', 'swing']}),
            ('select', f'mqtt4mhi_{d.id}_vane_horizontal', {'name': 'Horizontal Vane', 'state_topic': f'{base}/state/vane_horizontal', 'command_topic': f'{base}/set/vane_horizontal', 'options': ['auto', 'left', 'left_mid', 'center', 'right_mid', 'right', 'wide', 'spot']}),
        ]
        for component, object_id, payload in entities:
            payload.update({'uniq_id': object_id, 'dev': device_info, 'avty_t': f'{base}/availability'})
            self._pub_discovery(component, object_id, payload)

    def _pub_discovery(self, component: str, object_id: str, payload: dict[str, Any]) -> None:
        self.client.publish(self.discovery_topic(component, object_id), json.dumps(payload), retain=self.config.mqtt.retain_discovery, qos=self.config.mqtt.qos)

    @staticmethod
    def _truthy(value: str) -> bool:
        return str(value).strip().lower() in {'1', 'true', 'on', 'yes'}
