# mqtt4mhi

MQTT bridge for **Mitsubishi Heavy Industries WF-RAC** Wi-Fi adapters.

`mqtt4mhi` discovers WF-RAC devices on the local network, enrolls them with a stable bridge operator ID, polls their current state, and exposes both **human-readable MQTT topics** and **Home Assistant MQTT Discovery** entities. It is designed for Docker-based operation, supports Raspberry Pi deployments, and uses a persistent YAML registry file to retain known devices across restarts.

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## Features

- Automatic discovery of WF-RAC devices on configured subnets.
- Persistent YAML registry of known devices.
- Stable per-device MQTT topics using the device `airconId`.
- Automatic enrollment with a persistent operator ID.
- Supports the WF-RAC module firmware with account management V2 (November 2026 and later); the account format is picked per device from its firmware.
- Periodic polling and full decoded state publishing.
- Home Assistant MQTT Discovery for climate, sensors, switches, and selects.
- MQTT command support for direct field updates and Home Assistant-style climate commands.
- Docker-ready deployment with persistent data volume support.

---

## Architecture

```text
app.py
  └── mqtt4mhi.bridge.MqttBridge
      ├── mqtt4mhi.config        # env-first configuration loader
      ├── mqtt4mhi.registry      # YAML-backed known-device registry
      ├── mqtt4mhi.discovery     # subnet scan and WF-RAC detection
      └── mqtt4mhi.wfrac         # HTTPS client and WF-RAC protocol codec
```

At startup, the bridge restores known adopted devices from the YAML registry and begins polling them immediately. Discovery rescans every `DISCOVERY_RESCAN_INTERVAL` minutes, and earlier (at most every 5 minutes) when an adopted device has been unreachable for 3 polls in a row. A known device found at a new IP address (e.g. after a DHCP change) is switched to it while running; its name, area and account data stay as registered.

---

## Requirements

| Component | Requirement |
|---|---|
| Python | 3.11+ |
| MQTT broker | Any standards-compliant broker |
| Target device | Mitsubishi Heavy Industries WF-RAC |
| Network | Direct IP reachability to the devices on port `51443` |

Install Python dependencies locally with:

```bash
pip install -r requirements.txt
```

---

## Docker deployment

Docker is the recommended deployment model.

### docker-compose.yml

```yaml
services:
  mqtt4mhi:
    build: .
    image: mqtt4mhi:1.2.0
    container_name: mqtt4mhi
    restart: unless-stopped
    network_mode: host
    environment:
      LOG_LEVEL: "INFO"
      MQTT_HOST: "mqtt-broker.local"
      MQTT_PORT: "1883"
      MQTT_USERNAME: ""
      MQTT_PASSWORD: ""
      MQTT_CLIENT_ID: "mqtt4mhi"
      MQTT_TOPIC_PREFIX: "mqtt4mhi"
      MQTT_DISCOVERY_PREFIX: "homeassistant"
      MQTT_QOS: "1"
      MQTT_RETAIN_DISCOVERY: "true"

      BRIDGE_OPERATOR_ID: ""
      BRIDGE_POLL_INTERVAL: "30"
      BRIDGE_COMMAND_TIMEOUT: "10"
      BRIDGE_PERSISTENCE_FILE: "/data/registry.yaml"
      BRIDGE_PUBLISH_RAW: "false"

      DISCOVERY_ENABLED: "true"
      DISCOVERY_AUTO_ADOPT: "true"
      DISCOVERY_SCAN_SUBNETS: "192.168.0.0/24,192.168.1.0/24"
      DISCOVERY_SCAN_PORTS: "51443"
      DISCOVERY_CONNECT_TIMEOUT: "1.5"
      DISCOVERY_RESCAN_INTERVAL: "30"
      DISCOVERY_PROBE_OPERATOR_IDS: "mqtt4mhi"
    volumes:
      - mqtt4mhi_data:/data

volumes:
  mqtt4mhi_data:
```

### Start the service

```bash
docker compose up -d --build
```

### View logs

```bash
docker logs -f mqtt4mhi
```

`network_mode: host` is recommended so the bridge can reach WF-RAC devices directly on the local network.

---

## Local execution

```bash
git clone <repo> mqtt4mhi
cd mqtt4mhi
cp config.example.yaml config.yaml
python3 app.py --config config.yaml
```

Environment variables override YAML values when both are present.

---

## Configuration reference

### Logging

| Variable | Default | Meaning |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Python log level |
| `PYTHONLOGLEVEL` | unset | Optional alternative log-level input |

### MQTT

