"""PoolLab Local: read a PoolLab 1.0 or 2.0 water tester over Bluetooth."""

import logging

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_MODEL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util.hass_dict import HassKey

from .catalog import targets_with
from .const import CONF_TARGETS, DOMAIN, MODEL_2, NAME_2, SERVICE_UUID
from .device import PoolLab1Device, PoolLabConfigEntry, PoolLabDevice
from .device2 import PoolLab2Device
from .discovery import is_poollab_2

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


async def async_setup_entry(hass: HomeAssistant, entry: PoolLabConfigEntry) -> bool:
    """Set up the entry; that works with the device switched off."""
    decided_by = _recognise_model(hass, entry)
    device = entry.runtime_data = _async_get_device(hass, entry, decided_by)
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
    hass: HomeAssistant, entry: PoolLabConfigEntry, decided_by: str
) -> PoolLabDevice:
    """Return the device of an entry, the same one as before a reload."""
    address: str = entry.data[CONF_ADDRESS]
    model = PoolLab2Device if entry.data.get(CONF_MODEL) == MODEL_2 else PoolLab1Device
    devices = hass.data.setdefault(_DEVICES, {})
    # Another model: recognised only now, see below.
    if not isinstance(devices.get(address), model):
        devices[address] = model(hass, address)
        devices[address].model_decided_by = decided_by
    device = devices[address]
    device.targets = targets_with(
        entry.options.get(CONF_TARGETS), device.default_targets
    )
    return device


@callback
def _recognise_model(hass: HomeAssistant, entry: PoolLabConfigEntry) -> str:
    """Turn an entry that version 3.0.1 made for a PoolLab 2.0 into one that works.

    That version could add a 2.0, but not read it. The title is the name it advertised.
    The address tells nothing: the maker uses the same range for the 1.0.
    Returns what decided the model, for the diagnostics.
    """
    if CONF_MODEL in entry.data:
        return "stored"
    address: str = entry.data[CONF_ADDRESS]
    registered = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    if any(device.sw_version for device in registered):
        # It was read before, so it is a 1.0, whatever the user named it.
        return "read before"
    advertisement = bluetooth.async_last_service_info(hass, address, connectable=True)
    if advertisement and SERVICE_UUID in advertisement.service_uuids:
        return "advertisement"
    if advertisement and is_poollab_2(advertisement):
        decided_by = "advertisement"
    elif entry.title.startswith(NAME_2):
        decided_by = "title"
    else:
        return "default"
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_MODEL: MODEL_2}
    )
    entities = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
        if entity.unique_id.removeprefix(f"{address}_") in _ONLY_ON_1:
            entities.async_remove(entity.entity_id)
    return decided_by
