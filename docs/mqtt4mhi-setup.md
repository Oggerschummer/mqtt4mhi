# mqtt4mhi – setup

[← Overview](../README.md)

mqtt4mhi finds your air conditioners, registers with them and publishes each unit on your
MQTT broker. Home Assistant and openHAB (Home Assistant binding) pick the units up by
themselves.

## What you need

| | |
|---|---|
| Docker (or Python 3.11+) | Raspberry Pi works too |
| An MQTT broker | e.g. Mosquitto |
| Network | The container must reach the units on port `51443` |

## Install with Docker Compose

```yaml
services:
  mqtt4mhi:
    build: .
    image: mqtt4mhi:2.1.2
    container_name: mqtt4mhi
    restart: unless-stopped
    network_mode: host
    environment:
      MQTT_HOST: "mqtt-broker.local"
      MQTT_USERNAME: ""
      MQTT_PASSWORD: ""
    volumes:
      - mqtt4mhi_data:/data

volumes:
  mqtt4mhi_data:
```

```bash
docker compose up -d --build
docker logs -f mqtt4mhi
```

- Keep `network_mode: host`: the container has to reach the units directly.
- The `/data` volume keeps the list of known units and their account data. Don't lose it.
  You can give units a `name` and `area` in `/data/registry.yaml`; both are kept.
- Stopping the container marks the bridge and all units as offline.
- The container reports itself healthy while it runs and is connected to the broker.
  Unreachable air conditioners don't make it unhealthy; they show as offline instead.

### Portainer

Deploy the repository as a stack and import [`mqtt4mhi.portainer.env`](../mqtt4mhi.portainer.env)
as environment file. Set at least `MQTT_HOST`.

## Run without Docker

```bash
pip install -r requirements.txt
cp config.example.yaml config.yaml      # then edit it
python3 app.py --config config.yaml
```

Environment variables win over values in `config.yaml`.

## Settings

The ones you usually need:

| Setting | Default | What it does |
|---|---|---|
| `MQTT_HOST` | – (required) | Your broker |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | empty | Broker login |
| `DISCOVERY_USE_MDNS` | `true` | The units announce themselves (mDNS). Set `false` if they are in another network than mqtt4mhi or are not found; mqtt4mhi then scans `DISCOVERY_SCAN_SUBNETS`. |
| `DISCOVERY_SCAN_SUBNETS` | `192.168.0.0/24,192.168.1.0/24` | Only with `DISCOVERY_USE_MDNS=false`: where to look for units |
| `BRIDGE_POLL_INTERVAL` | `30` | Seconds between status updates |
| `LOG_LEVEL` | `INFO` | `DEBUG` for more detail |

<details>
<summary>All settings</summary>

| Variable | YAML key | Default | Meaning |
|---|---|---|---|
| `LOG_LEVEL` | – | `INFO` | Log level |
| `MQTT_HOST` | `mqtt.host` | required | Broker host or IP |
| `MQTT_PORT` | `mqtt.port` | `1883` | Broker port |
| `MQTT_USERNAME` / `MQTT_PASSWORD` | `mqtt.username` / `mqtt.password` | empty | Broker login |
| `MQTT_CLIENT_ID` | `mqtt.client_id` | `mqtt4mhi` | Client ID; also part of the bridge's ID in Home Assistant |
| `MQTT_TOPIC_PREFIX` | `mqtt.topic_prefix` | `mqtt4mhi` | Root of all topics |
| `MQTT_DISCOVERY_PREFIX` | `mqtt.discovery_prefix` | `homeassistant` | Root of the Home Assistant discovery topics |
| `MQTT_DISCOVERY_MODE` | `mqtt.discovery_mode` | `device` | `device`, `component` or `off` ([details](mqtt4mhi-usage.md#home-assistant-and-openhab)) |
| `MQTT_QOS` | `mqtt.qos` | `1` | MQTT QoS |
| `BRIDGE_OPERATOR_ID` | `bridge.operator_id` | generated | ID the bridge registers with; created once and kept in `/data` |
| `BRIDGE_POLL_INTERVAL` | `bridge.poll_interval_seconds` | `30` | Seconds between status updates |
| `BRIDGE_COMMAND_TIMEOUT` | `bridge.command_timeout_seconds` | `10` | How long to wait for a unit's answer (s) |
| `BRIDGE_PERSISTENCE_FILE` | `bridge.persistence_file` | `/data/registry.yaml` | File with the known units |
| `BRIDGE_PUBLISH_RAW` | `bridge.publish_raw` | `false` | Publish raw data for debugging |
| `DISCOVERY_ENABLED` | `bridge.auto_discovery.enabled` | `true` | Search the network for units |
| `DISCOVERY_AUTO_ADOPT` | `bridge.auto_discovery.auto_adopt` | `true` | Register found units automatically |
| `DISCOVERY_USE_MDNS` | `bridge.auto_discovery.use_mdns` | `true` | Find units by their mDNS announcements; `false` = scan the network |
| `DISCOVERY_SCAN_SUBNETS` | `bridge.auto_discovery.scan_subnets` | `192.168.0.0/24,192.168.1.0/24` | Networks to scan (mDNS off) |
| `DISCOVERY_SCAN_PORTS` | `bridge.auto_discovery.scan_ports` | `51443` | Port(s) to check (mDNS off) |
| `DISCOVERY_CONNECT_TIMEOUT` | `bridge.auto_discovery.connect_timeout_seconds` | `1.5` | How long the scan waits per address (s, mDNS off) |
| `DISCOVERY_RESCAN_INTERVAL` | `bridge.auto_discovery.rescan_interval_minutes` | `30` | Minutes between searches (mDNS: a query, otherwise a scan); `0` = off (a unit that stays unreachable still triggers a search) |

</details>

## Updating

Replace the image and restart. Device IDs and the list of known units stay.
Older installations are migrated automatically on the first start.

### From 1.0.0

The unit list is converted once (backup `registry.yaml.bak-1.0.0`); the account type is
determined again on the first status update.

### From 1.x to 2.0

2.0 changed the MQTT topics and the Home Assistant announcements.

1. On the first start the old retained topics are removed once (`state/<field>`, `firmware`,
   `enroll/result`, `registry/*`, `discovery/state` and the 1.x announcements; marker file
   `.mqtt4mhi-2-topics-migrated` next to the unit list).
2. Anything that read `state/<field>` or wrote to `command`, `ha/climate/...`, `<id>/adopt`
   etc. has to use `<id>/state` (JSON), `<id>/set` and `bridge/request/...` instead.
3. Things or entities created from 1.x have to be removed and added again.
4. Renamed or removed fields: `3d_auto` → `auto_3d`; `power_consumption_w` →
   `energy_run_kwh` (kWh); `entrust` and the numeric `error` are gone (use `auto_3d` and
   `error_code`); diagnostics moved to `<id>/info`. `powerful`, `down` and `swing` are no
   longer accepted as values.
5. Settings: `MQTT_RETAIN_DISCOVERY` and `DISCOVERY_PROBE_OPERATOR_IDS` are gone; new
   `MQTT_DISCOVERY_MODE`; `BRIDGE_PUBLISH_RAW` now switches on `<id>/raw`.

Next: [Usage](mqtt4mhi-usage.md) · [Troubleshooting](troubleshooting.md)
