"""Binary sensors of the PoolLab."""

from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .device import PoolLabConfigEntry, PoolLabDevice
from .entity import PoolLabEntity
from .readings import COMBINED_CHLORINE_LIMIT, chlorine_advice

PARALLEL_UPDATES = 0
# For the reception; the device sends up to 50 advertisements per second.
SCAN_INTERVAL = timedelta(seconds=30)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoolLabConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors."""
    async_add_entities(
        [PoolLabReachable(entry.runtime_data), PoolLabShockNeeded(entry.runtime_data)]
    )


class PoolLabReachable(PoolLabEntity, BinarySensorEntity):
    """Whether Home Assistant hears the device now."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Polling only looks at what the Bluetooth integration already knows.
    _attr_should_poll = True
    _attr_translation_key = "reachable"

    def __init__(self, device: PoolLabDevice) -> None:
        """Initialize the binary sensor."""
        super().__init__(device, "reachable")

    @property
    def is_on(self) -> bool:
        """Return whether the device is heard."""
        return self.device.advertisement is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the reception and the result of the last read."""
        attributes: dict[str, Any] = {
            "last_read_successful": self.device.last_read_successful
        }
        if advertisement := self.device.advertisement:
            attributes["rssi"] = advertisement.rssi
            attributes["received_via"] = self.device.receiver_name(advertisement)
        return attributes


class PoolLabShockNeeded(PoolLabEntity, BinarySensorEntity):
    """Whether there is too much combined chlorine; unknown when we cannot tell."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "shock_needed"

    def __init__(self, device: PoolLabDevice) -> None:
        """Initialize the binary sensor."""
        super().__init__(device, "shock_needed")

    @property
    def is_on(self) -> bool | None:
        """Return whether a shock treatment is needed."""
        combined = self.device.combined_chlorine
        if isinstance(combined, str):
            return None
        return combined.value > COMBINED_CHLORINE_LIMIT

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the reasoning."""
        combined = self.device.combined_chlorine
        attributes: dict[str, Any] = {}
        if not isinstance(combined, str):
            attributes["combined_chlorine"] = combined.value
            attributes["free_chlorine"] = combined.free
        attributes["threshold"] = COMBINED_CHLORINE_LIMIT
        # Free chlorine has the same target for every test.
        free_chlorine = self.device.chlorine_pairs[0][0]
        attributes["advice"] = chlorine_advice(
            combined, self.device.targets[free_chlorine].low, self.device.value_unit
        )
        return attributes
