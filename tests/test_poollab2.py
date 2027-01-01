"""The PoolLab 2.0 in Home Assistant."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import patch

from bleak.exc import BleakError
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    mock_restore_cache,
)

from custom_components.poollab_local.catalog2 import PARAMETERS
from custom_components.poollab_local.const import DOMAIN
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    restore_state,
)
from tests.common import SERVICE_UUID, make_service_info
from tests.fakes import ADDRESS, FakeClient, record
from tests.fakes2 import (
    ACCOUNT,
    MISO_CMD,
    MISO_SIG,
    MOSI,
    READ_ONLY,
    SERVICE,
    FakeServices,
    characteristic,
    record2,
    utc,
)
from tests.test_entities import BASE_ENTITIES, registered
from tests.test_init import problems

CLIENT2 = "custom_components.poollab_local.client2"
DEVICE = "custom_components.poollab_local.device"
# The address of a real PoolLab 1.0. The documentation of the 2.0 names the same prefix.
MAKER_ADDRESS = "60:44:7A:00:00:01"

ENTITIES_2 = {
    ("button", "refresh_button"),
    ("sensor", "battery"),
    ("sensor", "battery_voltage"),
    ("sensor", "last_measurement"),
    ("sensor", "signal_strength"),
    ("sensor", "proxy"),
    ("sensor", "result_count"),
    ("sensor", "clock_drift"),
    ("sensor", "combined_chlorine"),
    ("binary_sensor", "reachable"),
    ("binary_sensor", "shock_needed"),
}


@pytest.mark.parametrize(
    ("address", "name", "service_uuids", "is_2"),
    [
        (ADDRESS, "PoolLab2", (), True),
        (ADDRESS, "PoolLab2 pool", (), True),
        (ADDRESS, "Pool tester", (SERVICE,), True),
        (ADDRESS, "PoolLab", (), False),
        (ADDRESS, "PoolLab 2", (), False),
        (ADDRESS, "PoolLab", (SERVICE_UUID,), False),
        (MAKER_ADDRESS, "PoolLab", (), False),
        (MAKER_ADDRESS, "PoolLab", (SERVICE_UUID,), False),
        (ADDRESS, "PoolLab2", (SERVICE_UUID,), False),
    ],
)
@pytest.mark.parametrize("source", [SOURCE_BLUETOOTH, SOURCE_USER])
@pytest.mark.usefixtures("poollab2")
async def test_model_at_setup(
    hass: HomeAssistant, address: str, name: str, service_uuids, is_2: bool, source: str
) -> None:
    """The name or the service tells the model, never the address."""
    info = make_service_info(address, name=name, service_uuids=service_uuids)
    with patch(
        "custom_components.poollab_local.config_flow.async_discovered_service_info",
        return_value=[info],
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": source},
            data=info if source == SOURCE_BLUETOOTH else None,
        )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {} if source == SOURCE_BLUETOOTH else {"address": address}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == name
    assert result["data"] == (
        {"address": address, "model": "2.0"} if is_2 else {"address": address}
    )


@pytest.mark.usefixtures("poollab2")
async def test_discovered_by_service(hass: HomeAssistant) -> None:
    """The matcher for the service of the 2.0 starts a flow."""
    receive = bluetooth.async_get_advertisement_callback(hass)
    receive(make_service_info(ADDRESS, name="Tester", service_uuids=(SERVICE,)))
    await hass.async_block_till_done(wait_background_tasks=True)
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["unique_id"] == ADDRESS


async def test_values(
    hass: HomeAssistant, entry2, setup2, poollab2, entity_id, entity_registry
) -> None:
    """A read fills the sensors, with exactly the expected frames."""
    poollab2.device_time += 7
    poollab2.records = [
        record2(341, 7.25, "2026-07-01T08:00:00"),
        record2(341, 6.0, "2026-07-01T08:30:00", status=1),
        record2(321, 1.5, "2026-07-01T08:10:00"),
        record2(325, 1_000_000.0, "2026-07-01T08:11:00", status=1),
        record2(999, 1.0, 0),
    ]
    poollab2.switch_on()
    await setup2()
    assert poollab2.frames == [
        b"\x03",
        b"\x04",
        bytes.fromhex("21 00000000 78000000"),
    ]
    assert poollab2.open_connections == 0
    measures = {("sensor", f"measure_{i}") for i in (341, 321, 325, 999)}
    assert registered(hass, entry2) == ENTITIES_2 | measures

    def state(suffix: str) -> State:
        found = hass.states.get(entity_id("sensor", suffix))
        assert found
        return found

    assert state("battery").state == "65"
    assert state("battery").attributes["device_class"] == "battery"
    assert state("battery_voltage").state == "3.9"
    assert state("battery_voltage").attributes["unit_of_measurement"] == "V"
    precision = entity_registry.async_get(entity_id("sensor", "battery_voltage"))
    assert precision.options["sensor"]["suggested_display_precision"] == 2
    assert state("clock_drift").state == "7"
    assert state("result_count").state == "5"
    assert state("result_count").attributes["maximum"] == 1024
    assert state("result_count").attributes["memory_full"] is False
    assert state("last_measurement").state == "2026-07-01T08:30:00+00:00"

    attributes = dict(state("measure_341").attributes)
    assert state("measure_341").state == "7.25"
    assert attributes.pop("friendly_name") == "PoolLab pH"
    assert attributes == {
        "state_class": "measurement",
        "device_class": "ph",
        "status": "ok",
        "measured_at": "2026-07-01T10:00:00+02:00",
        "range_min": 6.5,
        "range_max": 8.4,
        "ideal_low": 7.0,
        "ideal_high": 7.4,
        "ideal_range_status": "ok",
        "skipped_reading": "under_range",
        "skipped_reading_at": "2026-07-01T10:30:00+02:00",
    }
    total = state("measure_325")
    assert total.state == "6.0"
    assert total.attributes["value_is_minimum"] is True
    assert total.attributes["unit_of_measurement"] == "mg/L"
    assert state("measure_999").attributes["friendly_name"] == (
        "PoolLab Unknown type 999"
    )
    assert state("measure_999").attributes["unit_of_measurement"] == "mg/L"
    assert state("combined_chlorine").attributes["unit_of_measurement"] == "mg/L"

    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry2.entry_id)
    assert (device.name, device.manufacturer) == ("PoolLab", "Water-i.d.")
    assert device.model == "PoolLab 2.0"
    assert (device.sw_version, device.hw_version) == ("7", "1")


@pytest.mark.parametrize(
    ("count", "requests"), [(0, 0), (1, 1), (20, 1), (21, 2), (1024, 52)]
)
async def test_memory(
    hass: HomeAssistant, entry2, setup2, poollab2, entity_id, count: int, requests: int
) -> None:
    """Everything that is stored is read, up to a full memory."""
    start = utc("2026-06-01T00:00:00")
    poollab2.records = [record2(333, i, start + i) for i in range(count)]
    poollab2.switch_on()
    await setup2()
    assert entry2.runtime_data.last_read_successful
    assert poollab2.commands.count(0x21) == requests
    stored = hass.states.get(entity_id("sensor", "result_count"))
    assert stored.state == str(count)
    assert stored.attributes["memory_full"] is (count == 1024)
    if count:
        newest = hass.states.get(entity_id("sensor", "measure_333"))
        assert float(newest.state) == count - 1


async def test_every_parameter_has_a_name(
    hass: HomeAssistant, setup2, poollab2, entity_id
) -> None:
    """All 41 have a name of their own, also next to the calculated chlorine."""
    poollab2.records = [record2(parameter_id, 1.0) for parameter_id in PARAMETERS]
    poollab2.switch_on()
    await setup2()
    suffixes = [f"measure_{i}" for i in PARAMETERS] + ["combined_chlorine"]
    names = {
        hass.states.get(entity_id("sensor", suffix)).attributes["friendly_name"]
        for suffix in suffixes
    }
    assert len(names) == 42
    assert not [name for name in names if "measure" in name and "(" not in name]


async def test_chlorine(hass: HomeAssistant, setup2, poollab2, entity_id) -> None:
    """The advice uses the newest pair, mg/L and the target of the user."""
    poollab2.records = [
        record2(322, 1.0, "2026-07-01T08:00:00"),
        record2(326, 1.9, "2026-07-01T08:01:00"),
        record2(321, 0.25, "2026-07-01T07:00:00"),
        record2(325, 0.25, "2026-07-01T07:01:00"),
    ]
    poollab2.switch_on()
    await setup2()
    combined = hass.states.get(entity_id("sensor", "combined_chlorine"))
    assert combined.state == "0.9"
    shock = hass.states.get(entity_id("binary_sensor", "shock_needed"))
    assert shock.state == "on"
    assert shock.attributes["advice"] == (
        "shock the pool - 0.90 mg/L chloramines, above the 0.5 mg/L target"
    )


async def test_chlorine_of_a_later_read(
    hass: HomeAssistant, setup2, poollab2, press, entity_id
) -> None:
    """A newer test that failed beats the pair of an earlier read, also after erasing."""
    await setup2()
    poollab2.records = [
        record2(322, 1.0, "2026-07-01T07:00:00"),
        record2(321, 1.0, "2026-07-01T08:00:00"),
        record2(325, 1.1, "2026-07-01T08:01:00"),
    ]
    poollab2.switch_on()
    await press("refresh_button")
    shock = entity_id("binary_sensor", "shock_needed")
    assert hass.states.get(shock).state == "off"
    poollab2.records = [record2(322, -1.0, "2026-07-01T09:00:00", status=1)]
    await press("refresh_button")
    reason = "the latest free chlorine measurement gave no usable value"
    assert hass.states.get(shock).state == "unknown"
    assert hass.states.get(shock).attributes["advice"] == f"cannot tell - {reason}"
    combined = hass.states.get(entity_id("sensor", "combined_chlorine"))
    assert combined.state == "unknown"
    assert combined.attributes["reason_unavailable"] == reason


@pytest.mark.parametrize("millivolts", [0, 2499, 5001])
async def test_implausible_voltage(
    hass: HomeAssistant, entry2, setup2, poollab2, press, entity_id, millivolts: int
) -> None:
    """Both battery sensors are unknown then, and the read goes on."""
    battery = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_battery", config_entry=entry2
    )
    mock_restore_cache(hass, [State(battery.entity_id, "55")])
    await setup2()
    assert hass.states.get(battery.entity_id).state == "55"
    poollab2.millivolts = millivolts
    poollab2.records = [record2(341, 7.25)]
    poollab2.switch_on()
    await press("refresh_button")
    assert entry2.runtime_data.last_read_successful
    assert hass.states.get(battery.entity_id).state == "unknown"
    assert hass.states.get(entity_id("sensor", "battery_voltage")).state == "unknown"
    assert hass.states.get(entity_id("sensor", "measure_341")).state == "7.25"


async def test_low_voltage_goes_on(
    hass: HomeAssistant, entry2, setup2, poollab2, entity_id, caplog
) -> None:
    """A low battery is only worth a debug line."""
    caplog.set_level(logging.DEBUG)
    poollab2.millivolts = 3600
    poollab2.switch_on()
    await setup2()
    assert entry2.runtime_data.last_read_successful
    assert "only 3600 mV" in caplog.text
    assert not problems(caplog)


@pytest.mark.parametrize(
    ("break_it", "text"),
    [
        (lambda d: d.status.update({0x03: 0x04}), "its battery is too low, charge it"),
        (lambda d: d.status.update({0x21: 0x40}), "it is busy with an upgrade"),
        (lambda d: d.status.update({0x04: 0x02}), "does not know the command"),
        (lambda d: d.signals.update({0x04: b"\x41\x01" + bytes(6)}), "type 0x41"),
        (lambda d: d.signals.update({0x03: b"\x42\x01" + bytes(6)}), "type 0x42"),
        (lambda d: d.signals.update({0x03: b"\x41\x01"}), "too short"),
        (lambda d: d.trouble.update({0x04: bytes(100)}), "100 bytes instead of 128"),
        (lambda d: d.trouble.update({0x21: bytes(47)}), "47 bytes instead of 48"),
        (
            lambda d: d.signals.update({0x21: b"\x42\x01\x18" + bytes(5)}),
            "24 bytes of results instead of 48",
        ),
        (lambda d: setattr(d, "result_count", 1025), "number of results: 1025"),
        (lambda d: d.trouble.update({0x03: "silent"}), "TimeoutError"),
        (lambda d: d.trouble.update({0x21: "drop"}), "connection lost"),
        (lambda d: d.trouble.update({0x04: BleakError("write")}), "no valid answer"),
        (lambda d: setattr(d, "service_uuid", "other"), "service of a PoolLab 2.0"),
        (
            lambda d: setattr(d, "characteristics", d.characteristics[:2]),
            f"found {MISO_CMD}, {MISO_SIG}",
        ),
        (
            lambda d: setattr(d, "characteristics", d.characteristics[1:]),
            f"found {MISO_SIG}, {MOSI}",
        ),
        (
            lambda d: d.characteristics.append(characteristic("extra", "write")),
            f"{MOSI}, extra",
        ),
    ],
)
async def test_failed_read_keeps_data(
    hass: HomeAssistant,
    entry2,
    setup2,
    poollab2,
    press,
    entity_id,
    caplog,
    break_it,
    text,
) -> None:
    """Every kind of failure: one warning, old data, no open connection."""
    poollab2.records = [record2(341, 7.25)]
    poollab2.switch_on()
    await setup2()
    poollab2.records = [record2(341, 7.25), record2(341, 8.0)]
    poollab2.millivolts = 4200
    break_it(poollab2)
    with patch(f"{CLIENT2}.COMMAND_TIMEOUT", 0.05):
        await press("refresh_button")
    (problem,) = problems(caplog)
    assert problem.levelno == logging.WARNING
    assert not problem.exc_info
    assert text in problem.getMessage()
    assert hass.states.get(entity_id("sensor", "measure_341")).state == "7.25"
    assert hass.states.get(entity_id("sensor", "battery")).state == "65"
    assert not entry2.runtime_data.last_read_successful
    assert poollab2.open_connections == 0
    assert set(poollab2.commands) <= READ_ONLY


async def test_not_seen(setup2, press, caplog) -> None:
    """The log explains how to switch on Bluetooth."""
    await setup2()
    assert not problems(caplog)
    await press("refresh_button")
    (problem,) = problems(caplog)
    assert "press the lower-right button twice" in problem.getMessage()


@pytest.mark.parametrize("moment", ["connect", "notify", 0x03, ("answer", 0x21)])
async def test_second_attempt(entry2, setup2, poollab2, moment, caplog) -> None:
    """A radio error gets one more attempt, like on the 1.0."""
    poollab2.records = [record2(341, 7.25)]
    poollab2.fail_once[moment] = BleakError("radio")
    poollab2.switch_on()
    await setup2()
    assert entry2.runtime_data.last_read_successful
    assert not poollab2.fail_once
    assert not problems(caplog)


@pytest.mark.parametrize("command", [0x03, 0x04, 0x21])
async def test_nothing_is_sent_after_a_timeout(
    entry2, setup2, poollab2, command: int
) -> None:
    """A late answer could be taken for that of the next command."""
    poollab2.records = [record2(341, 7.0)] * 21
    poollab2.delays[command] = 0.1
    poollab2.switch_on()
    with patch(f"{CLIENT2}.COMMAND_TIMEOUT", 0.05):
        await setup2()
    assert not entry2.runtime_data.last_read_successful
    assert poollab2.commands[-1] == command
    assert poollab2.commands.count(command) == 1
    assert poollab2.connections == 1
    await asyncio.sleep(0.1)  # The answer still comes.


async def test_time_grows_with_the_memory(setup2, entry2, poollab2, press) -> None:
    """A full memory gets more time, up to the maximum of the 2.0."""
    await setup2()
    poollab2.records = [record2(341, 7.0)] * 1024
    poollab2.delays[0x21] = 0.01
    poollab2.switch_on()
    with (
        patch(f"{DEVICE}.OPERATION_TIMEOUT", 0.3),
        patch(f"{DEVICE}.HALF_CELL_TIME", 0.1),
    ):
        await press("refresh_button")
        assert entry2.runtime_data.last_read_successful
        with patch(
            "custom_components.poollab_local.device2.MAX_OPERATION_TIMEOUT", 0.35
        ):
            await press("refresh_button")
    assert not entry2.runtime_data.last_read_successful


async def test_restart_with_device_off(
    hass: HomeAssistant, entry2, setup2, entity_registry, entity_id
) -> None:
    """The last values come back, a voltage shown in another unit too."""
    ids = {
        suffix: entity_registry.async_get_or_create(
            "sensor", DOMAIN, f"{ADDRESS}_{suffix}", config_entry=entry2
        ).entity_id
        for suffix in ("battery", "battery_voltage", "measure_341")
    }
    mock_restore_cache(
        hass,
        [
            State(ids["battery"], "65"),
            State(ids["battery_voltage"], "3900", {"unit_of_measurement": "mV"}),
            State(
                ids["measure_341"],
                "7.25",
                {"status": "ok", "measured_at": "2026-06-20T10:00:00+02:00"},
            ),
        ],
    )
    await setup2()
    assert hass.states.get(ids["battery"]).state == "65"
    assert hass.states.get(ids["battery_voltage"]).state == "3.9"
    ph = hass.states.get(ids["measure_341"])
    assert ph.state == "7.25"
    assert ph.attributes["measured_at"] == "2026-06-20T10:00:00+02:00"
    assert "measure_id" not in ph.attributes


@pytest.mark.parametrize("last", ["nan", "inf", "unknown", "unavailable"])
async def test_restore_of_no_voltage(
    hass: HomeAssistant, entry2, setup2, entity_registry, last: str
) -> None:
    """Something that is no number gives no value."""
    voltage = entity_registry.async_get_or_create(
        "sensor", DOMAIN, f"{ADDRESS}_battery_voltage", config_entry=entry2
    ).entity_id
    mock_restore_cache(hass, [State(voltage, last)])
    await setup2()
    assert hass.states.get(voltage).state == "unknown"


async def test_options(
    hass: HomeAssistant, entry2, setup2, poollab2, entity_id
) -> None:
    """The same options in mg/L; every test of a parameter follows its target."""
    poollab2.records = [record2(341, 7.25), record2(342, 7.25)]
    poollab2.switch_on()
    await setup2()
    result = await hass.config_entries.options.async_init(entry2.entry_id)
    schema = result["data_schema"].schema
    fields = {str(marker): marker.description["suggested_value"] for marker in schema}
    assert len(fields) == 14
    units = {
        str(marker): selector.config.get("unit_of_measurement")
        for marker, selector in schema.items()
    }
    assert units.pop("ph_min") is None
    assert units.pop("ph_max") is None
    assert set(units.values()) == {"mg/L"}
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**fields, "ph_min": 7.3}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    for suffix in ("measure_341", "measure_342"):
        ph = hass.states.get(entity_id("sensor", suffix))
        assert ph.attributes["ideal_low"] == 7.3
        assert ph.attributes["ideal_range_status"] == "low"


def old_entry(
    hass: HomeAssistant, title: str, address: str = ADDRESS
) -> MockConfigEntry:
    """Return an entry as version 3.0.1 made it, with all its entities."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=address, title=title, data={"address": address}
    )
    entry.add_to_hass(hass)
    for platform, suffix in BASE_ENTITIES:
        er.async_get(hass).async_get_or_create(
            platform, DOMAIN, f"{address}_{suffix}", config_entry=entry
        )
    return entry


