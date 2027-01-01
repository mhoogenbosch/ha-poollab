"""Choice of the unit on the display of the PoolLab."""

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import PoolLab1Device, PoolLabConfigEntry
from .entity import PoolLabEntity
from .protocol import UNIT_MODES

# The device object already runs one operation at a time.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoolLabConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the select, for a PoolLab 1.0 only."""
    device = entry.runtime_data
    if isinstance(device, PoolLab1Device):
        async_add_entities([PoolLabUnitSelect(device)])


class PoolLabUnitSelect(PoolLabEntity, SelectEntity):
    """Unit on the display. The sensors always use ppm."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "unit_mode"

    device: PoolLab1Device

    def __init__(self, device: PoolLab1Device) -> None:
        """Initialize the select."""
        super().__init__(device, "unit_mode")
        self._attr_options = list(UNIT_MODES)

    @property
    def current_option(self) -> str | None:
        """Return the unit, None as long as it was not read."""
        return self.device.unit

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Return the chosen unit as long as the device does not use it yet."""
        chosen = self.device.unit_after_restart
        if chosen is None or chosen == self.device.unit:
            return {}
        return {"unit_after_restart": chosen}

    async def async_select_option(self, option: str) -> None:
        """Change the unit."""
        await self.device.async_set_unit(option)
