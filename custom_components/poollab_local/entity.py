"""Base for all PoolLab entities."""

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DEFAULT_NAME, DOMAIN, MANUFACTURER
from .device import PoolLabDevice


class PoolLabEntity(Entity):
    """An entity that follows the device object and is always available."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: PoolLabDevice, unique_id_suffix: str) -> None:
        """Initialize the entity."""
        self.device = device
        self._attr_unique_id = f"{device.address}_{unique_id_suffix}"
        # Model and firmware are left out: they are known after a read, and naming them
        # here would erase what the registry still knows from before a restart.
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            connections={(CONNECTION_BLUETOOTH, device.address)},
            name=DEFAULT_NAME,
            manufacturer=MANUFACTURER,
        )

    async def async_added_to_hass(self) -> None:
        """Follow the device object."""
        await super().async_added_to_hass()
        self.async_on_remove(self.device.async_add_listener(self.async_write_ha_state))
