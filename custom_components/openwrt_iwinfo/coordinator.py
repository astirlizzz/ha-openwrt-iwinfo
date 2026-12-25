"""Adapted from Home Assistant Core ubus. Poll only the iwinfo association tables."""

from datetime import timedelta
import logging
from time import monotonic

import asyncssh

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import Presence, Reader
from .devices import connected_devices, settings

DOMAIN = "openwrt_iwinfo"


class IwinfoCoordinator(DataUpdateCoordinator[dict[str, bool | None]]):
    def __init__(self, hass, entry):
        config = settings(entry)
        interval = config["interval"]
        super().__init__(
            hass, logging.getLogger(__name__), name=DOMAIN, config_entry=entry,
            update_interval=timedelta(seconds=interval), always_update=False,
        )
        self._options = entry.options
        self.reader = Reader(entry.data)
        self.devices = config["devices"]
        self.presence = Presence(config["away_delay"], self.devices, interval=interval)

        # HA drops runtime_data between unload and the next setup. Hand off
        # presence only, never an SSH connection or credentials.
        previous = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if previous:
            devices, presence = previous
            self.presence.last_poll = presence.last_poll
            for uid in self.devices.keys() & devices.keys():
                if set(self.devices[uid]["macs"]) == set(devices[uid]["macs"]):
                    self.presence.states[uid] = presence.states[uid]
                    if uid in presence.missing:
                        self.presence.missing[uid] = presence.missing[uid]

    def prepare_options_reload(self):
        """Keep unchanged devices' confirmed state and continuous absence."""
        entry = self.config_entry
        if self.last_update_success and self._options != entry.options:
            self.hass.data.setdefault(DOMAIN, {})[entry.entry_id] = (self.devices, self.presence)

    async def _async_update_data(self):
        try:
            seen = await self.reader.read()
        except (asyncssh.Error, OSError, ValueError) as err:
            self.presence.interrupted()
            raise UpdateFailed("Cannot read a complete iwinfo snapshot") from err
        return self.presence.update(connected_devices(self.devices, seen), monotonic())
