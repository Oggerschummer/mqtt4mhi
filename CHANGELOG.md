# Changelog

Versioning: `MAJOR.MINOR.PATCH`.

## 2.1.2 – 2026-12-05

### Fixed
- A unit in account management `aws` stayed there after a firmware update.
  `WF-RAC-HTTPS` 025/200 updated to 033/222 (account management V2) refuses
  `operatorId` `"aws"` with result 20, so every write failed. Now:
  - a firmware change drops `aws` and applies the firmware rule again
    (V2 for 033/222);
  - a write refused in `aws` mode switches the unit to V2 and is retried.
    V2 is kept even when the unit refuses the V2 registration, because
    033/222 accepts V2 writes without it.
- Tests for both paths, including a unit updated while the bridge runs.
  The 025/200 (`aws`) tests are unchanged.

### Changed
- Docker image tag `mqtt4mhi:2.1.2`.

## 2.1.1 – 2026-12-05

### Fixed
- Network scan found no units on `WF-RAC-HTTPS` 025/200: the `getDeviceInfo`
  probe used `DISCOVERY_CONNECT_TIMEOUT` (1.5 s) also as read timeout. The
  answer may now take up to `BRIDGE_COMMAND_TIMEOUT`.
- `DISCOVERY_RESCAN_INTERVAL=0` scanned continuously instead of disabling
  periodic scans.
- Units that take no account (`updateAccountInfo` result 2 in V1 and V2,
  seen on `WF-RAC-HTTPS` 025/200) could not be adopted. They are now adopted
  with account management `aws`: writes use `operatorId` `"aws"`, which these
  units accept without registration. A registered unit whose writes are
  refused and whose re-registration fails switches to `aws`.
- `getAirconStat` answering result 1 with a valid state is logged at debug
  level instead of a warning on every poll.

### Changed
- Deregistering a device in `aws` mode sends no `deleteAccountInfo`.
- Docker image tag `mqtt4mhi:2.1.1`.

## 2.1.0 – 2026-12-05

### Changed
- Devices are polled in parallel (up to 8 at a time). While a device is
  offline its requests time out after 3 s, so it no longer delays the others.
- The network scan only accepts hosts that answer `getDeviceInfo` with an
  `airconId`; other hosts with port 51443 open are no longer enrolled by
  `auto_adopt`.
- Docker healthcheck (`app.py --healthcheck`): healthy while the main loop
  runs and MQTT is connected.
- MQTT disconnects are logged.
- Removed unused imports in the network scan.

### Added
- pytest suite (`tests/`) with a simulated WF-RAC module and a fake MQTT
  client; GitHub Actions workflow running it on Python 3.11–3.13.
- `requirements-dev.txt`.

## 2.0.0 – 2026-12-05

Breaking: new MQTT interface and discovery. See README, *Upgrading from 1.x to 2.0*.

### MQTT interface
- One retained JSON document per device on `<id>/state`, published only when
  it changes; the per-field `state/<field>` topics are gone.
- Diagnostics (firmware, account mode, IP, MAC, remote list, …) on
  `<id>/info`; `<id>/firmware` is gone.
- Commands on `<id>/set` (JSON) and `<id>/set/<field>`, validated before
  sending; new writable field `hvac_mode`. Topics `command` and
  `ha/climate/...` are gone, as are the write aliases `powerful`, `down`,
  `swing` and `entrust`.
- Bridge management on `bridge/request/<action>` with answers on
  `bridge/response/<action>`; replaces `<id>/adopt|unlink|relink|deregister|enroll`,
  `discovery/scan`, `discovery/reannounce`, `registry/get` and `enroll/result`.
- `bridge/info` (version, settings, last scan) and `bridge/devices` replace
  `registry/state` and `registry/<id>/config`.
- Renamed fields: `3d_auto` → `auto_3d`, `power_consumption_w` →
  `energy_run_kwh` (it is the energy of the current run in kWh, not power).
  New `energy_total_kwh`: lifetime total accumulated by the bridge and kept
  in the registry. Removed: `entrust`, numeric `error`.
- `<id>/availability` is published on change only.
- Optional debug topic `<id>/raw` (`BRIDGE_PUBLISH_RAW`): full device answer,
  state blob as hex with state block and value segments, last command bytes.
- Retained 1.x topics are removed once on the first start.

### Home Assistant discovery
- Device-based discovery (one message per device) by default;
  `MQTT_DISCOVERY_MODE=component` for one message per entity, `off` to
  disable (removes published messages).
- All entities read `<id>/state` / `<id>/info` through value templates;
  origin, `via_device`, MAC connection and firmware versions in the device
  block; diagnostic entity category for error code, firmware, connectivity.
- Entities: climate, power, 3D auto, horizontal vane, indoor/outdoor
  temperature, energy current run and total (kWh, `total_increasing`),
  error code, firmware, connectivity. Fan and vertical-vane selects are
  covered by the climate entity.
