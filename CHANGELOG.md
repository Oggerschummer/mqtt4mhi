# Changelog

Versioning: `MAJOR.MINOR.PATCH`.

## Unreleased

### Changed
- The openHAB binding `mhi-wfrac` moved to its own repository,
  [openhab-binding-mhi-wfrac](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac). Its releases up
  to 1.3.0 stay here and are also available there. The codec-vector generator and the unit simulator for it moved to `tools/`.

### Added
- Native openHAB binding `mhi-wfrac` 1.0.0 in `openhab-binding-mhi-wfrac/` (bridge with
  network scan and defaults, aircon things), versioned separately; see its
  [CHANGELOG](https://github.com/Oggerschummer/openhab-binding-mhi-wfrac/blob/main/CHANGELOG.md). mqtt4mhi itself is unchanged.
- Acknowledgements of the community projects that decoded the WF-RAC protocol.
- CI: current action versions; release workflow that attaches the binding jar to
  releases tagged `mhi-wfrac-<version>`.
- Documentation reorganised: short README, guides in `docs/` (setup, usage, devices and
  firmware, troubleshooting, development).

## 2.1.2 – 2026-12-05

### Fixed
- Units in account mode `aws` switch to V2 after a firmware update (e.g.
  `WF-RAC-HTTPS` 025/200 → 033/222) or when a write in `aws` mode is refused.

## 2.1.1 – 2026-12-05

### Added
- Account mode `aws` for units that refuse every registration
  (`WF-RAC-HTTPS` 025/200): writes use `operatorId` `"aws"`.

### Fixed
- Network scan: the `getDeviceInfo` probe waits up to `BRIDGE_COMMAND_TIMEOUT`
  for the answer (slow units were not found).
- `DISCOVERY_RESCAN_INTERVAL=0` disables periodic scans.
- `getAirconStat` result 1 with a valid state is no longer logged as a warning.

## 2.1.0 – 2026-12-05

### Changed
- Devices are polled in parallel; offline devices time out after 3 s.
- The network scan only accepts hosts that answer `getDeviceInfo` with an
  `airconId`.

### Added
- Docker healthcheck (`app.py --healthcheck`).
- pytest suite with a simulated WF-RAC module; GitHub Actions workflow.

## 2.0.0 – 2026-12-05

Breaking: new MQTT interface and discovery. See [Updating from 1.x to 2.0](docs/mqtt4mhi-setup.md#from-1x-to-20).

### Changed
- One retained JSON document per device on `<id>/state`; diagnostics on
  `<id>/info`.
- Commands on `<id>/set` (JSON) and `<id>/set/<field>`, validated; new field
  `hvac_mode`.
- Bridge management on `bridge/request/<action>` / `bridge/response/<action>`;
  status on `bridge/info` and `bridge/devices`.
- Fields: `auto_3d` (was `3d_auto`), `energy_run_kwh` (was
  `power_consumption_w`), new `energy_total_kwh`; `entrust` and numeric `error`
  removed.
- Home Assistant discovery per device (default) or per entity
  (`MQTT_DISCOVERY_MODE`); the bridge is its own device.

### Added
- Optional debug topic `<id>/raw` (`BRIDGE_PUBLISH_RAW`).

### Removed
- `MQTT_RETAIN_DISCOVERY`, `DISCOVERY_PROBE_OPERATOR_IDS`.

## 1.2.0 – 2026-12-05

### Fixed
- Availability: `offline` only after 3 failed polls; all devices `offline` on
  shutdown.
- Home Assistant climate: `hvac_mode` state, separate command topics per
  attribute.
- Horizontal vane and 3D auto on indoor units with a legacy bus.

### Added
- `error_code` (`00`, `E<n>`, `M<nn>`).

## 1.1.0 – 2026-12-04

### Added
- Account management V2 (firmware e.g. `WF-RAC` 010/142, `WF-RAC-HTTPS`
  033/222, `WCBN4612L` 054/999); format chosen per device from the firmware.

### Fixed
- Polling crashed at low indoor or outdoor temperatures.
- Concurrent requests to one device.
- Rescans follow IP changes without overwriting known device data.
- 3D auto encoding; setpoints rounded to 0.5 °C and limited to 18–30 °C.

## 1.0.0 – 2026-06-12

- Initial release.
