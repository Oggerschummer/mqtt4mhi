<img src="doc/logo.svg" alt="MHI WF-RAC binding logo" width="96" align="right">

# mhi-wfrac – openHAB binding

[← Overview](../README.md)

Controls Mitsubishi Heavy Industries air conditioners with the WF-RAC Wi-Fi module
(Smart M-Air app) directly from openHAB – no cloud, no MQTT, no extra container.

| | |
|---|---|
| openHAB | 5.2.x |
| Binding ID | `mhi-wfrac` |
| Version | see [`pom.xml`](pom.xml) · [CHANGELOG](CHANGELOG.md) |

## Download

**[⬇ Download the binding jar 1.3.0](https://github.com/Oggerschummer/mqtt4mhi/releases/download/mhi-wfrac-1.3.0/org.openhab.binding.mhiwfrac-1.3.0.jar)**
– [release notes](https://github.com/Oggerschummer/mqtt4mhi/releases/tag/mhi-wfrac-1.3.0) · [all releases](https://github.com/Oggerschummer/mqtt4mhi/releases?q=mhi-wfrac&expanded=true). No GitHub account needed.

Development builds (before a release, GitHub login needed): newest successful run under
[Actions → tests](https://github.com/Oggerschummer/mqtt4mhi/actions/workflows/tests.yml),
artifact `mhi-wfrac-binding` (a zip with the jar).

## How it is organised

```
WF-RAC Bridge          searches the network, holds the shared settings
 ├─ AC Wohnzimmer      one thing per indoor unit
 ├─ AC Schlafzimmer
 └─ …
```

The bridge has no device of its own. Its status shows how many units are attached.
Without a working bridge the air conditioners are offline.

## Install

1. Get the jar (see [Download](#download)) or build it yourself
   ([Development](../docs/development.md#building-the-binding)).
2. Copy it into openHAB's `addons` folder (Docker: the volume at `/openhab/addons`).
   openHAB loads it by itself.
3. To update, replace the jar. Keep only one version in `addons`.

## First setup

1. *Things → Inbox* shows **WF-RAC Bridge**. Add it (the suggested ID is fine).
2. The units announce themselves in the network (mDNS); a few seconds later they appear in
   the inbox as `WF-RAC <ip>`. Add them.
3. Each unit registers itself and goes ONLINE. Link items to the channels.

Units not found? mDNS only reaches units in openHAB's own network. If your units are in
another network, or don't show up, switch off *Use mDNS Announcements for Discovery* on the
bridge: the bridge then scans the network instead (see [Network scan](#network-scan-instead-of-mdns)).
More: [Troubleshooting](../docs/troubleshooting.md).

## Everyday use

- **Searching again:** *Things → + → MHI WF-RAC Binding* or *Inbox → Scan*. With mDNS this
  asks the network once; new units also show up by themselves.
- **Units waiting in the inbox:** the bridge shows their number next to ONLINE
  ("New in inbox: 2"). With none waiting there is no text; ignored entries do not count.
- **New IP address:** the unit announces its new address and the bridge updates the thing.
- **Using the Smart M-Air app at the same time:** fine, see [Devices and firmware](../docs/devices-and-firmware.md).
- **Several commands at once** (e.g. a rule setting mode and temperature) are sent to the
  unit together.
- **One bridge is enough.** Each bridge searches on its own, so a second bridge shows every
  unit twice in the inbox.

### Network scan instead of mDNS

Switch off *Use mDNS Announcements for Discovery* on the bridge
(*Settings → Things → WF-RAC Bridge → Configuration → Discovery*), save, and open the bridge
again: the *Network Scan* settings appear. The bridge then probes the listed networks: once
after it starts or after you save its settings, by hand, and every *Background Scan*
minutes (default 30).

To switch off the periodic scan, set *Background Scan* to `0`. Then a unit with a new IP
address is only found when you search; until then it is offline.

## Settings

### WF-RAC Bridge

| Setting | Default | What it does |
|---|---|---|
| Use mDNS Announcements for Discovery (`useMdns`) | on | Find units by their announcements in openHAB's network; no network scan runs. Off: scan the networks below instead. |
| Follow IP Changes (`followIpChanges`) | on | Update a unit's address when it is found elsewhere |
| Refresh Interval (`refreshInterval`) | 30 s | How often each unit is updated (min. 10 s) |
| Timeout (`timeout`) | 10 s | How long to wait for a unit's answer. After 3 missed updates the unit is offline. |

Only with mDNS off (group *Network Scan*):

| Setting | Default | What it does |
|---|---|---|
| Subnets (`scanSubnets`) | `auto, 192.168.0.0/24, 192.168.1.0/24` | Where to search, comma-separated: `auto` (openHAB's own networks), networks like `10.0.5.0/24`, or single addresses like `192.168.xxx.xxx`. Empty = `auto`. Up to 4096 addresses. |
| Background Scan (`backgroundScan`) | 30 min | How often to search; `0` = off |
| Port (`scanPort`) | 51443 | Port of the units (advanced) |
| Connect Timeout (`connectTimeout`) | 1500 ms | Wait time per address while searching (advanced) |

Changes apply to all units at once and start a new search.

### Air conditioner

| Setting | Default | What it does |
|---|---|---|
| Host (`host`) | – | IP address of the unit; filled in by the search |
| Port (`port`) | 51443 | (advanced) |
| Refresh Interval / Timeout | bridge | Own values for this unit only (advanced) |
| Operator ID (`operatorId`) | automatic | Name the binding registers under on older firmware (advanced). Leave empty. |

The thing properties (`accountMode`, `operatorId`, firmware, energy counter, …) are managed
by the binding. **Don't edit them.**

## Channels

| Channel | Type | Values |
|---|---|---|
| Power `power` | Switch | |
| HVAC Mode `hvac-mode` | String | `off`, `auto`, `cool`, `heat`, `dry`, `fan_only` – also switches on/off |
| Operating Mode `mode` (advanced) | String | `auto`, `cool`, `heat`, `dry`, `fan_only` – mode only, power unchanged; use with *Power* instead of *HVAC Mode* |
| Setpoint `target-temperature` | Number:Temperature | 18–30 °C, 0.5 steps |
| Fan `fan` | String | `auto`, `quiet`, `low`, `medium`, `high` |
| Vane Up/Down `vane-vertical` | String | `auto`, `high`, `up_mid`, `middle`, `down_mid` |
| Vane Left/Right `vane-horizontal` | String | `auto`, `left`, `left_mid`, `center`, `right_mid`, `right`, `wide`, `spot` |
| 3D Auto `auto-3d` | Switch | |
| Unit Temp `indoor-temperature` | Number:Temperature | sensor in the unit's housing (read only) |
| Outdoor Temp `outdoor-temperature` | Number:Temperature | read only |
| Energy Total `energy-total` | Number:Energy | added up by the binding (read only) |
| Energy Run `energy-run` | Number:Energy | since the unit was last switched on (advanced, read only) |
| Error `error-code` | String | `00` = OK, otherwise `E…` / `M…` (read only) |
| Raw Data `raw` | String | debug data, only while linked (advanced) |

On a multi-split every running indoor unit reports the energy of the whole outdoor unit.

## Text configuration (`.things`)

```
Bridge mhi-wfrac:bridge:home "WF-RAC Bridge" [ useMdns=false, scanSubnets="auto, 192.168.1.0/24" ] {
    Thing aircon wohnen "Klima Wohnen" [ host="192.168.xxx.xxx" ]
}
```

Things from files lose their properties on restart: the unit registers again (same name,
no extra account) and *Energy Total* starts at 0. Things created in the UI keep everything.

## Moving from mqtt4mhi

1. Install the binding, add the bridge and **one** unit. mqtt4mhi can keep running.
2. Link a few items to the new thing and test.
3. Add the other units, move the items over and stop mqtt4mhi.

## Languages

Labels, descriptions, options and status texts are translated into Bulgarian, Catalan, Chinese,
Czech, Danish, Dutch, Finnish, French, German, Greek, Hebrew, Hungarian, Italian, Latvian,
Lithuanian, Luxembourgish, Norwegian, Persian, Polish, Portuguese (also Brazilian), Slovak,
Slovenian, Spanish, Swedish, Turkish and Ukrainian. English and German are reviewed by a native
speaker, the other languages are not yet: corrections are welcome. Channel IDs, option values and
parameter names stay English. The network scan settings and the inbox labels are not translated yet.

openHAB copies the channel names and descriptions into a thing when it is added, in the language
set at that moment. After changing openHAB's language, existing things keep their channel texts;
options, settings and status texts follow the new language at once. To get the new channel texts,
delete the thing and add it again from the inbox: item links stay, but *Energy Total* starts at 0.

## Known limitations

- Not every module firmware has been tested with Java's encryption; if the secure
  connection fails, the binding falls back to an unencrypted one.

## Acknowledgements

This binding would not have been possible without the community projects that decoded the
WF-RAC protocol and the behaviour of the modules. Many thanks to the contributors of the
[Home Assistant community thread](https://community.home-assistant.io/t/mitsubishi-wifi-module-wf-rac-smart-m-air/411025),
the [ioBroker protocol notes](https://forum.iobroker.net/assets/uploads/files/1671273723273-mitsubishi-wf-rac.txt),
[jeatheak/Mitsubishi-WF-RAC-Integration](https://github.com/jeatheak/Mitsubishi-WF-RAC-Integration),
[KRomstedt/wfrac](https://github.com/KRomstedt/wfrac),
[d4rkd0s/WF-RAC](https://github.com/d4rkd0s/WF-RAC) and
[blues-sechseck/Mitsubishi-WF-RAC-Integration](https://github.com/blues-sechseck/Mitsubishi-WF-RAC-Integration) /
[pywfrac](https://github.com/blues-sechseck/pywfrac) (new account management).
The binding is a Java port of mqtt4mhi, which builds on their work; details in
[REFERENCES.md](../REFERENCES.md).
