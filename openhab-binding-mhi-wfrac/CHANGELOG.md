# Changelog – mhi-wfrac openHAB binding

Versioning: `MAJOR.MINOR.PATCH`.

## 1.0.0 – 2026-12-06

First version. Protocol and account management ported from mqtt4mhi 2.1.2.

### Added
- Bridge `mhi-wfrac:bridge`, offered in the inbox while none exists (random 10-digit hex
  ID, created once and stored): network scan settings (subnets, preset
  `auto, 192.168.0.0/24, 192.168.1.0/24`; port; connect timeout; background interval),
  IP-change following, and defaults for poll interval and timeout of its air conditioners.
  It scans by itself after start and after each settings change.
- Thing `mhi-wfrac:aircon` (bound to the bridge) with channels for power, HVAC mode, mode, setpoint, fan,
  vanes, 3D auto, temperatures, energy (run / total), error code and a raw debug channel.
- Account management V1 / V2 / aws, firmware rule, fallbacks, no account deletion under V2/aws.
- Legacy-bus handling for byte 12, lifetime energy counter.
- Network scan discovery per bridge (port 51443, `getDeviceInfo` with `airconId`).
- Commands within 300 ms are combined into one write.
- README in plain language: setup, everyday use (incl. switching off the periodic search),
  settings, channels; acknowledgements of the community projects that decoded the protocol.
- Build without Maven (`build.sh`). Releases tagged `mhi-wfrac-<version>` get the jar
  attached automatically. Tests: simulator ports and differential codec vectors
  from the Python implementation.
