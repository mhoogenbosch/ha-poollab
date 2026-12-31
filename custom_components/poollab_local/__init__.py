"""PoolLab Local: read a PoolLab 1.0 water tester over Bluetooth."""

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .catalog import DEFAULT_MODEL, OEM_MODELS
from .const import DOMAIN
from .device import PoolLabConfigEntry, async_forget_device, async_get_device

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: PoolLabConfigEntry) -> bool:
    """Set up the entry; that works with the device switched off."""
    device = entry.runtime_data = async_get_device(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def update_registry() -> None:
        """Fill in what only a read can tell about the device."""
        if device.info:
            dr.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, device.address)},
                model=OEM_MODELS.get(device.info.oem_id, DEFAULT_MODEL),
                sw_version=str(device.info.firmware),
            )

    entry.async_on_unload(device.async_add_listener(update_registry))

    if device.advertisement:
        # In the background: connecting can take longer than a startup should.
        entry.async_create_background_task(
            hass, device.async_read(), f"PoolLab {device.address} startup read"
        )
    else:
        _LOGGER.debug("PoolLab %s is not on, no read at startup", device.address)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PoolLabConfigEntry) -> bool:
    """Unload the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: PoolLabConfigEntry) -> None:
    """Clean up after the entry was removed."""
    async_forget_device(hass, entry)
