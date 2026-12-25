"""Adapted from Home Assistant Core ubus. Only add explicitly selected clients."""

from homeassistant.components.device_tracker import ScannerEntity
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import IwinfoCoordinator


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        IwinfoScanner(entry.runtime_data, mac) for mac in entry.data["clients"]
    )


class IwinfoScanner(CoordinatorEntity[IwinfoCoordinator], ScannerEntity):
    """The user has explicitly opted in to tracking this device."""

    _attr_entity_registry_enabled_default = True

    def __init__(self, coordinator, mac):
        super().__init__(coordinator)
        self._attr_mac_address = mac
        connection = (dr.CONNECTION_NETWORK_MAC, mac)
        registry = dr.async_get(coordinator.hass)
        if registry.async_get_device_by_connection(connection, coordinator.config_entry.entry_id):
            self._attr_device_info = dr.DeviceInfo(connections={connection})
        else:
            self._attr_device_info = dr.DeviceInfo(connections={connection}, name=mac)

    @property
    def is_connected(self):
        return self.coordinator.data[self.mac_address]
