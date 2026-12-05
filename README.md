# mqtt4mhi

MQTT bridge for **Mitsubishi Heavy Industries WF-RAC** Wi-Fi adapters.

`mqtt4mhi` discovers WF-RAC devices on the local network, registers with them, polls their state and exposes each air conditioner as one JSON state document on MQTT, with commands on a `set` topic. It announces every device through **Home Assistant MQTT discovery**, which Home Assistant and openHAB (Home Assistant binding) both pick up. It runs in Docker, also on a Raspberry Pi, and keeps known devices in a YAML registry.

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## Features

- Automatic discovery of WF-RAC devices on configured subnets; periodic rescans follow IP changes. Only hosts that answer `getDeviceInfo` with an `airconId` count as WF-RAC devices.
- One retained JSON state per device, published only when it changes.
- Commands as JSON (`<id>/set`) or per field (`<id>/set/<field>`), validated before they are sent.
- Home Assistant MQTT discovery: one message per device (default) or per entity.
- Supports the WF-RAC module firmware with account management V2 (November 2026 and later).
- Lifetime energy total accumulated from the unit's per-run counter.
- Bridge management over MQTT (`bridge/request/...`) with responses.
- Optional raw debug topic with the undecoded device answer and the last command bytes.

---

## Architecture

```text
app.py
  └── mqtt4mhi.bridge.MqttBridge
      ├── mqtt4mhi.config         # env-first configuration loader
      ├── mqtt4mhi.registry       # YAML-backed known-device registry
      ├── mqtt4mhi.discovery      # subnet scan and WF-RAC detection
      ├── mqtt4mhi.ha_discovery   # Home Assistant discovery payloads
      └── mqtt4mhi.wfrac          # HTTPS client and WF-RAC protocol codec
```

At startup the bridge restores adopted devices from the registry and starts polling them. Devices are polled in parallel; while a device is offline its requests time out after 3 s instead of `BRIDGE_COMMAND_TIMEOUT`, so it does not delay the others. Discovery rescans every `DISCOVERY_RESCAN_INTERVAL` minutes, and earlier (at most every 5 minutes) when an adopted device has been unreachable for 3 polls in a row. A known device found at a new IP address is switched to it while running; its name, area and account data stay as registered.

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

### docker-compose.yml

```yaml
services:
  mqtt4mhi:
    build: .
    image: mqtt4mhi:2.1.2
    container_name: mqtt4mhi
    restart: unless-stopped
    network_mode: host
    environment:
      LOG_LEVEL: "INFO"
      MQTT_HOST: "mqtt-broker.local"
      MQTT_PORT: "1883"
      MQTT_USERNAME: ""
      MQTT_PASSWORD: ""
      MQTT_DISCOVERY_MODE: "device"
      BRIDGE_PERSISTENCE_FILE: "/data/registry.yaml"
      DISCOVERY_SCAN_SUBNETS: "192.168.0.0/24"
    volumes:
      - mqtt4mhi_data:/data

volumes:
  mqtt4mhi_data:
```

```bash
docker compose up -d --build
docker logs -f mqtt4mhi
```

`network_mode: host` is recommended so the bridge can reach WF-RAC devices directly on the local network. `docker stop` (SIGTERM) marks the bridge and all devices `offline` before exiting.

The image has a Docker healthcheck (`python3 app.py --healthcheck`): the container is healthy while the main loop runs and the MQTT connection is up. Unreachable air conditioners do not make it unhealthy, since a restart would not bring them back; they show up as `offline` on MQTT instead.

---

## Local execution

```bash
cp config.example.yaml config.yaml
python3 app.py --config config.yaml
```

Environment variables override YAML values when both are present.

---

## Configuration reference

