<img src="custom_components/openwrt_iwinfo/brand/icon.png" width="72" alt="">

# OpenWrt (iwinfo) for Home Assistant

[Инструкция на русском](README.ru.md) · Version 0.2.0 · Home Assistant Core 2026.10+

Track selected Wi-Fi clients when OpenWrt exposes `iwinfo.assoclist` but no `hostapd.*` objects. Derived from the [Core ubus integration](https://github.com/home-assistant/core/tree/88cf139e2cae5a6b00e7c4ee747b0cf28178b572/homeassistant/components/ubus) under Apache 2.0. Separate domain, SSH transport and config flow. No DHCP lease lookup, router daemon, HTTP endpoint or MQTT broker needed.

## Install through Marketplace or HACS

[![Open in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=astirlizzz&repository=ha-openwrt-iwinfo&category=integration)

- **Home Assistant 2026.11 and later:** go to **Settings → Marketplace → Add from link**, connect GitHub if prompted, enter `https://github.com/astirlizzz/ha-openwrt-iwinfo` and select **Add**. Choose **Integration** if asked. Open **OpenWrt (iwinfo)** and select **Install**.
- **Home Assistant 2026.10 with HACS:** in **HACS → ⋮ → Custom repositories**, enter the same GitHub URL, choose **Integration** and select **Add**. Find **OpenWrt (iwinfo)** and select **Download**.

Choose the latest stable release. Restart Home Assistant Core after an update or if prompted. For a new installation, [start setup](https://my.home-assistant.io/redirect/config_flow_start/?domain=openwrt_iwinfo) or open **Settings → Devices & services → Add integration**. See [Setup](#setup) for the SSH steps.

**Already installed manually?** Back up your current folder, then install through Marketplace or HACS once. Keep your existing configuration entry and SSH key. The managed installation uses the same `custom_components/openwrt_iwinfo` directory. Leave GitHub connected for custom repository updates. Future releases appear under **Settings → Updates**.

**Tested configurations.** Version 0.1.0 was installed on Home Assistant Core 2026.12.3 with a GL-MT3000 running firmware 4.8.1 (OpenWrt 21.02-SNAPSHOT, ra0 and rax0). Dropbear accepted the restricted key and a connected phone appeared as home. Physical departure and return still need testing. Version 0.2.0 was tested on isolated HA Core 2026.10.0 and 2026.12.3 instances with simulated router responses. The optional DHCP filter was exercised separately on the router.

## Updating and configuring

Open **Settings → Devices & services → OpenWrt (iwinfo) → Configure** on the router entry. Saving options reloads only that entry.

- **Add a device** creates one tracker. Select all MACs belonging to that device. To add an offline address, enter it manually. Repeat for each phone.
- **Edit device MAC addresses** changes an existing tracker in place. Keep the old address checked to add a second one. Uncheck it and choose a replacement to switch phones. An existing 0.1 tracker retains its original unique ID even after its MAC changes. Newly added trackers get a persistent random ID. Names never group devices automatically.
- **Remove a tracker** deletes that tracker. For a replacement use Edit to keep entity history and automation references.
- **Polling and departure delay** accepts 5–300 seconds between polls and 0–3600 seconds before departure. Defaults are 15 and 300. A tracker is home if any assigned MAC is present on any listed AP. All addresses must remain absent across complete successful snapshots for the whole grace period.

### Optional names

The existing key supports all tracker operations. The selector uses HA registry names when available and otherwise displays the MAC. To include DHCP hostnames, the setup wizard can generate a restricted line with an optional second fixed operation. On an existing entry choose **How to enable DHCP names** to display the line for the same public key. No router change is automatic.

Only enable this with compatible OpenWrt utilities and dnsmasq leases at `/tmp/dhcp.leases`. Back up authorized_keys, keep an admin session open, replace only the exact line for that key and verify a separate admin login. Keep `restrict,command=` intact. Restore the previous line to revoke the extra operation. The router uses a fixed case match on the SSH request. The optional operation filters leases to associated MACs and emits MAC and hostname only. It does not expose lease IPs, client IDs or arbitrary file reads. The UI fetches names when selecting devices and remembers only names for selected addresses. Live presence always comes from iwinfo.

## Setup

1. Confirm the AP interface names and that `/bin/ubus call iwinfo assoclist '{"device":"ra0"}'` returns a results array for each AP. Use only enabled home APs. The integration expects OpenWrt BusyBox and a server that enforces both `restrict` and `command=` on individual keys.
2. For manual installation only, copy just `custom_components/openwrt_iwinfo` to `/config/custom_components/` on the HA host. Restart Home Assistant Core when convenient. It installs AsyncSSH from the manifest. In Settings → Devices & services → Add integration, search for OpenWrt (iwinfo).
3. Enter the router IP, SSH port, username, AP interface names and grace period. Use a dedicated unprivileged account if it can read iwinfo. Stock OpenWrt commonly uses root. With root, the **entire restricted line** is the security boundary.
4. Verify the displayed SHA256 fingerprint against a trusted record for the same router host key. For example, on a computer which already trusts this router, use `ssh-keygen -F ROUTER_IP -l` with the real IP. If the key is missing or differs, stop and verify it independently.
5. The wizard generates a fresh Ed25519 key. Save a backup of the router's authorized_keys and keep the existing admin session open. Append the **entire single line** shown in the wizard to the correct authorized_keys (typically `/etc/dropbear/authorized_keys` for root). Preserve the existing lines and permissions. Never install a bare key, strip options or supply an administrator's private key. If the server cannot enforce both restrictions, do not proceed. Only the fixed reads you chose should be possible. The integration sends a marker command and expects the forced response. This check alone cannot prove enforcement of all forwarding restrictions.
6. Confirm, then select one connected MAC per phone. Group other addresses later under Configure. Enable the phone's Wi-Fi first. Use the stable per-network MAC. To test, check the tracker in Developer Tools → States. Turn Wi-Fi off longer than the grace interval plus two polls and turn it back on. Only after checking the state should you attach it to a person, if desired.

The client reads all listed AP tables, stores states for selected devices only, and keeps the dedicated private key in the HA config entry. Protect HA storage and backups. Do not publish that data. By default every 15 seconds one command runs over the reused SSH connection. A malformed or failed read makes the source unavailable. Two valid empty tables count as absence. On startup missing devices are unknown until the delay elapses. A poll gap over the larger of three polling intervals and one interval plus 15 seconds resets the pending absence interval. Some MTK drivers report false authentication flags for associated clients, so this uses table membership. A MAC is not proof of identity. Avoid using this alone for access control.

Only select each MAC once across entries. Removing the config entry does not remove router keys. To rotate the key, remove the entry and its matching router line and repeat setup. After cancelling setup, also remove any line added during the wizard. To uninstall, revoke that single line, remove the entry, remove the component directory and restart HA. Keep all existing router keys intact.

## Development and distribution

On Python 3.12+, install `asyncssh==2.24.1` in a test environment, then run `python -m unittest discover -s tests -v`. The fixture binds only to loopback. It never runs received commands. On Linux with Python 3.14, Home Assistant 2026.12.3 and AsyncSSH 2.24.1, run `python tests/ha_smoke.py` for an isolated HA registry and config flow test. It uses a temporary configuration and simulated SSH responses.

For another release, bump `version` in `custom_components/openwrt_iwinfo/manifest.json` and adjust the minimum Core version in `hacs.json` only if necessary. Run the tests and verify both GitHub checks. Publish a stable GitHub release for the corresponding version tag. Marketplace and HACS install from the tagged component directory. They do not require a separate ZIP asset.

Other options include [FaserF/ha-openwrt](https://github.com/FaserF/ha-openwrt) and [metril/ha-glinet](https://github.com/metril/ha-glinet). They provide wider router monitoring and control.
