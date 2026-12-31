"""Config and options flow of PoolLab Local."""

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
)

from .catalog import DEFAULT_TARGETS, MEASURE_TYPES, targets_with
from .const import CONF_TARGETS, DEFAULT_NAME, DOMAIN, PARTS_PER_MILLION, SERVICE_UUID
from .device import PoolLabConfigEntry


def _name(info: BluetoothServiceInfoBleak) -> str:
    """Return the advertised name; without one, Bluetooth reports the address."""
    if not info.name or info.name == info.address:
        return DEFAULT_NAME
    return info.name


def _is_poollab(info: BluetoothServiceInfoBleak) -> bool:
    """Recognise the device in the same way as the matchers in the manifest."""
    return SERVICE_UUID in info.service_uuids or info.name.startswith(DEFAULT_NAME)


class PoolLabConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a PoolLab that was discovered, or picked from what is in range."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._found: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: PoolLabConfigEntry) -> PoolLabOptionsFlow:
        """Return the options flow."""
        return PoolLabOptionsFlow()

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a discovered device."""
        address = discovery_info.address.upper()
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()
        self._found = {address: _name(discovery_info)}
        self.context["title_placeholders"] = {"name": self._found[address]}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to add the discovered device."""
        ((address, name),) = self._found.items()
        if user_input is not None:
            return self._create(address)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": name, "address": address},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user pick a device."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self._create(address)

        configured = self._async_current_ids(include_ignore=False)
        self._found = {
            address: _name(info)
            for info in async_discovered_service_info(self.hass, connectable=True)
            if _is_poollab(info) and (address := info.address.upper()) not in configured
        }
        if not self._found:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=address, label=f"{name} ({address})"
                                )
                                for address, name in self._found.items()
                            ]
                        )
                    )
                }
            ),
        )

    def _create(self, address: str) -> ConfigFlowResult:
        """Create the entry."""
        return self.async_create_entry(
            title=self._found[address], data={CONF_ADDRESS: address}
        )


class PoolLabOptionsFlow(OptionsFlowWithReload):
    """Change the target ranges."""

    async def async_step_init(
        self, user_input: dict[str, float] | None = None
    ) -> ConfigFlowResult:
        """Show and check the minimum and maximum of every parameter."""
        errors: dict[str, str] = {}
        if user_input is not None:
            targets = {
                target.key: [
                    user_input[f"{target.key}_min"],
                    user_input[f"{target.key}_max"],
                ]
                for target in DEFAULT_TARGETS.values()
            }
            errors = {
                f"{key}_min": "min_not_below_max"
                for key, (low, high) in targets.items()
                if low >= high
            }
            if not errors:
                return self.async_create_entry(data={CONF_TARGETS: targets})

        schema: dict[vol.Marker, NumberSelector] = {}
        current: dict[str, float] = {}
        saved = self.config_entry.options.get(CONF_TARGETS, {})
        for type_id, target in targets_with(saved).items():
            config = NumberSelectorConfig(
                min=0, step="any", mode=NumberSelectorMode.BOX
            )
            if not MEASURE_TYPES[type_id].is_ph:
                config["unit_of_measurement"] = PARTS_PER_MILLION
            for bound, value in (("min", target.low), ("max", target.high)):
                field = f"{target.key}_{bound}"
                schema[vol.Required(field)] = NumberSelector(config)
                current[field] = value
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(schema), user_input or current
            ),
            errors=errors,
        )