async def start(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up an entry."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def conversions(caplog: pytest.LogCaptureFixture) -> int:
    """Count the log lines about a settled model, none of which has the address."""
    lines = [
        item.getMessage()
        for item in caplog.records
        if item.name == "custom_components.poollab_local"
        and item.levelno == logging.INFO
    ]
    assert not any(ADDRESS in line for line in lines)
    return len(lines)


@pytest.mark.parametrize("seen", [False, True])
async def test_entry_of_an_earlier_version(
    hass: HomeAssistant, poollab2, press, caplog, seen: bool
) -> None:
    """A 2.0 that 3.0.1 could not read starts to work; what it lacks is removed."""
    caplog.set_level(logging.INFO)
    entry = old_entry(hass, "My tester" if seen else "PoolLab2")
    entities = er.async_get(hass)
    battery = entities.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_battery")
    # Not seen in the result: an entity that is removed by mistake comes right back.
    changes = async_capture_events(hass, er.EVENT_ENTITY_REGISTRY_UPDATED)
    if seen:
        poollab2.switch_on()
    await start(hass, entry)
    if not seen:
        # Only the title tells it, and the user can have typed that.
        assert entry.data == {"address": ADDRESS}
        await press("refresh_button")
        assert entry.data == {"address": ADDRESS}
        assert registered(hass, entry) == BASE_ENTITIES | ENTITIES_2
        assert conversions(caplog) == 0
        poollab2.switch_on()
        # The service is enough, the read does not have to succeed.
        poollab2.status[0x03] = 4
        await press("refresh_button")
        assert not entry.runtime_data.last_read_successful
        poollab2.status.clear()
    assert entry.data == {"address": ADDRESS, "model": "2.0"}
    assert registered(hass, entry) == ENTITIES_2
    removed = [change for change in changes if change.data["action"] == "remove"]
    assert len(removed) == len(BASE_ENTITIES - ENTITIES_2) == 8
    await press("refresh_button")
    assert entry.runtime_data.last_read_successful
    assert hass.states.get(battery).state == "65"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert conversions(caplog) == 1


@pytest.mark.parametrize("seen_as", ["PoolLab", ADDRESS])
async def test_a_1_with_the_title_of_a_2(
    hass: HomeAssistant, poollab, press, caplog, monkeypatch, seen_as: str
) -> None:
    """A 1.0 that was never read and has a misleading title stays or becomes a 1.0."""
    caplog.set_level(logging.INFO)
    services = [SimpleNamespace(uuid=SERVICE_UUID, characteristics=[])]
    monkeypatch.setattr(FakeClient, "services", FakeServices(services), raising=False)
    entry = old_entry(hass, "PoolLab2 of the neighbours")
    changes = async_capture_events(hass, er.EVENT_ENTITY_REGISTRY_UPDATED)
    # Heard without a service. A name that is not known yet shows as the address.
    poollab.info = make_service_info(ADDRESS, name=seen_as, service_uuids=())
    await start(hass, entry)
    device = entry.runtime_data
    assert entry.data == {"address": ADDRESS}
    assert device.last_read_successful
    assert device.model_decided_by == (
        "advertisement" if seen_as == "PoolLab" else "service"
    )
    # Nothing but the usual read was sent.
    assert poollab.commands == [0x01, 0x0A]
    assert registered(hass, entry) == BASE_ENTITIES
    removed = [
        change.data["entity_id"]
        for change in changes
        if change.data["action"] == "remove"
    ]
    assert len(removed) == (0 if seen_as == "PoolLab" else 1)
    assert conversions(caplog) == len(removed)
    await press("refresh_button")
    assert entry.runtime_data is device
    assert device.last_read_successful


async def test_a_1_with_the_title_of_a_2_that_goes_off(
    hass: HomeAssistant, poollab, press, monkeypatch
) -> None:
    """Once its service was found, the title does not matter any more."""
    services = [SimpleNamespace(uuid=SERVICE_UUID, characteristics=[])]
    monkeypatch.setattr(FakeClient, "services", FakeServices(services), raising=False)
    entry = old_entry(hass, "PoolLab2")
    await start(hass, entry)
    assert entry.runtime_data.model_decided_by == "title"
    poollab.info = make_service_info(ADDRESS, name=ADDRESS, service_uuids=())
    with patch.object(hass.config_entries, "async_schedule_reload") as reload:
        await press("refresh_button")
    reload.assert_called_once_with(entry.entry_id)
    poollab.switch_off()
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry.runtime_data.model_decided_by == "service"
        assert registered(hass, entry) == BASE_ENTITIES


async def test_write_without_response(
    hass: HomeAssistant, entry2, setup2, poollab2
) -> None:
    """Commands are written in a way that the characteristic knows."""
    poollab2.characteristics[-1] = characteristic(MOSI, "write-without-response")
    poollab2.switch_on()
    await setup2()
    assert entry2.runtime_data.last_read_successful


async def test_recognised_at_a_reload(hass: HomeAssistant, poollab2) -> None:
    """A renamed 2.0 that is off at the start is recognised when it is on."""
    entry = old_entry(hass, "My tester")
    await start(hass, entry)
    assert "model" not in entry.data
    poollab2.switch_on()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.last_read_successful
    assert registered(hass, entry) == ENTITIES_2


@pytest.mark.parametrize("seen", [False, True])
@pytest.mark.parametrize("title", ["PoolLab", "My pool"])
async def test_a_1_with_the_address_of_the_maker(
    hass: HomeAssistant, poollab, title: str, seen: bool
) -> None:
    """A real PoolLab 1.0 has such an address. It must stay as it is."""
    entry = old_entry(hass, title, MAKER_ADDRESS)
    if seen:
        poollab.info = make_service_info(MAKER_ADDRESS)
    await start(hass, entry)
    assert entry.data == {"address": MAKER_ADDRESS}
    assert len(registered(hass, entry)) == len(BASE_ENTITIES)
    if seen:
        assert entry.runtime_data.last_read_successful
        assert poollab.commands == [0x01, 0x0A]


@pytest.mark.parametrize("was_read", [False, True])
async def test_a_1_that_is_called_poollab2(
    hass: HomeAssistant, poollab, was_read: bool
) -> None:
    """The name of a second 1.0 does not make it a 2.0."""
    entry = old_entry(hass, "PoolLab2")
    if was_read:
        dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, ADDRESS)},
            sw_version="80",
        )
    else:
        poollab.switch_on()
    await start(hass, entry)
    assert entry.data == {"address": ADDRESS}
    assert registered(hass, entry) == BASE_ENTITIES


