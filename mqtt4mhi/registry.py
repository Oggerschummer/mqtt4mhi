from __future__ import annotations

import logging
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

_LOG = logging.getLogger(__name__)


@dataclass
class RegistryDevice:
    id: str
    name: str
    ip: str
    port: int = 51443
    device_id: str = ''
    aircon_id: str = ''
    operator_id: str = ''
    manufacturer: str = 'Mitsubishi Heavy Industries'
    model: str = 'WF-RAC'
    area: str = ''
    discovered: bool = False
    adopted: bool = False
    unlinked: bool = False
    # Account management V2 (since 1.1.0). Entries written by 1.0.0 lack these
    # and load with the defaults; schema_version 1 marks them for migration.
    mac: str = ''
    account_mode: str = ''          # '' = not determined yet, 'v1' or 'v2'
    account_fallback: bool = False  # True once registration only worked in the other format
    firm_type: str = ''
    wireless_ver: str = ''
    mcu_ver: str = ''
    schema_version: int = 1
    # Last commanded horizontal vane / 3D auto ('' = unknown, 3D: 'on'/'off'),
    # and whether the unit reports byte 12 as a constant (legacy bus), in which
    # case these cannot be read back (since 1.2.0).
    vane_horizontal_cmd: str = ''
    auto_3d_cmd: str = ''
    byte12_legacy: bool = False


REGISTRY_SCHEMA_VERSION = 2

_REGISTRY_FIELDS = {f.name for f in __import__('dataclasses').fields(RegistryDevice)}


def registry_device_from_dict(d: dict) -> RegistryDevice:
    known = {k: v for k, v in d.items() if k in _REGISTRY_FIELDS}
    return RegistryDevice(**known)


class Registry:
    def __init__(self, path: str | Path) -> None:
        self._lock = threading.Lock()
        self._devices: dict[str, dict] = {}
        self._path = Path(path)
        self._mqtt_client = None
        self._prefix = 'mqtt4mhi'

    def attach(self, mqtt_client, prefix: str) -> None:
        self._mqtt_client = mqtt_client
        self._prefix = prefix.rstrip('/')

    def _topic(self, device_id: str) -> str:
        return f'{self._prefix}/registry/{device_id}/config'

    def load(self) -> None:
        if not self._path.exists():
            _LOG.info('Registry file not found at %s; starting with 0 device(s)', self._path)
            return
        try:
            raw = yaml.safe_load(self._path.read_text()) or {}
            if isinstance(raw, dict) and 'devices' in raw:
                items = raw.get('devices') or []
            elif isinstance(raw, list):
                items = raw
            else:
                items = []
            loaded: dict[str, dict] = {}
            for item in items:
                if not isinstance(item, dict) or 'id' not in item:
                    continue
                dev = registry_device_from_dict(item)
                loaded[dev.id] = asdict(dev)
            with self._lock:
                self._devices = loaded
            _LOG.info('Registry loaded from %s: %d device(s)', self._path, len(loaded))
        except Exception as exc:
            _LOG.warning('Failed to load registry file %s: %s', self._path, exc)

    @property
    def path(self) -> Path:
        return self._path

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                payload = {'devices': list(self._devices.values())}
            self._path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True))
            _LOG.debug('Registry saved to %s (%d device(s))', self._path, len(payload['devices']))
        except Exception as exc:
            _LOG.warning('Failed to save registry file %s: %s', self._path, exc)

    def all(self) -> list[dict]:
        with self._lock:
            return list(self._devices.values())

    def get(self, device_id: str) -> dict | None:
        with self._lock:
            return dict(self._devices[device_id]) if device_id in self._devices else None

    def upsert(self, device: RegistryDevice) -> None:
        data = asdict(device)
        with self._lock:
            self._devices[device.id] = data
        self.save()
        self._publish(device.id, data)

    def patch(self, device_id: str, **changes: Any) -> dict:
        with self._lock:
            entry = self._devices.setdefault(device_id, {'id': device_id})
            entry.update(changes)
            data = dict(entry)
        self.save()
        self._publish(device_id, data)
        return data

    def delete(self, device_id: str) -> None:
        with self._lock:
            self._devices.pop(device_id, None)
        self.save()
        if self._mqtt_client:
            self._mqtt_client.publish(self._topic(device_id), payload='', retain=True, qos=1)

    def _publish(self, device_id: str, data: dict) -> None:
        if self._mqtt_client:
            self._mqtt_client.publish(
                self._topic(device_id),
                payload=yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                retain=True,
                qos=1,
            )
