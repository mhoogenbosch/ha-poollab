"""Buttons of the PoolLab."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import PoolLab1Device, PoolLabConfigEntry, PoolLabDevice
from .entity import PoolLabEntity
from .protocol import Command

# The device object already runs one operation at a time.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PoolLabButtonDescription(ButtonEntityDescription):
    """Describes a button."""

    unique_id_suffix: str
    # It gets the device of its own model.
    press_fn: Callable[[Any], Awaitable[None]]


FETCH_NOW = PoolLabButtonDescription(
    key="fetch_now",
    unique_id_suffix="refresh_button",
    press_fn=lambda device: device.async_read(),
)

# The other ones are for the PoolLab 1.0: on a 2.0 we only read.
BUTTONS = (
    FETCH_NOW,
    PoolLabButtonDescription(
        key="set_clock",
        unique_id_suffix="set_time_button",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda device: device.async_set_clock(),
    ),
    PoolLabButtonDescription(
        key="sleep",
        unique_id_suffix="sleep_button",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda device: device.async_send_final(Command.SLEEP_DEVICE),
    ),
    PoolLabButtonDescription(
        key="restart",
        unique_id_suffix="restart_button",
        device_class=ButtonDeviceClass.RESTART,
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda device: device.async_send_final(Command.RESET_DEVICE),
    ),
    PoolLabButtonDescription(
        key="contrast_up",
        unique_id_suffix="contrast_up",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda device: device.async_step_contrast(Command.CONTRAST_PLUS),
    ),
    PoolLabButtonDescription(
        key="contrast_down",
        unique_id_suffix="contrast_down",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda device: device.async_step_contrast(Command.CONTRAST_MINUS),
    ),
    PoolLabButtonDescription(
        key="erase_memory",
        unique_id_suffix="erase_memory",
        entity_category=EntityCategory.CONFIG,
        # Off by default, because erasing cannot be undone.
        entity_registry_enabled_default=False,
        press_fn=lambda device: device.async_erase_memory(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoolLabConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the buttons."""
    device = entry.runtime_data
    descriptions = BUTTONS if isinstance(device, PoolLab1Device) else (FETCH_NOW,)
    async_add_entities(
        PoolLabButton(device, description) for description in descriptions
    )


class PoolLabButton(PoolLabEntity, ButtonEntity):
    """A button that runs one operation on the device."""

    entity_description: PoolLabButtonDescription

    def __init__(
        self, device: PoolLabDevice, description: PoolLabButtonDescription
    ) -> None:
        """Initialize the button."""
        super().__init__(device, description.unique_id_suffix)
        self.entity_description = description
        self._attr_translation_key = description.key

    async def async_press(self) -> None:
        """Run the operation."""
        await self.entity_description.press_fn(self.device)