| Variable | YAML | Default | Meaning |
|---|---|---|---|
| `LOG_LEVEL` | – | `INFO` | Python log level |
| `MQTT_HOST` | `mqtt.host` | required | Broker host or IP |
| `MQTT_PORT` | `mqtt.port` | `1883` | Broker port |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | `mqtt.username` / `mqtt.password` | empty | Broker credentials |
| `MQTT_CLIENT_ID` | `mqtt.client_id` | `mqtt4mhi` | Client ID; also part of the bridge's discovery ID |
| `MQTT_TOPIC_PREFIX` | `mqtt.topic_prefix` | `mqtt4mhi` | Root of all bridge topics |
| `MQTT_DISCOVERY_PREFIX` | `mqtt.discovery_prefix` | `homeassistant` | Home Assistant discovery root |
| `MQTT_DISCOVERY_MODE` | `mqtt.discovery_mode` | `device` | `device`, `component` or `off` (see below) |
| `MQTT_QOS` | `mqtt.qos` | `1` | QoS for all publications and subscriptions |
| `BRIDGE_OPERATOR_ID` | `bridge.operator_id` | generated | Stable operator UUID; persisted to `operator_id.txt` |
| `BRIDGE_POLL_INTERVAL` | `bridge.poll_interval_seconds` | `30` | Seconds between polls |
| `BRIDGE_COMMAND_TIMEOUT` | `bridge.command_timeout_seconds` | `10` | HTTPS timeout per request |
| `BRIDGE_PERSISTENCE_FILE` | `bridge.persistence_file` | `/data/registry.yaml` | Registry file |
| `BRIDGE_PUBLISH_RAW` | `bridge.publish_raw` | `false` | Publish `<id>/raw` (debugging) |
| `DISCOVERY_ENABLED` | `bridge.auto_discovery.enabled` | `true` | Network scans |
| `DISCOVERY_AUTO_ADOPT` | `bridge.auto_discovery.auto_adopt` | `true` | Enroll found devices automatically |
| `DISCOVERY_SCAN_SUBNETS` | `bridge.auto_discovery.scan_subnets` | `192.168.0.0/24,192.168.1.0/24` | Subnets to scan |
| `DISCOVERY_SCAN_PORTS` | `bridge.auto_discovery.scan_ports` | `51443` | Ports to probe |
| `DISCOVERY_CONNECT_TIMEOUT` | `bridge.auto_discovery.connect_timeout_seconds` | `1.5` | TCP connect timeout of the scan; the answer to the `getDeviceInfo` probe may take up to `BRIDGE_COMMAND_TIMEOUT` |
| `DISCOVERY_RESCAN_INTERVAL` | `bridge.auto_discovery.rescan_interval_minutes` | `30` | Minutes between scans; `0` disables periodic scans (the early rescan for unreachable devices stays) |

---

## MQTT interface

All topics are rooted at `MQTT_TOPIC_PREFIX` (default `mqtt4mhi`). `<id>` is the device's `airconId`.

```text
mqtt4mhi/
├─ bridge/
│  ├─ availability          online | offline (last will)                retained
│  ├─ info                  bridge status JSON                          retained
│  ├─ devices               registry JSON array                         retained
│  ├─ request/<action>      scan | reannounce | adopt | unlink | relink | deregister | enroll
│  └─ response/<action>     {"ok": true|false, "id": "...", "error": "..."}
└─ <id>/
   ├─ availability          online | offline                            retained
   ├─ state                 unit state JSON, on change                  retained
   ├─ info                  diagnostics JSON, on change                 retained
   ├─ raw                   debug JSON per poll (BRIDGE_PUBLISH_RAW)
   ├─ set                   JSON object with writable fields
   └─ set/<field>           single value
```

### `<id>/state`

```json
{
  "power": true,
  "mode": "heat",
  "hvac_mode": "heat",
  "target_temperature": 21.5,
  "current_temperature": 20.7,
  "outdoor_temperature": 4.2,
  "fan": "auto",
  "vane_vertical": "auto",
  "vane_horizontal": "center",
  "auto_3d": false,
  "error_code": "00",
  "energy_run_kwh": 1.25,
  "energy_total_kwh": 312.5
}
```

| Field | Meaning |
|---|---|
| `power` | Unit on/off |
| `mode` | `auto`, `cool`, `heat`, `dry`, `fan_only` (last mode, also while off) |
| `hvac_mode` | `off` while the unit is off, otherwise `mode` |
| `target_temperature` | Setpoint in °C |
| `current_temperature` / `outdoor_temperature` | °C; `null` when the unit does not report it |
| `fan` | `auto`, `quiet`, `low`, `medium`, `high` |
| `vane_vertical` | `auto`, `high`, `up_mid`, `middle`, `down_mid` |
| `vane_horizontal` | `auto`, `left`, `left_mid`, `center`, `right_mid`, `right`, `wide`, `spot` |
| `auto_3d` | 3D auto airflow |
| `error_code` | `00`, `E<n>` or `M<nn>` |
| `energy_run_kwh` | Energy of the current run as reported by the unit (0.25 kWh steps, reset at every power-on) |
| `energy_total_kwh` | Lifetime total accumulated by the bridge from `energy_run_kwh`, kept in the registry |

