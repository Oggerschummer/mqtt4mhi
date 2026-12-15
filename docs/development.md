# Development

[← Overview](../README.md)

## How it fits together

```text
WF-RAC units ⇄ mqtt4mhi ⇄ MQTT broker ⇄ Home Assistant / openHAB      ① MQTT bridge (Python)
WF-RAC units ⇄ openHAB (WF-RAC bridge + aircon things)                 ② binding (Java, own repository)
```

The binding [mhi-wfrac](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac) is a Java port of `mqtt4mhi/wfrac.py` and the account handling in
`mqtt4mhi/bridge.py`. It lives in its own repository since December 2026; its tests check the
Java codec against vectors generated from the Python one (`tools/gen_vectors.py`).

### mqtt4mhi

```text
app.py
  └── mqtt4mhi.bridge.MqttBridge     MQTT interface, polling, commands, device management
      ├── mqtt4mhi.config            settings (environment first, then YAML)
      ├── mqtt4mhi.registry          known units (YAML file)
      ├── mqtt4mhi.discovery         network scan
      ├── mqtt4mhi.ha_discovery      Home Assistant discovery messages
      └── mqtt4mhi.wfrac             HTTPS client and protocol codec
```

- Units are polled in parallel. While a unit is offline its requests time out after 3 s
  instead of `BRIDGE_COMMAND_TIMEOUT`, so it doesn't delay the others.
- Discovery runs every `DISCOVERY_RESCAN_INTERVAL` minutes, and earlier (at most every
  5 min) when a unit has been unreachable for 3 polls. A known unit found at a new address
  is switched over; its name, area and account data stay.
- A scan only accepts hosts that answer `getDeviceInfo` with an `airconId`.
- Every command sends a full state block: missing fields come from a fresh read of the unit.
- Docker healthcheck: `python3 app.py --healthcheck` (main loop running, MQTT connected).

**Registry** (`BRIDGE_PERSISTENCE_FILE`, published without internal fields on
`bridge/devices`): address and identity, account data (`account_mode`, `account_fallback`,
`mac`), firmware versions, byte-12 state (`vane_horizontal_cmd`, `auto_3d_cmd`,
`byte12_legacy`) and energy (`energy_total_kwh`, `energy_run_last_kwh`). `name` and `area`
set in the file are used for discovery and kept across rescans.

**`<id>/info` fields:** `aircon_id`, `ip`, `port`, `mac`, `model`, `model_nr`, `firm_type`,
`wireless`, `mcu`, `account_mode`, `account_fallback`, `byte12_legacy`, `vacant`, `led`,
`auto_heating`, `timezone`, `remote_list`, `num_accounts`, `updated_by`.

**Raw topic** (`BRIDGE_PUBLISH_RAW`): complete `getAirconStat` answer, state blob as hex with
the 18-byte state block and the value-segment blocks split out, and the last command
(fields, command and receive halves as hex, result code).

**Legacy bus (byte 12):** older indoor units report byte 12 of the state block as a constant,
so horizontal vane and 3D auto read back as `auto`/off. After two mismatches with the last
command in a row the unit is flagged (`byte12_legacy`), the commanded values are reported and
re-sent with every command. Any other byte-12 value clears the flag.

### Protocol in short

- `POST https://<ip>:51443/beaver/command/<command>`, self-signed certificate.
- Body: `{"apiVer","command","deviceId","operatorId","timestamp"[,"contents"]}`.
- State: `airconStat`, base64; byte layout and value segments documented at the top of
  `mqtt4mhi/wfrac.py` and in `AirconStatCodec.java`.
- Account types and selection: [Devices and firmware](devices-and-firmware.md#accounts-on-the-unit).

## Tests

`pip install -r requirements-dev.txt && python -m pytest`: simulated module (V1/V2/`aws`,
firmware updates, legacy bus, energy), no broker or unit needed. GitHub Actions runs them on
Python 3.11–3.13.

**Tools for the binding** (run from the repository root, need the packages of
`requirements-dev.txt`):

- `python3 tools/gen_vectors.py` regenerates the binding's codec test vectors from `wfrac.py`.
  It writes into a checkout of the binding next to this one
  (`../openhab-binding-mhi-wfrac/src/test/resources/vectors.json`) or into the path given as
  argument. Run it after a codec change and commit the vectors in the binding.
- `python3 tools/fake_unit_server.py` serves the simulated unit over plain HTTP, for testing a
  running openHAB without units. Several units: one process each on its own loopback address
  (`--bind 127.0.0.2 --mac AABBCCFFFFFF`, …), and the bridge's mDNS switched off and its
  *Subnets* set to these addresses (the simulator does not announce itself).

## Files

| Path | Role |
|---|---|
| `app.py` | mqtt4mhi entry point |
| `mqtt4mhi/` | mqtt4mhi package (see above) |
| `tests/` | pytest suite |
| `tools/` | Codec vectors and unit simulator for the binding (see Tests) |
| `docker-compose.yml`, `Dockerfile`, `mqtt4mhi.portainer.env`, `config.example.yaml` | Deployment and example settings |
| `examples/openhab_ac_widget.yaml` | openHAB Main UI widget for mqtt4mhi units |
| `docs/` | This documentation |

Versioning: `MAJOR.MINOR.PATCH`. Building and releasing the binding: see its
[development guide](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/blob/main/docs/development.md).