async def test_battery_of_the_1_is_not_estimated(
    hass: HomeAssistant, setup, poollab, entity_id
) -> None:
    """The 1.0 reports a percentage, which is shown as it is."""
    poollab.battery = 63
    poollab.records = [record(1, 9, 7.25)]
    poollab.switch_on()
    await setup()
    assert hass.states.get(entity_id("sensor", "battery")).state == "63"


@pytest.mark.parametrize(
    "break_it",
    [
        lambda _: None,
        lambda d: setattr(d, "result_count", 2000),
        lambda d: d.signals.update({0x04: b"\x42\x01\x6c" + bytes(5)}),
        lambda d: d.trouble.update({0x21: ACCOUNT.encode()}),
        lambda d: d.trouble.update({0x04: ACCOUNT.encode()}),
        lambda d: d.status.update({0x21: 0x05}),
    ],
)
async def test_account_stays_private(
    hass: HomeAssistant, entry2, setup2, poollab2, press, caplog, break_it
) -> None:
    """The cloud account in the answer is nowhere: log, states, registries, storage."""
    caplog.set_level(logging.DEBUG)
    poollab2.records = [record2(341, 7.25)]
    poollab2.switch_on()
    await setup2()
    break_it(poollab2)
    await press("refresh_button")
    device = entry2.runtime_data
    (registry_device,) = dr.async_entries_for_config_entry(
        dr.async_get(hass), entry2.entry_id
    )
    everything = [
        *(entry.getMessage() for entry in caplog.records),
        caplog.text,
        *(repr(state.as_dict()) for state in hass.states.async_all()),
        repr(vars(device)),
        repr(entry2.as_dict()),
        repr(registry_device),
        repr(list(er.async_get(hass).entities.values())),
        repr(
            [
                stored.as_dict()
                for stored in restore_state.async_get(hass).async_get_stored_states()
            ]
        ),
    ]
    assert any("PoolLab" in text for text in everything)
    account = ACCOUNT.partition("@")[0]
    for text in everything:
        assert account not in text
        assert account.encode().hex() not in text
        assert "SERIAL0123" not in text