On a multi-split every running indoor unit reports the whole outdoor unit's energy; adding the totals of several indoor units counts it more than once.

**Horizontal vane and 3D auto on older indoor units.** Units on the legacy bus report byte 12 of the state block as a constant, so these two fields always read back as `auto`/off. When the readback disagrees with the last command twice in a row, the bridge treats the unit as such (`byte12_legacy` in `info`), reports the last commanded values instead and keeps sending them with every command. Changes made with the IR remote cannot be seen on these units.

### `<id>/info`

Diagnostics that change rarely: `aircon_id`, `ip`, `port`, `mac`, `model`, `model_nr`, `firm_type`, `wireless`, `mcu`, `account_mode` (`v1`/`v2`/`aws`), `account_fallback`, `byte12_legacy`, `vacant`, `led`, `auto_heating`, `timezone`, `remote_list`, `num_accounts`, `updated_by`.

### Commands

Writable fields: `power`, `hvac_mode`, `mode`, `target_temperature`, `fan`, `vane_vertical`, `vane_horizontal`, `auto_3d`.

- Booleans accept `ON`/`OFF`, `true`/`false`, `1`/`0`.
- `hvac_mode` `off` switches the unit off; any other value switches it on in that mode.
- `target_temperature` is rounded to 0.5 °C and clamped to 18–30 °C.
- Invalid fields or values are rejected and logged; the valid rest of a JSON command is applied.
- The unit always receives a full state block: fields not in the command are taken from a fresh read of the unit.

```bash
mosquitto_pub -t "mqtt4mhi/<AIRCON_ID>/set" -m '{"hvac_mode": "heat", "target_temperature": 21.5, "fan": "quiet"}'
mosquitto_pub -t "mqtt4mhi/<AIRCON_ID>/set/power" -m "OFF"
```

### Availability

A device turns `offline` after 3 failed polls in a row and `online` again with the next successful poll. `bridge/availability` is the MQTT last will. A consumer should treat a device as available only while both topics read `online`; the discovery payloads do (`availability_mode: all`).

### Bridge requests

Publish to `bridge/request/<action>`; the answer arrives on `bridge/response/<action>` (not retained). Device actions take `{"id": "<id>"}` or the plain ID as payload.

| Action | Payload | Effect |
|---|---|---|
| `scan` | – | Scan the configured subnets now |
| `reannounce` | – | Republish all discovery messages and `bridge/devices` |
| `enroll` | id | Register with a found device and adopt it |
| `adopt` | id | Adopt a device (enrolls it if it is not registered yet) |
| `unlink` | id | Stop polling and remove its discovery entities; keep the registry entry |
| `relink` | id | Resume an unlinked device |
| `deregister` | id | Forget a device: unregister (V1 only), clear its retained topics, delete it from the registry |

```bash
mosquitto_pub -t "mqtt4mhi/bridge/request/scan" -m ""
mosquitto_pub -t "mqtt4mhi/bridge/request/unlink" -m '{"id": "<AIRCON_ID>"}'
```

### Raw debug topic

With `BRIDGE_PUBLISH_RAW=true` every poll publishes `<id>/raw` (not retained): the complete `getAirconStat` answer, the state blob as hex with the 18-byte state block and the value-segment blocks split out, and the last command sent (fields, command and receive halves as hex, result code).

---

## Home Assistant discovery

`MQTT_DISCOVERY_MODE` selects the layout:

| Mode | Topics |
|---|---|
| `device` (default) | `homeassistant/device/mqtt4mhi_<id>/config`, all entities of a device in one message |
| `component` | `homeassistant/<platform>/mqtt4mhi_<id>/<entity>/config`, one message per entity |
| `off` | none; previously published messages are removed |

Switching the mode removes the other layout's messages on the next start. When Home Assistant publishes `online` on `homeassistant/status`, all messages are sent again.

