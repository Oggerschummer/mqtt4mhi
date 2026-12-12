# Development

[← Overview](../README.md)

## How it fits together

```text
WF-RAC units ⇄ mqtt4mhi ⇄ MQTT broker ⇄ Home Assistant / openHAB      ① MQTT bridge (Python)
WF-RAC units ⇄ openHAB (WF-RAC bridge + aircon things)                 ② binding (Java)
```

The binding is a Java port of `mqtt4mhi/wfrac.py` and the account handling in
`mqtt4mhi/bridge.py`. Its tests check the Java codec against the Python one.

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

### openHAB binding

| Package | Content |
|---|---|
| `internal.protocol` | codec, client, account handling, simulator-testable `WfracDevice` (no openHAB dependency) |
| `internal` | handler factory, constants, `MhiWfracBridgeConfigDescriptionProvider` (adds the scan settings to a bridge with `useMdns` off) |
| `internal.handler` | `MhiWfracBridgeHandler` (settings, discovery trigger, IP following), `MhiWfracHandler` (one unit) |
| `internal.discovery` | bridge offer (ID stored once in openHAB's storage), per-bridge discovery: mDNS listener on `_beaver._tcp.local.` (default) or network scan |

- Commands arriving within 300 ms are combined into one `setAirconStat`.
- REFRESH commands for all channels are combined into one poll.
- HTTPS with an own trust-all SSL context for these connections only; falls back to HTTP.
- Operator ID (V1): derived from the thing UID unless set; account state, firmware and
  energy counter are kept in the thing properties.
- The time zone sent on registration is openHAB's regional setting.

### Translations (binding)

`openhab-binding-mhi-wfrac/src/main/resources/OH-INF/i18n/`: `mhi-wfrac.properties` is the English
base and must match `thing-types.xml` and `addon.xml`; `mhi-wfrac_<language>.properties` holds
one file per language (UTF-8, same keys). Status texts use the keys `offline.*` and `online.*`
with `{0}` for the value. To correct a language, edit its file; to add one, copy the English
file and translate the values, never the keys. Channel IDs, option values and parameter names
stay English. `I18nTest` checks that every file has exactly the keys and placeholders of the
English file, that the list of languages matches, and that texts with `{0}` contain no single
straight quote (MessageFormat would drop the rest of the text).

## Tests

| | Command | What |
|---|---|---|
| mqtt4mhi | `pip install -r requirements-dev.txt && python -m pytest` | Simulated module (V1/V2/`aws`, firmware updates, legacy bus, energy), no broker or unit needed |
| Binding | `cd openhab-binding-mhi-wfrac && mvn verify` | Ports of the mqtt4mhi tests against a Java simulator, plus codec vectors generated from `wfrac.py` (`tools/gen_vectors.py`) |

GitHub Actions runs the Python tests (3.11–3.13), regenerates the codec vectors and fails if
they differ, builds and tests the binding with Maven against openHAB 5.2.5 and 5.3.0.M6 and keeps
the 5.2.5 jar as artifact `mhi-wfrac-binding`.

**Testing a running openHAB without units:** `openhab-binding-mhi-wfrac/tools/fake_unit_server.py`
serves the simulated unit over HTTP. Several units: one process each on its own loopback
address (`--bind 127.0.0.2 --mac AABBCCFFFFFF`, …), and the bridge's mDNS switched off and
its *Subnets* set to these addresses (the simulator does not announce itself).

## Building the binding

Needs JDK 21 and Maven 3.9 or later (macOS: `brew install maven`; if Homebrew also installed a newer
JDK, point Maven at JDK 21 with `JAVA_HOME`).

```bash
cd openhab-binding-mhi-wfrac
mvn verify                             # build + tests -> target/org.openhab.binding.mhiwfrac-<version>.jar
mvn verify -Dohc.version=5.3.0.M6      # compile and test against another openHAB core version
mvn spotless:apply                     # reformat to the openHAB code style (the build checks it)
```

`pom.xml` inherits openHAB's official add-on parent POM (`org.openhab.addons.reactor.bundles`,
from openHAB's Maven repository). The build is therefore the same as for a bundle in
`openhab-addons`: Eclipse compiler with null analysis, bnd generates `MANIFEST.MF` and the
`OSGI-INF/` component descriptors from the `@Component` annotations, Spotless checks the code
style, the thing-type XML is validated against openHAB's schema and the Karaf feature is resolved.
Not run: the EPL license-header check (the binding is MIT) and the static code analysis (SAT),
which both need files of the `openhab-addons` checkout.

The parent's version is the openHAB release the binding is built against by default. Raise it in
`pom.xml` when a newer openHAB becomes the baseline.

## Releasing the binding

1. Set the new version in `<version>` of `openhab-binding-mhi-wfrac/pom.xml` and add it to the binding
   CHANGELOG; merge into `main`.
2. Create a GitHub release with the tag `mhi-wfrac-<version>` (e.g. `mhi-wfrac-1.0.0`).
3. The workflow `release-binding.yml` builds and tests the binding and attaches
   `org.openhab.binding.mhiwfrac-<version>.jar` to the release. It stops if the tag does not
   match that version.
4. Point the download links to the new release: `README.md` (table and section ②) and
   `openhab-binding-mhi-wfrac/README.md` (*Download*), and the jar link in the marketplace post.

Release downloads stay until the release is deleted. Releases of mqtt4mhi use plain version
tags (e.g. `2.1.2`) and are ignored by this workflow. Every push also builds the jar as a CI
artifact `mhi-wfrac-binding` (logged-in users only, kept 90 days).

## Files

| Path | Role |
|---|---|
| `app.py` | mqtt4mhi entry point |
| `mqtt4mhi/` | mqtt4mhi package (see above) |
| `tests/` | pytest suite |
| `docker-compose.yml`, `Dockerfile`, `mqtt4mhi.portainer.env`, `config.example.yaml` | Deployment and example settings |
| `examples/openhab_ac_widget.yaml` | openHAB Main UI widget for mqtt4mhi units |
| `openhab-binding-mhi-wfrac/` | Binding (Java), own README, CHANGELOG and `pom.xml` (Maven build, version) |
| `docs/` | This documentation |

Versioning: `MAJOR.MINOR.PATCH`, mqtt4mhi and the binding separately.
