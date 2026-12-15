# Troubleshooting

[← Overview](../README.md)

## No units are found

1. Is the unit reachable from the machine running mqtt4mhi? Test it:

   ```bash
   curl -sk -X POST https://<UNIT_IP>:51443/beaver/command/getDeviceInfo \
     -H 'Content-Type: application/json' \
     -d '{"apiVer":"1.0","command":"getDeviceInfo","deviceId":"probe","operatorId":"probe","timestamp":1}'
   ```

   An answer with `airconId` means the unit is reachable.
2. Docker: mqtt4mhi needs `network_mode: host`; without it neither mDNS nor the scan reach
   the units.
3. mDNS (default) only reaches units in mqtt4mhi's own network. Units in another network, or
   not found: set `DISCOVERY_USE_MDNS=false`; mqtt4mhi then scans `DISCOVERY_SCAN_SUBNETS`
   (default `192.168.0.0/24,192.168.1.0/24`). Add your range there if it differs.

## A unit shows "offline"

- It is offline after 3 missed status updates in a row. Check power and Wi-Fi of the unit.
- New IP address? See [When a unit gets a new IP address](devices-and-firmware.md#when-a-unit-gets-a-new-ip-address).

## Values show, but commands don't work

- Look for `rejected` (invalid value) and `setAirconStat … answered result` in the log.
- If every command is refused (result 2 or 20), check the account type
  ([Devices and firmware](devices-and-firmware.md)). Usually it fixes itself within one or
  two status updates after a firmware update.
- Debug data: `BRIDGE_PUBLISH_RAW=true`.

## Units don't appear in Home Assistant / openHAB

- Publish to `mqtt4mhi/bridge/request/reannounce`.
- Check `MQTT_DISCOVERY_MODE` and `MQTT_DISCOVERY_PREFIX`.
- Remove things or entities left over from version 1.x and add them again.

## Logging

`LOG_LEVEL=DEBUG`. `INFO` logs start, broker, found and registered units, firmware and account
changes, commands and results, online/offline; `DEBUG` also everything sent and received.

When reporting a problem, include the debug data and the firmware shown for the unit.
