"""Local SSH enrollment. Never request a password or the user's private key."""

import asyncio
from ipaddress import ip_address
import re

import asyncssh
import probatio as vol

from homeassistant.config_entries import ConfigFlow, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .client import InvalidSnapshot, Reader, interfaces, restricted_line
from .coordinator import DOMAIN
from .devices import DEFAULT_INTERVAL, device_name, members, new_device, selected_names, settings


class IwinfoFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return IwinfoOptions()

    async def async_step_user(self, user_input=None):
        errors = {}
        values = user_input or {}
        if user_input is not None:
            try:
                host = str(ip_address(values["host"].strip()))
                names = interfaces(values["interfaces"])
                port = int(values["port"])
                delay = int(values["away_delay"])
                user = values["username"].strip()
                if not (0 < port <= 65535 and 0 <= delay <= 3600):
                    raise ValueError
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}", user):
                    raise ValueError
            except ValueError:
                errors["base"] = "invalid_input"
            else:
                await self.async_set_unique_id(f"{host}:{port}")
                self._abort_if_unique_id_configured()
                try:
                    async with asyncio.timeout(8):
                        server = await asyncssh.get_server_host_key(host, port, config=None)
                    if server is None:
                        raise ValueError
                except (OSError, asyncssh.Error, ValueError):
                    errors["base"] = "cannot_connect"
                else:
                    key = asyncssh.generate_private_key("ssh-ed25519")
                    self._data = {
                        "host": host, "port": port, "username": user,
                        "interfaces": names, "away_delay": delay,
                        "host_key": server.export_public_key().decode("ascii").strip(),
                        "private_key": key.export_private_key().decode("ascii"),
                    }
                    self._line = restricted_line(key, names, dhcp_names=values["dhcp_names"])
                    self._fingerprint = server.get_fingerprint("sha256")
                    return await self.async_step_authorize()
        return self.async_show_form(
            step_id="user", errors=errors,
            data_schema=vol.Schema({
                vol.Required("host", default=values.get("host", "")): str,
                vol.Required("port", default=values.get("port", 22)): vol.Coerce(int),
                vol.Required("username", default=values.get("username", "root")): str,
                vol.Required("interfaces", default=values.get("interfaces", "ra0,rax0")): str,
                vol.Required("away_delay", default=values.get("away_delay", 300)): vol.Coerce(int),
                vol.Required("dhcp_names", default=values.get("dhcp_names", False)): bool,
            }),
        )

    async def async_step_authorize(self, user_input=None):
        errors = {}
        if user_input is not None:
            if not user_input.get("verified"):
                errors["base"] = "unverified"
            else:
                reader = Reader(self._data)
                try:
                    self._clients, self._names = await reader.discover()
                except asyncssh.PermissionDenied:
                    errors["base"] = "denied"
                except InvalidSnapshot:
                    errors["base"] = "incomplete"
                except (OSError, asyncssh.Error, ValueError):
                    errors["base"] = "cannot_connect"
                else:
                    if self._clients:
                        return await self.async_step_clients()
                    errors["base"] = "empty"
        return self.async_show_form(
            step_id="authorize", errors=errors,
            description_placeholders={"fingerprint": self._fingerprint, "line": self._line},
            data_schema=vol.Schema({vol.Required("verified", default=False): bool}),
        )

    async def async_step_clients(self, user_input=None):
        errors = {}
        if user_input is not None:
            selected = sorted(set(user_input["clients"]) & set(self._clients))
            if selected:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=self._data["host"], data=self._data,
                    options={"devices": dict(new_device([mac], self._names) for mac in selected)},
                )
            errors["base"] = "select_client"
        return self.async_show_form(
            step_id="clients", errors=errors,
            data_schema=vol.Schema({
                vol.Required("clients"): client_selector(
                    self.hass, self._clients, self._names, self._clients
                ),
            }),
        )


def selector(items, multiple=False):
    return SelectSelector(SelectSelectorConfig(
        options=[{"value": value, "label": label} for value, label in items],
        multiple=multiple, mode=SelectSelectorMode.LIST,
    ))


def registry_name(hass, mac, *, user_only=False, exclude_entry=None):
    registry = dr.async_get(hass)
    devices = registry.async_get_devices(connections={(dr.CONNECTION_NETWORK_MAC, mac)})
    for device in devices:
        if exclude_entry is not None and device.config_entry_id == exclude_entry:
            continue
        name = device.name_by_user if user_only else device.name
        if name and name.lower() != mac:
            return name
    return None


def client_selector(hass, candidates, names, online, *, entry_id=None, aliases=None):
    items = []
    for mac in sorted(candidates):
        name = (
            (aliases or {}).get(mac)
            or registry_name(hass, mac, user_only=True, exclude_entry=entry_id)
            or names.get(mac)
            or registry_name(hass, mac, exclude_entry=entry_id)
        )
        status = "?" if online is None else ("●" if mac in online else "○")
        label = f"{name} · {mac}" if name else mac
        items.append((mac, f"{status}  {label}"))
    return selector(items, multiple=True)


