"""Setup and options."""

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.poollab_local.const import DOMAIN
from homeassistant.components import bluetooth
from homeassistant.config_entries import (
    SOURCE_BLUETOOTH,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from tests.common import make_service_info
from tests.fakes import ADDRESS, FakePoolLab

pytestmark = pytest.mark.usefixtures("poollab")


async def test_discovered_by_home_assistant(hass: HomeAssistant) -> None:
    """Both matchers in the manifest start a flow, other devices do not."""
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(make_service_info("00:A0:50:00:00:01", name="Pool tester"))
    receive(make_service_info("00:A0:50:00:00:02", service_uuids=()))
    receive(make_service_info("00:A0:50:00:00:03", name="Lamp", service_uuids=()))
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert {flow["context"]["unique_id"] for flow in flows} == {
        "00:A0:50:00:00:01",
        "00:A0:50:00:00:02",
    }


@pytest.mark.parametrize(
    ("name", "title"), [("PoolLab 42", "PoolLab 42"), (ADDRESS, "PoolLab")]
)
async def test_bluetooth(hass: HomeAssistant, name: str, title: str) -> None:
    """One confirmation creates the entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_BLUETOOTH},
        data=make_service_info(
            ADDRESS.lower(), name=name.replace(ADDRESS, ADDRESS.lower())
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == title
    assert result["data"] == {"address": ADDRESS}
    assert result["result"].unique_id == ADDRESS
    assert result["result"].version == 1


async def test_bluetooth_configured(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """A device is only added once."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=make_service_info(ADDRESS)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The list holds PoolLabs that were not added yet, ignored ones included."""
    other = "00:A0:50:00:00:02"
    MockConfigEntry(domain=DOMAIN, unique_id=other, source=SOURCE_IGNORE).add_to_hass(
        hass
    )
    infos = [
        make_service_info(ADDRESS),
        make_service_info(other),
        make_service_info("00:A0:50:00:00:03", name="Lamp", service_uuids=()),
    ]
    with patch(
        "custom_components.poollab_local.config_flow.async_discovered_service_info",
        return_value=infos,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM
    (selector,) = result["data_schema"].schema.values()
    assert [option["value"] for option in selector.config["options"]] == [other]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"address": other}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"address": other}


async def test_user_nothing_found(hass: HomeAssistant) -> None:
    """An explanation instead of an empty list."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_options(
    hass: HomeAssistant, entry: MockConfigEntry, setup, poollab: FakePoolLab
) -> None:
    """Targets are checked, saved and used after a reload."""
    await setup()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    fields = {
        str(marker): marker.description["suggested_value"]
        for marker in result["data_schema"].schema
    }
    assert len(fields) == 14
    assert fields["ph_min"] == 7.0
    assert fields["ph_max"] == 7.4

    wrong = {**fields, "ph_min": 7.4, "bromine_min": 9, "alkalinity_max": 111}
    result = await hass.config_entries.options.async_configure(result["flow_id"], wrong)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        "ph_min": "min_not_below_max",
        "bromine_min": "min_not_below_max",
    }
    assert {
        str(marker): marker.description["suggested_value"]
        for marker in result["data_schema"].schema
    } == wrong

    emptied = {key: value for key, value in fields.items() if key != "ph_min"}
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(result["flow_id"], emptied)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**fields, "ph_min": 7.1}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options["targets"]["ph"] == [7.1, 7.4]
    assert entry.options["targets"]["free_chlorine"] == [1.0, 3.0]
    assert entry.runtime_data.targets[9].low == 7.1


@pytest.mark.parametrize("targets", [None, {"ph": None}, {"ph": ["7", "8"]}])
async def test_malformed_options(
    hass: HomeAssistant, entry: MockConfigEntry, setup, targets: object
) -> None:
    """Options that make no sense do not stop setup, and can be repaired."""
    hass.config_entries.async_update_entry(entry, options={"targets": targets})
    await setup()
    assert entry.state is ConfigEntryState.LOADED
    result = await hass.config_entries.options.async_init(entry.entry_id)
    suggested = {
        str(marker): marker.description["suggested_value"]
        for marker in result["data_schema"].schema
    }
    assert (suggested["ph_min"], suggested["ph_max"]) == (7.0, 7.4)
