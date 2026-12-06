# Devices and firmware

[← Overview](../README.md)

Applies to both mqtt4mhi and the openHAB binding.

## Accounts on the unit

Before something may control a unit, it has to register with the Wi-Fi module ("account").
How that works depends on the module's firmware. Both solutions detect it per unit and
handle it automatically – there is nothing to set.

| Account type | Firmware (examples) | What it means for you |
|---|---|---|
| **V1** (older) | before November 2026 | Each client (app, mqtt4mhi, binding) has its own account. |
| **V2** (new) | `WF-RAC` 010/142, `WF-RAC-HTTPS` 033/222, `WCBN4612L` 054/999 | All clients share one account: the unit's own. |
| **aws** | `WF-RAC-HTTPS` 025/200 | The unit accepts no accounts, but takes commands without one. |

You can see the type per unit: mqtt4mhi in `<id>/info` (`account_mode`), the binding in the
thing properties (`accountMode`).

## Firmware updates

- Updates are installed through the **Smart M-Air app** and **can't be undone**.
- After an update the unit may switch to account type V2. mqtt4mhi and the binding notice
  this on the next status update and register again by themselves.

## Using the Smart M-Air app at the same time

That's fine. The app, mqtt4mhi and the binding can all control the same unit; every change
shows up everywhere with the next status update.

Removing a unit from mqtt4mhi or the binding never logs out the app: with V2 and `aws` no
account is deleted at all.

## When a unit gets a new IP address

Both search the network regularly and switch to the new address by themselves:

- **mqtt4mhi:** every `DISCOVERY_RESCAN_INTERVAL` minutes, and earlier when a unit stays
  unreachable.
- **Binding:** with the bridge's background scan and *Follow IP Changes* on (default).

Tip: give the units fixed addresses in your router; then nothing needs to follow.

## Security

- The modules use a self-signed certificate, so certificate checks are switched off for
  them.
- The accounts are no protection: **anyone in your network can control the units.** Keep
  them in a network you trust.
- Keep MQTT passwords in environment variables or an uncommitted config file.

<details>
<summary>Technical background</summary>

- **Choice of account type** (same rule as the official app), from the firmware versions the
  unit reports: ZT series (model 3) → V2 from wireless version 40; other models → V2 for MCU
  version 140–199 or 220–299; otherwise V1.
- **V2 writes** use `apiVer` `"2.0"`, the unit's MAC as operator ID and `"opemode": 0`.
  Reads stay on `apiVer` `"1.0"`.
- **Fallbacks:** if a registration is refused with result 10/20 or a command with 2/20, the
  other type is tried once and kept if it works. A unit that refuses every registration is
  used in `aws` mode; after a firmware change it follows the rule above again.
- Details and sources: [Development](development.md), [REFERENCES.md](../REFERENCES.md).

</details>

Next: [Troubleshooting](troubleshooting.md)
