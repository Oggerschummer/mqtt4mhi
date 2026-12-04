# Changelog

Versioning: `MAJOR.MINOR.PATCH`.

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
