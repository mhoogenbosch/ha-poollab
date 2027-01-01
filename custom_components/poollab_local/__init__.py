"""PoolLab Local: read a PoolLab 1.0 or 2.0 water tester over Bluetooth."""

import logging

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_MODEL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.hass_dict import HassKey

from .catalog import targets_with
from .const import (
    CONF_TARGETS,
    DOMAIN,
    MODEL_2,
    NAME_2,
    SERVICE_UUID,
    SERVICE_UUID_2,
)
from .device import PoolLab1Device, PoolLabConfigEntry, PoolLabDevice
from .device2 import PoolLab2Device
from .discovery import is_poollab, is_poollab_2

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.SENSOR,
]

_DEVICES: HassKey[dict[str, PoolLabDevice]] = HassKey(f"{DOMAIN}_devices")

# Unique ID suffixes of what a PoolLab 1.0 has and a 2.0 has not.
_ONLY_ON_1 = (
    "unit_mode",
    "contrast",
    "set_time_button",
    "sleep_button",
    "restart_button",
    "contrast_up",
    "contrast_down",
    "erase_memory",
)
# And the other way round.
_ONLY_ON_2 = ("battery_voltage",)


async def async_setup_entry(hass: HomeAssistant, entry: PoolLabConfigEntry) -> bool:
    """Set up the entry; that works with the device switched off."""
    model, decided_by = _recognise_model(hass, entry)
    device = entry.runtime_data = _async_get_device(hass, entry, model, decided_by)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def update_registry() -> None:
        """Fill in what only a read can tell about the device."""
        if device.about:
            dr.async_get(hass).async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, device.address)},
                model=device.about.model,
                sw_version=device.about.sw_version,
                hw_version=device.about.hw_version,
            )

    entry.async_on_unload(device.async_add_listener(update_registry))
    if decided_by == "title":
        entry.async_on_unload(
            device.async_add_listener(lambda: _check_model(hass, entry, device))
        )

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
    # A running operation just ends.
    hass.data.get(_DEVICES, {}).pop(entry.data[CONF_ADDRESS], None)


@callback
def _async_get_device(
    hass: HomeAssistant,
    entry: PoolLabConfigEntry,
    model: type[PoolLabDevice],
    decided_by: str,
) -> PoolLabDevice:
    """Return the device of an entry, the same one as before a reload."""
    address: str = entry.data[CONF_ADDRESS]
    devices = hass.data.setdefault(_DEVICES, {})
    is_new = not isinstance(devices.get(address), model)
    if is_new:
        devices[address] = model(hass, address)
    device = devices[address]
    # What decided it first says more than that it was stored since.
    if is_new or decided_by != "stored":
        device.model_decided_by = decided_by
    device.targets = targets_with(
        entry.options.get(CONF_TARGETS), device.default_targets
    )
    return device


@callback
def _recognise_model(  # noqa: PLR0911 - one for each rule
    hass: HomeAssistant, entry: PoolLabConfigEntry
) -> tuple[type[PoolLabDevice], str]:
    """Return the model of an entry and what decided it, for the diagnostics.

    Version 3.0.1 could add a 2.0, but not read it. Such an entry has no model yet.
    The address tells nothing: the maker uses the same range for the 1.0.
    """
    if entry.data.get(CONF_MODEL) == MODEL_2:
        return PoolLab2Device, "stored"
    address: str = entry.data[CONF_ADDRESS]
    registered = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    if any(device.sw_version for device in registered):
        # It was read before, so it is a 1.0, whatever the user named it.
        return PoolLab1Device, "read before"
    known = hass.data.get(_DEVICES, {}).get(address)
    if isinstance(known, PoolLab1Device) and known.model_decided_by == "service":
        return PoolLab1Device, "service"
    advertisement = bluetooth.async_last_service_info(hass, address, connectable=True)
    if advertisement and is_poollab_2(advertisement):
        _convert_to_2(hass, entry)
        return PoolLab2Device, "advertisement"
    if advertisement and is_poollab(advertisement):
        return PoolLab1Device, "advertisement"
    if entry.title.startswith(NAME_2):
        # Probably the name it advertised, but the user can have typed it. So nothing is
        # stored or removed until a connection proves it.
        return PoolLab2Device, "title"
    return PoolLab1Device, "default"


@callback
def _check_model(
    hass: HomeAssistant, entry: PoolLabConfigEntry, device: PoolLabDevice
) -> None:
    """Settle a model that only the title told, once a connection showed the services."""
    if CONF_MODEL in entry.data:
        return
    services = {uuid for report in device.reports for uuid in report.services}
    if SERVICE_UUID_2 in services:
        device.model_decided_by = "service"
        _convert_to_2(hass, entry)
    elif SERVICE_UUID in services:
        _LOGGER.info("An entry with the name of a PoolLab 2.0 is a PoolLab 1.0")
        _remove_entities(hass, entry, _ONLY_ON_2)
        # The reload finds this one. Nothing was sent to the device yet.
        address: str = entry.data[CONF_ADDRESS]
        hass.data[_DEVICES][address] = PoolLab1Device(hass, address)
        hass.data[_DEVICES][address].model_decided_by = "service"
        hass.config_entries.async_schedule_reload(entry.entry_id)


@callback
def _convert_to_2(hass: HomeAssistant, entry: PoolLabConfigEntry) -> None:
    """Turn an entry of version 3.0.1 into one for a 2.0; only when that is certain."""
    _LOGGER.info("An entry of an earlier version is now one for a PoolLab 2.0")
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_MODEL: MODEL_2}
    )
    _remove_entities(hass, entry, _ONLY_ON_1)


@callback
def _remove_entities(
    hass: HomeAssistant, entry: PoolLabConfigEntry, suffixes: tuple[str, ...]
) -> None:
    """Remove the entities that the model does not have from the registry."""
    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        if entity.unique_id.removeprefix(f"{entry.data[CONF_ADDRESS]}_") in suffixes:
            entities.async_remove(entity.entity_id)