| Variable | Default | Meaning |
|---|---|---|
| `MQTT_HOST` | required | MQTT broker host or IP |
| `MQTT_PORT` | `1883` | MQTT broker port |
| `MQTT_USERNAME` | empty | MQTT username |
| `MQTT_PASSWORD` | empty | MQTT password |
| `MQTT_CLIENT_ID` | `mqtt4mhi` | MQTT client ID |
| `MQTT_TOPIC_PREFIX` | `mqtt4mhi` | Root topic prefix |
| `MQTT_DISCOVERY_PREFIX` | `homeassistant` | Home Assistant discovery root |
| `MQTT_QOS` | `1` | MQTT QoS |
| `MQTT_RETAIN_DISCOVERY` | `true` | Retain discovery payloads |

### Bridge

| Variable | Default | Meaning |
|---|---|---|
| `BRIDGE_OPERATOR_ID` | auto | Stable operator UUID used with WF-RAC devices |
| `BRIDGE_POLL_INTERVAL` | `30` | Poll interval in seconds |
| `BRIDGE_COMMAND_TIMEOUT` | `10` | HTTPS timeout per device command |
| `BRIDGE_PERSISTENCE_FILE` | `/data/registry.yaml` | YAML registry file path |
| `BRIDGE_PUBLISH_RAW` | `false` | Publish optional raw attributes |

### Discovery

| Variable | Default | Meaning |
|---|---|---|
| `DISCOVERY_ENABLED` | `true` | Enable automatic subnet scans |
| `DISCOVERY_AUTO_ADOPT` | `true` | Enroll detected devices automatically |
| `DISCOVERY_SCAN_SUBNETS` | `192.168.0.0/24,192.168.1.0/24` | Comma-separated subnets to scan |
| `DISCOVERY_SCAN_PORTS` | `51443` | Comma-separated ports to probe |
| `DISCOVERY_CONNECT_TIMEOUT` | `1.5` | TCP connect timeout in seconds |
| `DISCOVERY_RESCAN_INTERVAL` | `30` | Minutes between background scans |
| `DISCOVERY_PROBE_OPERATOR_IDS` | `mqtt4mhi` | Probe IDs used during initial checks |

---

## Registry

Known devices are stored in a persistent YAML file, by default:

```text
/data/registry.yaml
```

The registry is the authoritative source for known devices during startup. Registry state is also published to MQTT for visibility:

- `mqtt4mhi/registry/state` — full registry snapshot.
- `mqtt4mhi/registry/<id>/config` — per-device registry view.

This allows the bridge to restore known devices even if retained MQTT messages are unavailable.

Since 1.1.0 each entry also stores `mac`, `account_mode` (`v1`/`v2`), `account_fallback`, the firmware versions (`firm_type`, `wireless_ver`, `mcu_ver`) and `schema_version`. Since 1.2.0 also `vane_horizontal_cmd`, `auto_3d_cmd` and `byte12_legacy` (see *Published state fields*).

---

## Firmware and account management V2

Since 30 November 2026 the Smart M-Air app offers new WF-RAC module firmware (`WF-RAC` 010/142, `WF-RAC-HTTPS` 033/222, `WCBN4612L` 054/999). It uses **account management V2**: state can still be read with the old request format, but every write is refused (`result` 20, or 2 on `WF-RAC-HTTPS`). The update cannot be undone.

Under V2 the three write commands (`setAirconStat`, `updateAccountInfo`, `deleteAccountInfo`) are sent with `apiVer` `"2.0"` and the unit's MAC as `operatorId`/`accountId`; `setAirconStat` also carries `"opemode": 0`. Reads stay at `apiVer` `"1.0"` with the bridge's own operator ID.

mqtt4mhi picks the format per device on every poll, the same way the official app does, from the versions in the `getAirconStat` answer:

- model 3 (ZT series): V2 from wireless version 40;
- all other models: V2 for MCU version 140–199 or 220–299;
- otherwise V1.

When the format changes (e.g. the firmware is updated in the app while the bridge runs), the device is registered again right away. If a registration is refused with result 10/20, or a write with result 2/20, the other format is tried once; if it works, the device stays on it (`account_fallback: true`).

Under V2 all clients, the official app included, share one account. **Deregistering a V2 device therefore does not send `deleteAccountInfo`**, as that would log out the app as well.

The detected firmware and format are published retained on `mqtt4mhi/<id>/firmware`.

## Upgrading from 1.0.0

Nothing has to be done manually. On the first start of 1.1.0:

1. The registry file is backed up once as `registry.yaml.bak-1.0.0`.
2. Every entry is migrated to `schema_version: 2`. Its `operator_id` is reset to the bridge's own operator ID (1.0.0 could have copied another client's ID from the device's account list into it).
3. On the first poll the account format is determined from the firmware and the device is registered once in that format.

Device IDs and MQTT topics do not change, so existing Home Assistant / openHAB configurations keep working. Downgrading to 1.0.0 ignores the new registry fields, but devices on V2 firmware cannot be controlled with 1.0.0.

