# mqtt4mhi

Local control of **Mitsubishi Heavy Industries** air conditioners with the **WF-RAC** Wi-Fi
module (Smart M-Air app). No cloud: everything stays in your home network.

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Two ways to do it:

| | ① **mqtt4mhi** (MQTT bridge) | ② **mhi-wfrac** (openHAB binding) |
|---|---|---|
| What it is | Small Docker container | Add-on for openHAB 5.2 |
| Works with | Home Assistant, openHAB, anything that speaks MQTT | openHAB only |
| Needs | Docker and an MQTT broker | Nothing else |
| Finds units by itself | yes | yes |
| Languages | English | 28 languages (openHAB UI) |
| Get it | [`docker-compose.yml`](docker-compose.yml) | [Download jar 1.3.0](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/releases/download/mhi-wfrac-1.3.0/org.openhab.binding.mhiwfrac-1.3.0.jar) |
| Docs | [Setup](docs/mqtt4mhi-setup.md) · [Usage](docs/mqtt4mhi-usage.md) | [Binding guide](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac) (own repository) |

**Which one?** Using openHAB only → ②. Home Assistant, several systems or MQTT anyway → ①.
Both use the same, tested protocol code and can run side by side during a switch-over.

## Supported devices

Indoor units with the WF-RAC Wi-Fi module, also after the firmware update of
November 2026 (new "account management", see [Devices and firmware](docs/devices-and-firmware.md)).
Tested with `WF-RAC-HTTPS` modules, firmware 025/200 and 033/222.

## Quick start

**① mqtt4mhi**

1. Copy [`docker-compose.yml`](docker-compose.yml) and set `MQTT_HOST` to your broker.
2. `docker compose up -d --build`
3. The units are found and appear in Home Assistant / the openHAB inbox (Home Assistant binding).

Details: [Setup](docs/mqtt4mhi-setup.md).

**② openHAB binding**

1. [Download the binding jar 1.3.0](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/releases/download/mhi-wfrac-1.3.0/org.openhab.binding.mhiwfrac-1.3.0.jar)
   ([release notes](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/releases/tag/mhi-wfrac-1.3.0)) and copy it into openHAB's `addons` folder.
2. Add **WF-RAC Bridge** from the inbox.
3. About 10 s later the units appear in the inbox. Add them.

Details: [Binding guide](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac). The binding has its own repository since December 2026.

## Documentation

| Topic | For |
|---|---|
| [mqtt4mhi setup](docs/mqtt4mhi-setup.md) | Installing and configuring the MQTT bridge |
| [mqtt4mhi usage](docs/mqtt4mhi-usage.md) | Values, commands, Home Assistant / openHAB integration |
| [openHAB binding](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac) | Installing and using the binding |
| [Devices and firmware](docs/devices-and-firmware.md) | Firmware updates, the Smart M-Air app, IP changes |
| [Troubleshooting](docs/troubleshooting.md) | Units not found, commands not working, logging |
| [Development](docs/development.md) | How it works inside, tests, building |
| [CHANGELOG](CHANGELOG.md) · [Binding CHANGELOG](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/blob/main/CHANGELOG.md) | What changed |
| [REFERENCES](REFERENCES.md) | Sources and licences |

## Acknowledgements

mqtt4mhi and the openHAB binding `mhi-wfrac` would not have been possible without the
community projects that decoded the WF-RAC protocol and the behaviour of the modules.
Many thanks to everyone who took part, especially:

- the contributors of the [Home Assistant community thread on the WF-RAC / Smart M-Air module](https://community.home-assistant.io/t/mitsubishi-wifi-module-wf-rac-smart-m-air/411025),
  where the local interface of the module was first worked out;
- the author of the [ioBroker protocol notes](https://forum.iobroker.net/assets/uploads/files/1671273723273-mitsubishi-wf-rac.txt)
  (detailed description of the data the module sends and expects);
- [jeatheak/Mitsubishi-WF-RAC-Integration](https://github.com/jeatheak/Mitsubishi-WF-RAC-Integration)
  (how commands are built);
- [KRomstedt/wfrac](https://github.com/KRomstedt/wfrac)
  (client implementation, reading the unit's state);
- [d4rkd0s/WF-RAC](https://github.com/d4rkd0s/WF-RAC) (message structure, registration);
- [blues-sechseck/Mitsubishi-WF-RAC-Integration](https://github.com/blues-sechseck/Mitsubishi-WF-RAC-Integration)
  and [blues-sechseck/pywfrac](https://github.com/blues-sechseck/pywfrac)
  (the new account management of the November 2026 firmware).

What was taken from which source: [REFERENCES.md](REFERENCES.md).

## Disclaimer

This project is the result of an **AI-supported vibe-coding** process. As with any
AI-generated or AI-assisted result, there is no guarantee of correctness, completeness or
fitness for a specific purpose. Check the behaviour carefully in your own setup before
relying on it.

## License

[MIT](LICENSE)
