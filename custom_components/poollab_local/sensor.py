"""Sensors of the PoolLab."""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite, nan
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    Platform,
    UnitOfElectricPotential,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import ElectricPotentialConverter

from .device import PoolLabConfigEntry, PoolLabDevice
from .device2 import PoolLab2Device
from .entity import PoolLabEntity
from .readings import (
    COMBINED_CHLORINE_LIMIT,
    STATUS_OK,
    STATUS_OVER_RANGE,
    Measured,
    Reading,
    Skipped,
    measured_range_status,
    range_status,
)

PARALLEL_UPDATES = 0
# For the reception; the device sends up to 50 advertisements per second.
SCAN_INTERVAL = timedelta(seconds=30)

UNKNOWN_TYPE_DECIMALS = 2


def _whole_number(state: State) -> int:
    """Parse the state of a sensor with whole numbers."""
    return int(float(state.state))


def _volts(state: State) -> float | None:
    """Parse the state of a voltage, for which the user can choose another unit."""
    value = float(state.state)
    if not isfinite(value):
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT, UnitOfElectricPotential.VOLT)
    return ElectricPotentialConverter.convert(value, unit, UnitOfElectricPotential.VOLT)


def _time(state: State) -> datetime | None:
    """Parse the state of a timestamp."""
    return dt_util.parse_datetime(state.state)


@dataclass(frozen=True, kw_only=True)
class PoolLabSensorDescription(SensorEntityDescription):
    """Describes a sensor with a single value from the last read."""

    unique_id_suffix: str
    # It gets the device of its own model.
    value_fn: Callable[[Any], float | datetime | None]
    # Turns the last state into a value after a restart; None: do not restore.
    restore_fn: Callable[[State], float | datetime | None] | None = None