---

## MQTT topics

All topics are rooted at `MQTT_TOPIC_PREFIX`, which defaults to `mqtt4mhi`.

### Bridge topics

| Topic | Direction | Retained | Purpose |
|---|---|---|---|
| `mqtt4mhi/bridge/availability` | publish | yes | Bridge online/offline status |
| `mqtt4mhi/registry/state` | publish | yes | Full JSON array of known registry entries |
| `mqtt4mhi/registry/get` | subscribe | no | Trigger registry republish |
| `mqtt4mhi/discovery/scan` | subscribe | no | Trigger immediate discovery scan |
| `mqtt4mhi/discovery/reannounce` | subscribe | no | Republish Home Assistant discovery payloads |

### Per-device topics

`<id>` is always the device `airconId`.

#### Published by the bridge

| Topic | Retained | Description |
|---|---|---|
| `mqtt4mhi/<id>/state` | yes | Full JSON state snapshot |
| `mqtt4mhi/<id>/state/<field>` | yes | Per-field state topic |
| `mqtt4mhi/<id>/availability` | yes | `online` / `offline` |
| `mqtt4mhi/<id>/enroll/result` | yes | Result of latest enrollment action |
| `mqtt4mhi/<id>/firmware` | yes | JSON: `firm_type`, `wireless`, `mcu`, `account_mode`, `account_fallback` |

#### Subscribed by the bridge

| Topic | Payload | Description |
|---|---|---|
| `mqtt4mhi/<id>/set` | JSON object | Multi-field state update |
| `mqtt4mhi/<id>/set/<field>` | scalar | Single-field update |
| `mqtt4mhi/<id>/command` | JSON object | Raw bridge command input |
| `mqtt4mhi/<id>/ha/climate/set` | JSON object or scalar | Home Assistant-style climate command (legacy; scalars like `high` are ambiguous here) |
| `mqtt4mhi/<id>/ha/climate/<attr>/set` | scalar | One attribute: `mode`, `temperature`, `fan_mode`, `swing_mode` (used by the discovery payloads) |
| `mqtt4mhi/<id>/enroll` | any | Trigger enroll/re-enroll |
| `mqtt4mhi/<id>/adopt` | `true` | Adopt a discovered device |
| `mqtt4mhi/<id>/unlink` | `true` | Stop active polling but keep registry entry |
| `mqtt4mhi/<id>/relink` | `true` | Resume polling of an unlinked device |
| `mqtt4mhi/<id>/deregister` | `true` | Remove device from registry and purge related MQTT state; sends `deleteAccountInfo` only for V1 devices |

---

## Supported writable fields

| Field | Type | Values |
|---|---|---|
| `power` | bool | `true`, `false` |
| `mode` | string | `auto`, `heat`, `cool`, `dry`, `fan_only` |
| `fan` | string | `auto`, `quiet`, `low`, `medium`, `high` (`powerful` = alias of `high`) |
| `target_temperature` | float | `18.0` to `30.0`; rounded to `0.5` steps and clamped to that range |
| `vane_vertical` | string | `auto`, `high`, `up_mid`, `middle`, `down_mid` (aliases: `down` = `down_mid`, `swing` = `auto`) |
| `vane_horizontal` | string | `auto`, `left`, `left_mid`, `center`, `right_mid`, `right`, `wide`, `spot` |
| `3d_auto` | bool | `true`, `false` |
| `entrust` | bool | Alias of `3d_auto` (deprecated) |

---

## Published state fields

Common published fields include:

- `power`
- `mode`
- `hvac_mode` (`off` while the unit is off, otherwise `mode`)
- `fan`
- `target_temperature`
- `current_temperature`
- `outdoor_temperature`
- `vane_vertical`
- `vane_horizontal`
- `3d_auto`
- `entrust` (same value as `3d_auto`, deprecated)
- `vacant`
- `power_consumption_w`
- `error` (numeric) and `error_code` (`00`, `E<n>` or `M<nn>`)
- `updated_by`
- `remote_list`
- `num_accounts`

The exact content of the state JSON depends on the information returned by the device.

**Horizontal vane and 3D auto on older indoor units.** Units on the legacy bus report byte 12 of the state block as a constant, so horizontal vane and 3D auto always read back as `auto`/off. When the readback disagrees with the last command twice in a row, the bridge treats the unit as such (`byte12_legacy` in the registry), reports the last commanded values instead and keeps sending them with every command, so changing e.g. the temperature does not reset them. Changes made with the IR remote cannot be seen on these units.

