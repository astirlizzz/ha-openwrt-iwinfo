"""Local SSH enrollment. Never request a password or the user's private key."""

import asyncio
from ipaddress import ip_address
import re

import asyncssh
import probatio as vol

from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.selector import SelectSelector, SelectSelectorConfig, SelectSelectorMode

from .client import InvalidSnapshot, Reader, interfaces, restricted_line
from .coordinator import DOMAIN


class IwinfoFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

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
                    self._line = restricted_line(key, names)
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
                    self._clients = sorted(await reader.read())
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
                finally:
                    await reader.close()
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
                    title=self._data["host"], data={**self._data, "clients": selected}
                )
            errors["base"] = "select_client"
        return self.async_show_form(
            step_id="clients", errors=errors,
            data_schema=vol.Schema({
                vol.Required("clients"): SelectSelector(SelectSelectorConfig(
                    options=self._clients, multiple=True, mode=SelectSelectorMode.LIST
                )),
            }),
        )
