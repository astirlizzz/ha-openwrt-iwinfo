"""Adapted from Home Assistant Core ubus. Poll only the iwinfo association tables."""

from datetime import timedelta
import logging
from time import monotonic

import asyncssh

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import Presence, Reader

DOMAIN = "openwrt_iwinfo"


class IwinfoCoordinator(DataUpdateCoordinator[dict[str, bool | None]]):
    def __init__(self, hass, entry):
        super().__init__(
            hass, logging.getLogger(__name__), name=DOMAIN, config_entry=entry,
            update_interval=timedelta(seconds=15), always_update=False,
        )
        self.reader = Reader(entry.data)
        self.tracked = frozenset(entry.data["clients"])
        self.presence = Presence(entry.data["away_delay"], self.tracked)

    async def _async_update_data(self):
        try:
            seen = await self.reader.read()
        except (asyncssh.Error, OSError, ValueError) as err:
            self.presence.interrupted()
            raise UpdateFailed("Cannot read a complete iwinfo snapshot") from err
        return self.presence.update(self.tracked.intersection(seen), monotonic())
