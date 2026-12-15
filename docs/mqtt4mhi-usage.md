# mqtt4mhi – usage

[← Overview](../README.md)

## Home Assistant and openHAB

mqtt4mhi announces every unit through Home Assistant's MQTT discovery.

- **Home Assistant:** the units appear as devices with a climate control and extra entities.
- **openHAB:** install the *Home Assistant* binding; the units appear in the inbox.
  A matching control widget: [`examples/openhab_ac_widget.yaml`](../examples/openhab_ac_widget.yaml).

What each unit offers:

| Entity | Shows / controls |
|---|---|
| Climate | on/off and mode, setpoint 18–30 °C (0.5 steps), fan, vertical vane |
| Power | on/off |
| 3D auto | automatic airflow |
| Horizontal vane | left/right position |
| Indoor / outdoor temperature | °C (indoor = sensor in the unit's housing, not the exact room temperature) |
| Energy current run / total | kWh |
| Error code, firmware, connectivity | diagnostics |

The bridge appears as its own device with its version, a connectivity sensor and a
**Scan for devices** button.

`MQTT_DISCOVERY_MODE` decides how the units are announced: `device` (default, one message
per unit), `component` (one per entity) or `off`. Both layouts work in Home Assistant and
openHAB. After switching, the old layout is removed on the next start.

## Values

Each unit has one JSON document on `mqtt4mhi/<id>/state` (`<id>` = the unit's ID, e.g.
`AABBCCFFFFFF`). It is only published when something changes.

```json
{ "power": true, "mode": "heat", "hvac_mode": "heat", "target_temperature": 21.5,
  "current_temperature": 20.7, "outdoor_temperature": 4.2, "fan": "auto",
  "vane_vertical": "auto", "vane_horizontal": "center", "auto_3d": false,
  "error_code": "00", "energy_run_kwh": 1.25, "energy_total_kwh": 312.5 }
```

| Field | Meaning |
|---|---|
| `power` | on/off |
| `mode` | `auto`, `cool`, `heat`, `dry`, `fan_only` (kept while off) |
| `hvac_mode` | `off` while off, otherwise the mode |
| `target_temperature` | setpoint °C |
| `current_temperature` / `outdoor_temperature` | °C, `null` if not reported |
| `fan` | `auto`, `quiet`, `low`, `medium`, `high` |
| `vane_vertical` | `auto`, `high`, `up_mid`, `middle`, `down_mid` |
| `vane_horizontal` | `auto`, `left`, `left_mid`, `center`, `right_mid`, `right`, `wide`, `spot` |
| `auto_3d` | 3D auto airflow |
| `error_code` | `00` = OK, otherwise `E…` / `M…` |
| `energy_run_kwh` | energy since the unit was last switched on (0.25 kWh steps) |
| `energy_total_kwh` | total energy, added up by mqtt4mhi |

Good to know:

- **Multi-split:** every running indoor unit reports the energy of the whole outdoor unit.
  Don't add up the totals of several indoor units.
- **Older indoor units** can't report the horizontal vane and 3D auto. mqtt4mhi notices this
  and shows the last values you set instead. Changes made with the IR remote are not visible
  on these units.

Rarely changing details (IP, MAC, firmware, account type, …) are on `mqtt4mhi/<id>/info`.

## Controlling a unit

Send JSON to `mqtt4mhi/<id>/set`, or a single value to `mqtt4mhi/<id>/set/<field>`:

```bash
mosquitto_pub -t "mqtt4mhi/<ID>/set" -m '{"hvac_mode": "heat", "target_temperature": 21.5, "fan": "quiet"}'
mosquitto_pub -t "mqtt4mhi/<ID>/set/power" -m "OFF"
```

- Writable: `power`, `hvac_mode`, `mode`, `target_temperature`, `fan`, `vane_vertical`,
  `vane_horizontal`, `auto_3d`.
- On/off accepts `ON`/`OFF`, `true`/`false`, `1`/`0`.
- `hvac_mode` `off` switches off; any other mode switches on in that mode.
- The setpoint is rounded to 0.5 °C and kept within 18–30 °C.
- Invalid values are ignored and logged; the valid part of a command is still sent.
- Values you don't send stay as they are on the unit.

## Online / offline

A unit goes `offline` after 3 missed status updates in a row and `online` with the next
answer (`mqtt4mhi/<id>/availability`). The bridge itself reports on
`mqtt4mhi/bridge/availability`. Treat a unit as available only while both are `online` –
Home Assistant and openHAB do this automatically.

## Bridge functions

Send to `mqtt4mhi/bridge/request/<action>`; the answer comes on
`mqtt4mhi/bridge/response/<action>`. For unit actions send the ID as payload or `{"id": "<id>"}`.

| Action | What it does |
|---|---|
| `scan` | Search now (mDNS query, or a network scan with mDNS off) |
| `reannounce` | Announce all units again (Home Assistant / openHAB) |
| `enroll` / `adopt` | Register a found unit and take it over |
| `unlink` | Stop polling a unit and hide it; keep it in the list |
| `relink` | Take an unlinked unit back |
| `deregister` | Forget a unit completely |

The list of known units is on `mqtt4mhi/bridge/devices`, bridge status on `mqtt4mhi/bridge/info`.

<details>
<summary>All topics</summary>

```text
mqtt4mhi/
├─ bridge/
│  ├─ availability          online | offline                            retained
│  ├─ info                  bridge status                               retained
│  ├─ devices               known units                                 retained
│  ├─ request/<action>      scan | reannounce | adopt | unlink | relink | deregister | enroll
│  └─ response/<action>     {"ok": true|false, "id": "...", "error": "..."}
└─ <id>/
   ├─ availability          online | offline                            retained
   ├─ state                 values (JSON), on change                    retained
   ├─ info                  diagnostics (JSON), on change               retained
   ├─ raw                   debug data per update (BRIDGE_PUBLISH_RAW)
   ├─ set                   command (JSON)
   └─ set/<field>           single value
```

Home Assistant discovery topics: `homeassistant/device/mqtt4mhi_<id>/config` (mode `device`)
or `homeassistant/<platform>/mqtt4mhi_<id>/<entity>/config` (mode `component`). Everything is
sent again when Home Assistant reports `online` on `homeassistant/status`.

</details>

## Debug data

With `BRIDGE_PUBLISH_RAW=true` every status update also publishes `mqtt4mhi/<id>/raw`: the
unit's complete answer, decoded, plus the last command sent. Use it when reporting a problem.

Next: [Devices and firmware](devices-and-firmware.md) · [Troubleshooting](troubleshooting.md)
