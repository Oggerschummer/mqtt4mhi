# Troubleshooting

[← Overview](../README.md)

## No units are found

1. Is the unit reachable from the machine running mqtt4mhi / openHAB? Test it:

   ```bash
   curl -sk -X POST https://<UNIT_IP>:51443/beaver/command/getDeviceInfo \
     -H 'Content-Type: application/json' \
     -d '{"apiVer":"1.0","command":"getDeviceInfo","deviceId":"probe","operatorId":"probe","timestamp":1}'
   ```

   An answer with `airconId` means the unit is reachable.
2. Is the unit's network in the search range?
   - mqtt4mhi: `DISCOVERY_SCAN_SUBNETS` (default `192.168.0.0/24,192.168.1.0/24`)
   - Binding with mDNS (default): only units in openHAB's own network announce themselves to
     it. Units in another network: switch off *Use mDNS Announcements for Discovery* on the
     bridge and set *Subnets* (default `auto, 192.168.0.0/24, 192.168.1.0/24`).
3. Docker: mqtt4mhi needs `network_mode: host`. The binding's mDNS discovery also needs an
   openHAB container with host networking. Without it, use the network scan: `auto` then only
   covers the container's own network; the listed ranges are still searched.

## A unit shows "offline"

- It is offline after 3 missed status updates in a row. Check power and Wi-Fi of the unit.
- New IP address? See [When a unit gets a new IP address](devices-and-firmware.md#when-a-unit-gets-a-new-ip-address).

## Values show, but commands don't work

- **mqtt4mhi:** look for `rejected` (invalid value) and `setAirconStat … answered result` in
  the log.
- If every command is refused (result 2 or 20), check the account type
  ([Devices and firmware](devices-and-firmware.md)). Usually it fixes itself within one or
  two status updates after a firmware update.
- Debug data: mqtt4mhi `BRIDGE_PUBLISH_RAW=true`, binding channel *Raw Data*.

## Units don't appear in Home Assistant / openHAB (mqtt4mhi)

- Publish to `mqtt4mhi/bridge/request/reannounce`.
- Check `MQTT_DISCOVERY_MODE` and `MQTT_DISCOVERY_PREFIX`.
- Remove things or entities left over from version 1.x and add them again.

## Units appear twice in the openHAB inbox (binding)

Each WF-RAC bridge searches on its own. Keep only one bridge.

## A removed unit does not show up in the inbox again (binding)

With mDNS (default), the binding only hears a unit when it announces itself, e.g. after a power
cut or a new IP address. Removing a thing does not make the unit announce itself. Start
*Inbox → Scan* (or save the bridge): the bridge asks the network and the unit appears within
seconds.

## Logging

| | How | What you get |
|---|---|---|
| mqtt4mhi | `LOG_LEVEL=DEBUG` | `INFO`: start, broker, found and registered units, firmware and account changes, commands and results, online/offline. `DEBUG`: everything sent and received. |
| Binding | `log:set DEBUG org.openhab.binding.mhiwfrac` (openHAB console) | `TRACE` also logs every request and answer. |

When reporting a problem, include the debug data and the firmware shown for the unit.