Entities per air conditioner (all read `<id>/state` or `<id>/info` through value templates):

| Entity | Platform | Notes |
|---|---|---|
| climate | `climate` | modes incl. `off`; fan modes; swing modes = vertical vane positions; 18–30 °C in 0.5 steps |
| power | `switch` | |
| auto_3d | `switch` | |
| vane_horizontal | `select` | |
| indoor_temperature, outdoor_temperature | `sensor` | °C, `measurement` |
| energy_run, energy_total | `sensor` | kWh, `total_increasing` |
| error_code | `sensor` | diagnostic |
| firmware | `sensor` | diagnostic; attributes from `info` |
| connectivity | `binary_sensor` | diagnostic; follows `<id>/availability` and stays available itself |

The bridge is announced as its own device (`mqtt4mhi_bridge_<client_id>`) with a connectivity sensor, its version and a *Scan for devices* button; every air conditioner names it as `via_device`.

openHAB: the Home Assistant binding documents support for both layouts. If no thing appears in the inbox with `device`, use `component`. Things created from the 1.x discovery have to be removed and added again from the inbox.

---

## Registry

Known devices are stored in `BRIDGE_PERSISTENCE_FILE` (default `/data/registry.yaml`) and published, without internal fields, on `bridge/devices`. Per device it keeps address and identity, account data (`account_mode`, `account_fallback`, `mac`), firmware versions, the byte-12 state (`vane_horizontal_cmd`, `auto_3d_cmd`, `byte12_legacy`) and the energy total (`energy_total_kwh`, `energy_run_last_kwh`). Name and area set in the file are used for discovery and kept across rescans.

---

## Firmware and account management V2

Since 30 November 2026 the Smart M-Air app offers new WF-RAC module firmware (`WF-RAC` 010/142, `WF-RAC-HTTPS` 033/222, `WCBN4612L` 054/999). It uses **account management V2**: state can still be read with the old request format, but every write is refused (`result` 20, or 2 on `WF-RAC-HTTPS`). The update cannot be undone.

Under V2 the three write commands (`setAirconStat`, `updateAccountInfo`, `deleteAccountInfo`) are sent with `apiVer` `"2.0"` and the unit's MAC as `operatorId`/`accountId`; `setAirconStat` also carries `"opemode": 0`. Reads stay at `apiVer` `"1.0"` with the bridge's own operator ID.

mqtt4mhi picks the format per device on every poll, the same way the official app does, from the versions in the `getAirconStat` answer:

- model 3 (ZT series): V2 from wireless version 40;
- all other models: V2 for MCU version 140–199 or 220–299;
- otherwise V1.

When the format changes (e.g. the firmware is updated in the app while the bridge runs), the device is registered again right away. If a registration is refused with result 10/20, or a write with result 2/20, the other format is tried once; if it works, the device stays on it (`account_fallback`). Under V2 all clients, the official app included, share one account, so **deregistering a V2 device does not send `deleteAccountInfo`**. The detected firmware and format are part of `<id>/info`.

### Units without accounts (`aws`)

`WF-RAC-HTTPS` 025/200 (seen in December 2026) takes no new accounts: `updateAccountInfo` is refused with result 2 in both formats, even with all four slots free. State can be read with any operator ID (`getAirconStat` answers result 1 with a valid state), and `setAirconStat` is accepted with `operatorId` `"aws"` without registration, but refused (result 2) with the bridge's own ID.

When registration is refused, mqtt4mhi adopts the device anyway with `account_mode` `aws`: reads use the bridge's operator ID, writes use `"aws"` (`apiVer` `"1.0"`). A registered device whose writes are refused and whose re-registration fails switches to `aws` as well. The mode is kept in the registry; deregistering such a device sends no `deleteAccountInfo`.

After a firmware update the unit leaves `aws` and follows the firmware rule again. Updating `WF-RAC-HTTPS` 025/200 to 033/222 (seen in December 2026) switches it to V2: the update removes the app's account and leaves the unit's MAC as the only account; `"aws"` is then refused with result 20, V2 writes are accepted. A write refused in `aws` mode also switches the unit to V2.

---

## Upgrading

### From 1.x to 2.0

2.0 replaces the MQTT interface and the discovery messages. Device IDs and the registry stay.