class IwinfoOptions(OptionsFlowWithReload):
    """One operation per save. Never change SSH credentials or router files."""

    async def async_step_init(self, user_input=None):
        self._config = settings(self.config_entry)
        self._devices = self._config["devices"]
        menu = ["add"]
        if self._devices:
            menu.extend(["edit", "remove"])
        return self.async_show_menu(step_id="init", menu_options=[*menu, "timing", "names"])

    def _save(self, **changes):
        if self._config != settings(self.config_entry):
            return self.async_abort(reason="changed")
        return self.async_create_entry(title="", data={**self._config, **changes})

    def _alias(self, uid):
        # The registry can still hold old MACs during setup retries.
        # Resolve the entity first: 0.1 devices may still lack a stable device identifier.
        entities = er.async_get(self.hass)
        entity_id = entities.async_get_entity_id("device_tracker", DOMAIN, uid)
        row = entities.async_get(entity_id) if entity_id else None
        if not row or row.config_entry_id != self.config_entry.entry_id or not row.device_id:
            return None
        current = dr.async_get(self.hass).async_get(row.device_id)
        return current.name_by_user if current else None

    def _pick(self, step):
        items = []
        for uid, device in self._devices.items():
            name = self._alias(uid) or device_name(device)
            addresses = ", ".join(device["macs"])
            items.append((uid, addresses if name in device["macs"] else f"{name} · {addresses}"))
        return self.async_show_form(
            step_id=step, data_schema=vol.Schema({vol.Required("device"): selector(items)})
        )

    async def async_step_edit(self, user_input=None):
        if user_input is None:
            return self._pick("edit")
        self._uid = user_input["device"]
        return await self.async_step_members()

    async def async_step_remove(self, user_input=None):
        if user_input is None:
            return self._pick("remove")
        devices = dict(self._devices)
        del devices[user_input["device"]]
        return self._save(devices=devices)

    async def async_step_add(self, user_input=None):
        return await self._membership("add", None, user_input)

    async def async_step_members(self, user_input=None):
        return await self._membership("members", self._uid, user_input)

    async def _membership(self, step, uid, user_input):
        current = self._devices.get(uid, {})
        selected = current.get("macs", [])
        errors = {}
        if user_input is None:
            self._names = dict(current.get("names", {}))
            try:
                self._online, discovered = await Reader(self.config_entry.data).discover()
            except (OSError, asyncssh.Error, ValueError):
                self._online = None
            else:
                self._names.update(discovered)
            occupied = {
                mac for key, item in self._devices.items() if key != uid
                for mac in item["macs"]
            }
            self._candidates = (set(selected) | (self._online or set())) - occupied
        else:
            try:
                macs = members(
                    self._devices, uid, user_input.get("clients", []), user_input.get("manual", "")
                )
            except ValueError as err:
                errors["base"] = str(err)
            else:
                if uid is None:
                    uid, device = new_device(macs, self._names)
                else:
                    device = {**current, "macs": macs, "names": selected_names(macs, self._names)}
                return self._save(devices={**self._devices, uid: device})

        fields = {}
        if self._candidates:
            suggested = selected if user_input is None else user_input.get("clients", [])
            fields[vol.Optional("clients", description={"suggested_value": list(suggested)})] = client_selector(
                self.hass, self._candidates, self._names, self._online,
                entry_id=self.config_entry.entry_id,
                aliases=dict.fromkeys(selected, self._alias(uid)) if uid else None,
            )
        fields[vol.Optional("manual", description={"suggested_value": (user_input or {}).get("manual", "")})] = str
        if self._online is None and not errors:
            errors["base"] = "offline"
        return self.async_show_form(
            step_id=step, data_schema=vol.Schema(fields), errors=errors,
        )

    async def async_step_timing(self, user_input=None):
        errors = {}
        if user_input is not None:
            delay, interval = user_input["away_delay"], user_input["interval"]
            if 0 <= delay <= 3600 and 5 <= interval <= 300:
                return self._save(away_delay=delay, interval=interval)
            errors["base"] = "invalid_timing"
        values = user_input or self._config
        return self.async_show_form(
            step_id="timing", errors=errors,
            data_schema=vol.Schema({
                vol.Required("interval", default=values.get("interval", DEFAULT_INTERVAL)): vol.Coerce(int),
                vol.Required("away_delay", default=values["away_delay"]): vol.Coerce(int),
            }),
        )

    async def async_step_names(self, user_input=None):
        if user_input is not None:
            return await self.async_step_init()
        data = self.config_entry.data
        public = asyncssh.import_private_key(data["private_key"]).convert_to_public()
        line = restricted_line(public, data["interfaces"], dhcp_names=True)
        return self.async_show_form(
            step_id="names", data_schema=vol.Schema({}),
            description_placeholders={"line": line},
        )
