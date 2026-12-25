"""OpenWrt (iwinfo). Adapted from Home Assistant Core ubus, Apache-2.0."""

from homeassistant.const import Platform

from .coordinator import IwinfoCoordinator

PLATFORMS = [Platform.DEVICE_TRACKER]


async def async_setup_entry(hass, entry):
    coordinator = IwinfoCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await coordinator.reader.close()
        raise


async def async_unload_entry(hass, entry):
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await entry.runtime_data.reader.close()
    entry.runtime_data.prepare_options_reload()