- The bridge is its own device with connectivity, version and a scan button.
- Discovery is republished when Home Assistant sends `online` on
  `homeassistant/status`.

### Other
- Commands and bridge requests run off the MQTT network thread.
- Decoded state is logged at DEBUG instead of INFO.
- Config: removed `MQTT_RETAIN_DISCOVERY` (always retained) and
  `DISCOVERY_PROBE_OPERATOR_IDS` (unused); `bridge.publish_raw` replaces
  `publish_raw_attributes`; `config.example.yaml` matches the loader again.
- Docker image tag `mqtt4mhi:2.0.0`.

## 1.2.0 – 2026-12-05

### Fixed
- Availability no longer flaps: a device turns `offline` after 3 failed polls
  in a row. On `SIGTERM` (e.g. `docker stop`) all devices and the bridge are
  marked `offline`. Discovery entities are available only while bridge and
  device are both online (`availability_mode: all`).
- Home Assistant climate showed the last mode while the unit was off: new state
  field `hvac_mode` (`off` when off) is used as mode state.
- Home Assistant climate shared one command topic for mode, fan, swing and
  temperature, so values like `auto`/`high` were ambiguous. New per-attribute
  topics `ha/climate/<attr>/set`; the shared topic still works.
- Options that did not exist on the wire: fan `powerful` (= `high`), vertical
  vane `down` (= `down_mid`) and `swing` (= `auto`) are now write aliases only
  and no longer offered. Vertical vane decoding follows the reference (auto +
  4 positions).
- Error codes: new field `error_code` (`00`, `E<n>`, `M<nn>`); `error` stays
  numeric.
- Deregister/unlink now clear all `state/<field>` topics, `firmware`, the
  per-attribute command topics and the power-consumption and error-code
  discovery entities.
- Horizontal vane and 3D auto were reset by every command on indoor units that
  report byte 12 as a constant (legacy bus). Such units are detected; the last
  commanded values are reported and re-sent (registry: `vane_horizontal_cmd`,
  `auto_3d_cmd`, `byte12_legacy`).

### Changed
- Discovery: Entrust switch removed (duplicate of 3D auto); swing modes are the
  vertical vane positions; error sensor uses `error_code`.
- Docker image tag `mqtt4mhi:1.2.0`.

## 1.1.0 – 2026-12-04

### Added
- Support for WF-RAC module firmware with account management V2
  (`WF-RAC` 010/142, `WF-RAC-HTTPS` 033/222, `WCBN4612L` 054/999, offered since
  30 November 2026). Write commands use `apiVer` `"2.0"`, the unit's MAC as
  `operatorId`/`accountId` and `opemode: 0`; reads are unchanged.
- Account format (V1/V2) chosen per device from the firmware on every poll;
  re-registration when it changes.
- One fallback to the other format on registration result 10/20 and on
  `setAirconStat` result 2/20.
- Retained topic `mqtt4mhi/<id>/firmware` (firmware versions, account mode).
- Registry fields `mac`, `account_mode`, `account_fallback`, `firm_type`,
  `wireless_ver`, `mcu_ver`, `schema_version`.
- Version logged at startup.

### Changed
- Deregistering a V2 device no longer sends `deleteAccountInfo` (shared account).
- `operator_id` is taken from the device's `remoteList` only under V1 and only
  when the bridge's own ID is missing there.
- Docker image tag `mqtt4mhi:1.1.0`.

### Fixed
- Polling failed with an `IndexError` (device reported offline) whenever the
  outdoor temperature was below 9.7 °C or the indoor temperature below 17.2 °C:
  the raw temperature byte is now used directly as table index.
- Indoor/outdoor temperature and the electric value are read from the tagged
  4-byte blocks of the value segment instead of fixed positions.
- Commands from MQTT and the poll loop no longer reach a device concurrently
  (per-device lock, per-client request lock).
- Discovery rescans periodically and early when a device stays unreachable; a
  device's new IP address is applied to the running bridge.
- A rescan no longer overwrites name, area, model or `operator_id` of a known
  device, and no longer merges a different unit found at a known IP.
- 3D auto is encoded as in the reference implementation (command byte 12
  `0x0C`/`0x08`, receive `0x04`); `entrust` is now an alias of `3d_auto`.
- Setpoints are rounded to 0.5 °C and clamped to 18–30 °C.
- HTTP sessions are closed after each request.
- `null` firmware sections in the device answer no longer break decoding.

### Migration
- Automatic on first start: registry backup `registry.yaml.bak-1.0.0`,
  `operator_id` reset to the bridge's own ID, account format determined on the
  first poll. Device IDs and MQTT topics are unchanged.

## 1.0.0 – 2026-06-12

- Initial public release.
