# References & Acknowledgements

mqtt4mhi and the openHAB binding `mhi-wfrac` would not have been possible without the
community projects that decoded the WF-RAC protocol and the behaviour of the modules.
This page lists every source and what was taken from it.

---

## WF-RAC Protocol

| # | Source | Role in this project |
|---|--------|----------------------|
| 1 | [HA Community – Mitsubishi WF-RAC Smart M-Air](https://community.home-assistant.io/t/mitsubishi-wifi-module-wf-rac-smart-m-air/411025) | Primary protocol reverse-engineering thread. HTTP API endpoints, JSON body format, `airconStat` byte layout, CRC16-CCITT calculation, and `updateAccountInfo` / `deleteAccountInfo` operator-ID registration flow. |
| 2 | [ioBroker Forum – WF-RAC protocol notes](https://forum.iobroker.net/assets/uploads/files/1671273723273-mitsubishi-wf-rac.txt) | Byte-level documentation of `airconStat` and `airconStatCmd`/`airconStatRecv` blobs, temperature lookup tables, mode/fan/vane encodings. |
| 4 | [jeatheak/Mitsubishi-WF-RAC-Integration](https://github.com/jeatheak/Mitsubishi-WF-RAC-Integration) (now [blues-sechseck/Mitsubishi-WF-RAC-Integration](https://github.com/blues-sechseck/Mitsubishi-WF-RAC-Integration)) — *MIT licence* | Home Assistant custom component. `rac_parser.py` is the canonical encoding reference for `airconStatCmd`/`airconStatRecv` byte construction. The temperature lookup tables, `_crc16_ccitt`, `build_update` and the `airconStat` decoding in `wfrac.py` (and their Java port) are derived from it; its copyright notice is in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). |
| 5 | [KRomstedt/wfrac](https://github.com/KRomstedt/wfrac) | HA custom component. Referenced for `setAirconStat` contents field naming (`airconId`, `airconStatCmd`, `airconStatRecv`) and HTTPS-on-51443 transport confirmation. |
| 6 | [d4rkd0s/WF-RAC](https://github.com/d4rkd0s/WF-RAC) | Node-RED flows. Additional confirmation of JSON payload structure and enrollment flow. |
| 6a | [blues-sechseck/Mitsubishi-WF-RAC-Integration](https://github.com/blues-sechseck/Mitsubishi-WF-RAC-Integration) — `docs/wf-rac-module-reference.md` | Account management V2: V2 envelope for write commands, firmware rule for choosing V1/V2, result codes 2/20, no `deleteAccountInfo` under V2; `operatorId` `"aws"` accepted unregistered on `WF-RAC-HTTPS` 025. |
| 6b | [blues-sechseck/pywfrac](https://github.com/blues-sechseck/pywfrac) | Protocol library of the above; confirmed that `opemode` is a top-level request field and the registration fallback on result 10/20. |

---

## openHAB binding

The binding (`openhab-binding-mhi-wfrac/`) is a Java port of `mqtt4mhi/wfrac.py` and the
account handling in `mqtt4mhi/bridge.py`; it uses the WF-RAC sources above through them.

| # | Source | Role |
|---|--------|------|
| 6c | [openHAB core 5.2.x](https://github.com/openhab/openhab-core) — *EPL-2.0* | APIs the binding compiles against (thing handlers, bridge, discovery, inbox, storage); jars taken from the [openHAB distribution release](https://github.com/openhab/openhab-distro/releases). |
| 6d | [Gson](https://github.com/google/gson) — *Apache-2.0* | JSON handling (provided by openHAB at runtime). |

---

## MQTT & Home Assistant Discovery

| # | Source | Role |
|---|--------|------|
| 7 | [Home Assistant – MQTT Discovery](https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery) | Canonical specification for discovery topic format, required payload fields, and `device` object structure used in `publish_discovery()`. |
| 8 | [Home Assistant – MQTT Climate integration](https://www.home-assistant.io/integrations/climate.mqtt/) | Topic naming conventions for `mode_cmd_t`, `temp_cmd_t`, `fan_mode_cmd_t`, `swing_mode_cmd_t`. |
| 9 | [Eclipse Paho MQTT Python – paho-mqtt v2](https://eclipse.dev/paho/index.php?page=clients/python/index.php) — *EPL-2.0 / EDL-1.0* | MQTT client library used for all broker communication. `CallbackAPIVersion.VERSION2` required for paho-mqtt ≥ 2.0. |

---

## Docker & Infrastructure

| # | Source | Role |
|---|--------|------|
| 10 | [Docker Compose file reference](https://docs.docker.com/compose/compose-file/) | Schema for `docker-compose.yml`. `network_mode: host` required for LAN device reachability. |
| 11 | [python:3.11-slim (Docker Hub)](https://hub.docker.com/_/python) | Base image. ARM64-compatible for Raspberry Pi 4/5. |

---

## Security Note

The WF-RAC firmware uses a self-signed TLS certificate on port 51443. All
community implementations use `verify=False` with `urllib3.InsecureRequestWarning`
suppressed because the firmware certificate cannot be replaced. This is confirmed
by references [4], [5] and [6].

---

## Licence Summary of Dependencies

| Package | Licence |
|---------|---------|
| paho-mqtt | EPL-2.0 / EDL-1.0 |
| requests | Apache-2.0 |
| pyyaml | MIT |
| urllib3 | MIT |
| Python standard library | PSF-2.0 |

This project is released under the **MIT licence** (see `LICENSE`).

---

*Last updated: 2026-12-06*
