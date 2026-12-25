"""One connection tracker per logical device, independent of radio addresses."""

from homeassistant.components.device_tracker import BaseScannerEntity, SourceType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import DOMAIN, IwinfoCoordinator
from .devices import device_name


def connections(device):
    return {(dr.CONNECTION_NETWORK_MAC, mac) for mac in device["macs"]}


async def async_setup_entry(hass, entry, async_add_entities):
    """Reconcile our own trackers after the first successful snapshot."""
    coordinator = entry.runtime_data
    registry = dr.async_get(hass)
    entities = er.async_get(hass)
    # Offline edits can move an address between two existing entries in any
    # order. First release obsolete addresses, then claim the new sets.
    pending = {}
    for row in er.async_entries_for_config_entry(entities, entry.entry_id):
        if row.platform != DOMAIN or row.domain != "device_tracker":
            continue
        device = coordinator.devices.get(row.unique_id)
        old = registry.async_get(row.device_id) if row.device_id else None
        owned = old is not None and old.config_entry_id == entry.entry_id
        if device is None:
            entities.async_remove(row.entity_id)
            if owned and not er.async_entries_for_device(entities, old.id, include_disabled_entities=True):
                registry.async_remove_device(old.id)
        elif owned:
            identifiers = {(DOMAIN, row.unique_id)}
            addresses = connections(device)
            retained = old.connections & addresses
            if old.connections != retained or old.identifiers != identifiers:
                registry.async_update_device(
                    old.id, new_connections=retained, new_identifiers=identifiers
                )
            if retained != addresses:
                pending[old.id] = addresses

    for device_id, addresses in pending.items():
        registry.async_update_device(device_id, new_connections=addresses)

    async_add_entities(
        IwinfoScanner(coordinator, uid, device)
        for uid, device in coordinator.devices.items()
    )


class IwinfoScanner(CoordinatorEntity[IwinfoCoordinator], BaseScannerEntity):
    """ScannerEntity binds unique_id to one MAC. Use its connection-aware base."""

    _attr_source_type = SourceType.ROUTER
    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator, uid, device):
        super().__init__(coordinator)
        self._attr_unique_id = uid
        self._attr_device_info = dr.DeviceInfo(
            identifiers={(DOMAIN, uid)}, connections=connections(device),
            name=device_name(device),
        )

    @property
    def is_connected(self):
        return self.coordinator.data[self.unique_id]