**Availability.** A device is reported `offline` after 3 failed polls in a row (not on a single miss) and `online` again with the next successful poll. On shutdown (`SIGTERM`, e.g. `docker stop`) the bridge marks all devices and itself `offline`. If the bridge dies without shutting down, only `mqtt4mhi/bridge/availability` turns `offline` (MQTT last will): consumers should check it together with the device topic. The discovery payloads already do (`availability_mode: all`).

---

## Command examples

### Set a single field

```bash
mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/<AIRCON_ID>/set/target_temperature" -m "23.5"
```

### Set multiple fields

```bash
mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/<AIRCON_ID>/set" \
  -m '{"power": true, "mode": "heat", "target_temperature": 23.5, "fan": "quiet"}'
```

### Home Assistant climate-style command

```bash
mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/<AIRCON_ID>/ha/climate/set" \
  -m '{"mode":"heat","temperature":23.5,"fan_mode":"quiet"}'

mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/<AIRCON_ID>/ha/climate/swing_mode/set" -m "middle"
```

### Trigger discovery republish

```bash
mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/discovery/reannounce" -m "1"
```

---

## Home Assistant MQTT Discovery

For each adopted device, the bridge publishes retained discovery payloads under:

```text
homeassistant/<component>/mqtt4mhi_<id>_<entity>/config
```

Published discovery entities include:

- Climate
- Indoor temperature sensor
- Outdoor temperature sensor
- Power consumption sensor
- Error code sensor
- Availability binary sensor
- Power switch
- 3D auto switch
- Fan select
- Vertical vane select
- Horizontal vane select

These payloads are also usable by platforms that support Home Assistant MQTT discovery conventions.

Since 1.2.0 the climate entity reports `hvac_mode` (shows `off` while the unit is off), uses one command topic per attribute, offers the vertical vane positions as swing modes, and every entity is available only while both bridge and device are online. The former Entrust switch is removed (it duplicated 3D auto).

---

## Logging

### INFO level

INFO logging is intended for normal operations and includes:

- startup and broker connection
- device discovery and enrollment events
- registry migration, detected firmware, account management (V1/V2) and (re-)registrations
- decoded device state summaries
- incoming MQTT command summaries
- outbound human-readable state command summaries
- command result summaries

### DEBUG level

DEBUG logging includes protocol and implementation details such as:

- raw HTTPS request and response bodies
- low-level command encoding details
- detailed merge overlays before command send
- additional registry and discovery diagnostics

---

## Troubleshooting

### No devices discovered

Verify direct network access to the target device:

```bash
curl -sk -X POST https://<DEVICE_IP>:51443/beaver/command/getDeviceInfo \
  -H 'Content-Type: application/json' \
  -d '{"apiVer":"1.0","command":"getDeviceInfo","deviceId":"probe","operatorId":"probe","timestamp":1}'
```

If that fails, check network reachability, configured subnets, and Docker host networking.

### Registry contains fewer devices than expected

Known devices are restored from the YAML registry file, while periodic rescans search for additional devices. If a device was temporarily unavailable earlier, it can be discovered and added during a later scan.

### MQTT commands do not take effect

Verify the device ID and topic path. The per-device MQTT topic always uses the device `airconId`.

If state is read but every command is refused (`setAirconStat result` 2 or 20 in the log), check `mqtt4mhi/<id>/firmware`: the unit probably runs firmware with account management V2. See [Firmware and account management V2](#firmware-and-account-management-v2).

### Home Assistant entities do not appear

Republish discovery payloads:

```bash
mosquitto_pub -h <MQTT_HOST> -p 1883 -u <MQTT_USER> -P <MQTT_PASSWORD> \
  -t "mqtt4mhi/discovery/reannounce" -m "1"
```

---

## Security notes

- WF-RAC devices use self-signed TLS certificates on port `51443`, so HTTPS certificate verification is disabled for device communication.
- Store MQTT credentials via environment variables or a local configuration file that is not committed to version control.
- Do not publish operator IDs, credentials, or internal network information in public repositories.

---

## Files of interest

| File | Role |
|---|---|
| `app.py` | Entry point and logging bootstrap |
| `mqtt4mhi/bridge.py` | MQTT bridge orchestration |
| `mqtt4mhi/wfrac.py` | WF-RAC protocol client and codec |
| `mqtt4mhi/discovery.py` | Network discovery logic |
| `mqtt4mhi/registry.py` | YAML-backed device registry |
| `mqtt4mhi/config.py` | Configuration loader |
| `docker-compose.yml` | Docker Compose deployment |
| `config.example.yaml` | Example local configuration |

---

## Disclaimer

This project is the result of an **AI-supported vibe-coding** process. As with any AI-generated or AI-assisted result, there is no guarantee of correctness, completeness, or fitness for a specific purpose. The implementation, configuration, and behavior should be validated carefully in the target environment before productive use.

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

---

## License

[MIT](LICENSE)