1. On the first start the bridge removes the retained topics of 1.x once: `state/<field>`, `firmware`, `enroll/result`, `registry/*`, `discovery/state` and the 1.x discovery messages (marker file `.mqtt4mhi-2-topics-migrated` next to the registry).
2. Consumers that read `state/<field>` topics or wrote to `command`, `ha/climate/...`, `<id>/adopt` etc. have to move to `<id>/state` (JSON), `<id>/set` and `bridge/request/...`.
3. Things or entities created from the 1.x discovery have to be removed and added again from the new discovery.
4. Renamed or removed fields: `3d_auto` → `auto_3d`; `power_consumption_w` → `energy_run_kwh` (it always was energy in kWh, not power); `entrust` and the numeric `error` are gone (use `auto_3d` and `error_code`); diagnostics moved to `<id>/info`. The write aliases `powerful`, `down` and `swing` are no longer accepted.
5. Config: `MQTT_RETAIN_DISCOVERY` and `DISCOVERY_PROBE_OPERATOR_IDS` are gone (discovery is always retained); new `MQTT_DISCOVERY_MODE`; `BRIDGE_PUBLISH_RAW` now enables the `<id>/raw` topic (YAML key `bridge.publish_raw`).

### From 1.0.0

The registry is migrated automatically on the first start (backup `registry.yaml.bak-1.0.0`, operator ID reset to the bridge's own, account format determined on the first poll).

---

## Logging

INFO: startup, broker connection, discovery and enrollment, registry migration, firmware and account management changes, received commands and command results, availability changes. DEBUG adds HTTPS request and response bodies, decoded state blobs, command encoding and merge details.

---

## Troubleshooting

### No devices discovered

Check direct network access to the device:

```bash
curl -sk -X POST https://<DEVICE_IP>:51443/beaver/command/getDeviceInfo \
  -H 'Content-Type: application/json' \
  -d '{"apiVer":"1.0","command":"getDeviceInfo","deviceId":"probe","operatorId":"probe","timestamp":1}'
```

If that fails, check network reachability, `DISCOVERY_SCAN_SUBNETS` and Docker host networking.

### Commands do not take effect

Check the log for `rejected` (invalid field or value) and for `setAirconStat ... answered result`. If state is read but every command is refused with result 2 or 20, look at `account_mode` in `<id>/info`: the unit probably runs firmware with account management V2, or takes no accounts at all (`aws`); see above. `BRIDGE_PUBLISH_RAW=true` shows the bytes sent and received.

### Entities do not appear

Publish `bridge/request/reannounce`, check `MQTT_DISCOVERY_MODE` and `MQTT_DISCOVERY_PREFIX`, and remove things or entities left over from 1.x.

---

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests need neither a broker nor a device: they replace the MQTT client and simulate a WF-RAC module (account formats V1/V2, legacy bus, energy counter). GitHub Actions runs them on every push for Python 3.11–3.13.

---

## Security notes

- WF-RAC devices use self-signed TLS certificates on port `51443`, so certificate verification is disabled for device communication.
- Under account management V2 the unit's MAC (visible on the network) is the account; it is not an access control.
- Keep MQTT credentials in environment variables or an uncommitted config file.

---

## Files of interest

| File | Role |
|---|---|
| `app.py` | Entry point and logging bootstrap |
| `mqtt4mhi/bridge.py` | MQTT interface, polling, commands, device management |
| `mqtt4mhi/ha_discovery.py` | Home Assistant discovery payloads |
| `mqtt4mhi/wfrac.py` | WF-RAC protocol client and codec |
| `mqtt4mhi/discovery.py` | Network scan |
| `mqtt4mhi/registry.py` | YAML-backed device registry |
| `mqtt4mhi/config.py` | Configuration loader |
| `docker-compose.yml` | Docker Compose deployment |
| `config.example.yaml` | Example configuration |
| `tests/` | pytest suite with a simulated WF-RAC module |

---

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

---

## Disclaimer

This project is the result of an **AI-supported vibe-coding** process. As with any AI-generated or AI-assisted result, there is no guarantee of correctness, completeness, or fitness for a specific purpose. The implementation, configuration, and behavior should be validated carefully in the target environment before productive use.

---

## License

[MIT](LICENSE)