BATTERY = PoolLabSensorDescription(
    key="battery",
    unique_id_suffix="battery",
    device_class=SensorDeviceClass.BATTERY,
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=PERCENTAGE,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda device: device.battery,
    restore_fn=_whole_number,
)
LAST_MEASUREMENT = PoolLabSensorDescription(
    key="last_measurement",
    unique_id_suffix="last_measurement",
    device_class=SensorDeviceClass.TIMESTAMP,
    value_fn=lambda device: device.last_measurement,
    restore_fn=_time,
)
CLOCK_DRIFT = PoolLabSensorDescription(
    key="clock_drift",
    unique_id_suffix="clock_drift",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    value_fn=lambda device: device.clock_drift,
)
LCD_CONTRAST = PoolLabSensorDescription(
    key="lcd_contrast",
    unique_id_suffix="contrast",
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    value_fn=lambda device: device.contrast,
)
BATTERY_VOLTAGE = PoolLabSensorDescription(
    key="battery_voltage",
    unique_id_suffix="battery_voltage",
    device_class=SensorDeviceClass.VOLTAGE,
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=UnitOfElectricPotential.VOLT,
    state_class=SensorStateClass.MEASUREMENT,
    suggested_display_precision=2,
    value_fn=lambda device: device.battery_voltage,
    restore_fn=_volts,
)
STORED_RESULTS = PoolLabSensorDescription(
    key="stored_results",
    unique_id_suffix="result_count",
    entity_category=EntityCategory.DIAGNOSTIC,
    state_class=SensorStateClass.MEASUREMENT,
    value_fn=lambda device: device.result_count,
    restore_fn=_whole_number,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PoolLabConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors, and one per measurement type as soon as it is seen."""
    device = entry.runtime_data
    own: list[PoolLabSensor]
    if isinstance(device, PoolLab2Device):
        own = [
            PoolLab2Battery(device, BATTERY),
            PoolLab2Battery(device, BATTERY_VOLTAGE),
        ]
    else:
        own = [PoolLabSensor(device, BATTERY), PoolLabSensor(device, LCD_CONTRAST)]
    async_add_entities(
        [
            *own,
            PoolLabSensor(device, LAST_MEASUREMENT),
            PoolLabSensor(device, CLOCK_DRIFT),
            PoolLabStoredResults(device, STORED_RESULTS),
            PoolLabSignalStrength(device),
            PoolLabViaProxy(device),
            PoolLabCombinedChlorine(device),
        ]
    )

    prefix = f"{device.address}_measure_"
    added: set[int] = set()

    @callback
    def add_types(type_ids: set[int]) -> None:
        """Add the types that have no sensor yet."""
        if new := type_ids - added:
            added.update(new)
            async_add_entities(
                PoolLabMeasurement(device, type_id) for type_id in sorted(new)
            )

    # Types seen before the restart, so that they are there with the device off.
    add_types(
        {
            int(suffix)
            for registered in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
            if registered.domain == Platform.SENSOR
            and registered.unique_id.startswith(prefix)
            and (suffix := registered.unique_id.removeprefix(prefix)).isdecimal()
        }
    )
    entry.async_on_unload(
        device.async_add_listener(lambda: add_types(set(device.readings)))
    )


class PoolLabSensor(PoolLabEntity, RestoreEntity, SensorEntity):
    """A sensor with a single value from the last read."""

    entity_description: PoolLabSensorDescription
    _restored: float | datetime | None = None

    def __init__(
        self, device: PoolLabDevice, description: PoolLabSensorDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(device, description.unique_id_suffix)
        self.entity_description = description
        self._attr_translation_key = description.key

    async def async_added_to_hass(self) -> None:
        """Bring back the last value."""
        await super().async_added_to_hass()
        restore = self.entity_description.restore_fn
        if restore and (last_state := await self.async_get_last_state()):
            # Not a number or a time, such as unknown; infinity overflows.
            with suppress(ValueError, OverflowError):
                self._restored = restore(last_state)

    @property
    def native_value(self) -> float | datetime | None:
        """Return the value of the last read, or else the restored one."""
        value = self.entity_description.value_fn(self.device)
        return self._restored if value is None else value


class PoolLab2Battery(PoolLabSensor):
    """The battery of a PoolLab 2.0, unknown after a read with an impossible voltage."""

    @property
    def native_value(self) -> float | datetime | None:
        """Return the value of the last read, and the restored one only before that."""
        if self.device.about:
            return self.entity_description.value_fn(self.device)
        return super().native_value


class PoolLabStoredResults(PoolLabSensor):
    """Number of results in the memory of the device."""

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how full the memory is."""
        attributes: dict[str, Any] = {"maximum": self.device.max_results}
        if isinstance(count := self.native_value, int):
            attributes["memory_full"] = count >= self.device.max_results
        return attributes


class PoolLabSignalStrength(PoolLabEntity, SensorEntity):
    """Signal strength of the last advertisement."""

    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    # Polling only looks at what the Bluetooth integration already knows.
    _attr_should_poll = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "signal_strength"

    def __init__(self, device: PoolLabDevice) -> None:
        """Initialize the sensor."""
        super().__init__(device, "signal_strength")

    @property
    def native_value(self) -> int | None:
        """Return the signal strength, None when the device is not heard."""
        advertisement = self.device.advertisement
        return advertisement.rssi if advertisement else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return what hears the device."""
        if advertisement := self.device.advertisement:
            return {"received_via": self.device.receiver_name(advertisement)}
        return None


class PoolLabViaProxy(PoolLabEntity, SensorEntity):
    """The adapter or proxy that hears the device, or was the last to do so."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = True
    _attr_translation_key = "via_proxy"

    def __init__(self, device: PoolLabDevice) -> None:
        """Initialize the sensor."""
        super().__init__(device, "proxy")

    @property
    def native_value(self) -> str | None:
        """Return the name."""
        return self.device.last_receiver

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the reception."""
        if advertisement := self.device.advertisement:
            return {
                "in_range": True,
                "rssi": advertisement.rssi,
                "source_id": advertisement.source,
            }
        return {"in_range": False}


class PoolLabCombinedChlorine(PoolLabEntity, SensorEntity):
    """Total minus free chlorine."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_translation_key = "combined_chlorine"

    def __init__(self, device: PoolLabDevice) -> None:
        """Initialize the sensor."""
        super().__init__(device, "combined_chlorine")
        self._attr_native_unit_of_measurement = device.value_unit

    @property
    def native_value(self) -> float | None:
        """Return the value, None without two readings that belong together."""
        combined = self.device.combined_chlorine
        return None if isinstance(combined, str) else combined.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the pair, or why there is none."""
        combined = self.device.combined_chlorine
        if isinstance(combined, str):
            return {"reason_unavailable": combined}
        return {
            "free_chlorine": combined.free,
            "total_chlorine": combined.total,
            "ideal_high": COMBINED_CHLORINE_LIMIT,
            "ideal_range_status": range_status(
                combined.value, 0, COMBINED_CHLORINE_LIMIT, 2
            ),
            "measured_at": _local_iso(combined.measured_at),
        }


class PoolLabMeasurement(PoolLabEntity, RestoreEntity, SensorEntity):
    """The newest usable result of one measurement type."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, device: PoolLabDevice, type_id: int) -> None:
        """Initialize the sensor."""
        super().__init__(device, f"measure_{type_id}")
        self._type_id = type_id
        self._type = device.measure_types.get(type_id)
        self._restored = Reading()
        if self._type:
            self._attr_translation_key = f"measure_{type_id}"
            self._attr_suggested_display_precision = self._type.decimals
        else:
            self._attr_translation_key = "measure_unknown"
            self._attr_translation_placeholders = {"type": str(type_id)}
            self._attr_suggested_display_precision = UNKNOWN_TYPE_DECIMALS
        if self._type and self._type.is_ph:
            self._attr_device_class = SensorDeviceClass.PH
        else:
            self._attr_native_unit_of_measurement = device.value_unit

    async def async_added_to_hass(self) -> None:
        """Bring back the last reading."""
        await super().async_added_to_hass()
        if last_state := await self.async_get_last_state():
            self._restored = _reading_from_state(last_state)

    @property
    def _reading(self) -> Reading:
        """Return the reading of this session on top of the restored one."""
        if reading := self.device.readings.get(self._type_id):
            return self._restored.updated_with(reading)
        return self._restored

    @property
    def native_value(self) -> float | None:
        """Return the value."""
        value = self._reading.value
        return value.value if value else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return where the value comes from and how to judge it."""
        reading = self._reading
        attributes: dict[str, Any] = {}
        if value := reading.value:
            attributes["status"] = STATUS_OVER_RANGE if value.is_minimum else STATUS_OK
            if value.measure_id is not None:
                attributes["measure_id"] = value.measure_id
            if value.measured_at:
                attributes["measured_at"] = _local_iso(value.measured_at)
            if value.is_minimum:
                attributes["value_is_minimum"] = True
        if self._type:
            attributes["range_min"] = self._type.range_min
            attributes["range_max"] = self._type.range_max
            if target := self.device.targets.get(self._type_id):
                attributes["ideal_low"] = target.low
                attributes["ideal_high"] = target.high
                if value and (
                    status := measured_range_status(
                        value, target.low, target.high, self._type.decimals
                    )
                ):
                    attributes["ideal_range_status"] = status
        if skipped := reading.skipped:
            attributes["skipped_reading"] = skipped.reason
            if skipped.measured_at:
                attributes["skipped_reading_at"] = _local_iso(skipped.measured_at)
        return attributes


def _local_iso(moment: datetime) -> str:
    """Format a time for an attribute."""
    return dt_util.as_local(moment).isoformat()


def _time_from(state: State, attribute: str) -> datetime | None:
    """Parse the time in an attribute of a stored state."""
    return dt_util.parse_datetime(str(state.attributes.get(attribute)))


def _reading_from_state(state: State) -> Reading:
    """Rebuild a reading from the last state, also one of an earlier version."""
    value = None
    try:
        number = float(state.state)
    except ValueError:  # unknown, unavailable or something else that is no number
        number = nan
    if isfinite(number):
        value = Measured(
            number,
            state.attributes.get("measure_id"),
            _time_from(state, "measured_at"),
            is_minimum=state.attributes.get("status") == STATUS_OVER_RANGE,
        )
    skipped = None
    if reason := state.attributes.get("skipped_reading"):
        skipped = Skipped(reason, _time_from(state, "skipped_reading_at"))
    return Reading(value, skipped)
