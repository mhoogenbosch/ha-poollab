"""All entities: what they show, and what they still show after a restart."""

from datetime import timedelta
import json
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.poollab_local.const import DOMAIN
from homeassistant.const import ATTR_RESTORED
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from tests.fakes import ADDRESS, FakePoolLab, record

COMPONENT = Path("custom_components/poollab_local")

BASE_ENTITIES = {
    ("button", "refresh_button"),
    ("button", "set_time_button"),
    ("button", "sleep_button"),
    ("button", "restart_button"),
    ("button", "contrast_up"),
    ("button", "contrast_down"),
    ("button", "erase_memory"),
    ("select", "unit_mode"),
    ("sensor", "battery"),
    ("sensor", "last_measurement"),
    ("sensor", "signal_strength"),
    ("sensor", "proxy"),
    ("sensor", "result_count"),
    ("sensor", "clock_drift"),
    ("sensor", "contrast"),
    ("sensor", "combined_chlorine"),
    ("binary_sensor", "reachable"),
    ("binary_sensor", "shock_needed"),
}


def registered(hass: HomeAssistant, entry: MockConfigEntry) -> set[tuple[str, str]]:
    """Return platform and unique ID suffix of all entities."""
    return {
        (entity.domain, entity.unique_id.removeprefix(f"{ADDRESS}_"))
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def test_entities(hass: HomeAssistant, entry, setup, entity_registry) -> None:
    """Exactly the entities from the specification, two of them disabled."""
    await setup()
    assert registered(hass, entry) == BASE_ENTITIES
    disabled = {
        entity.unique_id.removeprefix(f"{ADDRESS}_")
        for entity in entity_registry.entities.values()
        if entity.disabled_by and entity.platform == DOMAIN
    }
    assert disabled == {"erase_memory", "contrast"}


async def test_values(hass: HomeAssistant, setup, poollab, entity_id) -> None:
    """A read fills the sensors."""
    poollab.device_time += 7
    poollab.records = [
        record(1, 9, 7.25, "2026-07-01T09:00:00"),
        record(2, 9, 0.0, "2026-07-01T09:30:00", status=1),
    ]
    poollab.switch_on(rssi=-71)
    await setup()

    def state(suffix: str, platform: str = "sensor") -> State:
        found = hass.states.get(entity_id(platform, suffix))
        assert found
        return found

    assert state("battery").state == "87"
    assert state("clock_drift").state == "7"
    assert state("result_count").state == "2"
    assert state("result_count").attributes["maximum"] == 256
    assert state("result_count").attributes["memory_full"] is False
    assert state("last_measurement").state == "2026-07-01T07:30:00+00:00"
    assert state("signal_strength").state == "-71"
    assert state("signal_strength").attributes["received_via"] == "Pool proxy"
    assert state("proxy").state == "Pool proxy"
    assert state("proxy").attributes["in_range"] is True
    assert state("proxy").attributes["source_id"] == "AA:BB:CC:DD:EE:FF"
    assert state("reachable", "binary_sensor").state == "on"
    assert state("reachable", "binary_sensor").attributes["last_read_successful"]

    ph = state("measure_9")
    assert ph.state == "7.25"
    attributes = dict(ph.attributes)
    assert attributes.pop("friendly_name") == "PoolLab pH"
    assert attributes == {
        "state_class": "measurement",
        "device_class": "ph",
        "status": "ok",
        "measure_id": 1,
        "measured_at": "2026-07-01T09:00:00+02:00",
        "range_min": 6.5,
        "range_max": 8.4,
        "ideal_low": 7.0,
        "ideal_high": 7.4,
        "ideal_range_status": "ok",
        "skipped_reading": "under_range",
        "skipped_reading_at": "2026-07-01T09:30:00+02:00",
    }


async def test_measurement_variants(
    hass: HomeAssistant, setup, poollab, entity_id, entity_registry
) -> None:
    """Over range, only skipped, unknown type and unknown time."""
    poollab.records = [
        record(1, 8, 0.0, status=2),
        record(2, 6, 0.0, status=1),
        record(3, 77, 1.234567, time=0),
        record(4, 22, 1.5),
    ]
    poollab.switch_on()
    await setup()
    clamped = hass.states.get(entity_id("sensor", "measure_8"))
    assert clamped.state == "6.0"
    assert clamped.attributes["status"] == "over_range"
    assert clamped.attributes["value_is_minimum"] is True
    assert clamped.attributes["ideal_range_status"] == "high"
    assert clamped.attributes["unit_of_measurement"] == "ppm"

    skipped = hass.states.get(entity_id("sensor", "measure_6"))
    assert skipped.state == "unknown"
    assert skipped.attributes["skipped_reading"] == "under_range"
    assert "status" not in skipped.attributes

    unknown = hass.states.get(entity_id("sensor", "measure_77"))
    assert float(unknown.state) == pytest.approx(1.234567)
    assert unknown.attributes["friendly_name"] == "PoolLab Unknown type 77"
    assert "measured_at" not in unknown.attributes
    assert "range_min" not in unknown.attributes
    precision = entity_registry.async_get(unknown.entity_id).options["sensor"]
    assert precision["suggested_display_precision"] == 2

    copper = hass.states.get(entity_id("sensor", "measure_22"))
    assert "ideal_low" not in copper.attributes
    assert "value_is_minimum" not in copper.attributes


async def test_erase_memory(
    hass: HomeAssistant, entry, setup, poollab, press, entity_id, entity_registry
) -> None:
    """Erasing keeps the last values, and IDs that start over are no problem."""
    poollab.records = [record(500, 9, 7.25)]
    await setup()
    entity_registry.async_update_entity(
        entity_id("button", "erase_memory"), disabled_by=None
    )
    poollab.switch_on()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    poollab.frames.clear()
    await press("erase_memory")
    assert poollab.commands == [0x06, 0x01, 0x0A]
    sensor = entity_id("sensor", "measure_9")
    assert hass.states.get(sensor).state == "7.25"
    assert hass.states.get(sensor).attributes["measure_id"] == 500
    assert hass.states.get(entity_id("sensor", "result_count")).state == "0"
    assert (
        hass.states.get(entity_id("sensor", "last_measurement")).state
        == "2026-07-01T08:00:00+00:00"
    )

    poollab.records = [record(1, 9, 7.5)]
    await press("refresh_button")
    assert hass.states.get(sensor).state == "7.5"
    assert hass.states.get(sensor).attributes["measure_id"] == 1


async def test_memory_full(hass: HomeAssistant, setup, poollab, entity_id) -> None:
    """All 256 results are fetched."""
    poollab.records = [record(65400 + i & 0xFFFF, 9, i / 100) for i in range(256)]
    poollab.switch_on()
    await setup()
    assert poollab.commands.count(0x05) == 32
    count = hass.states.get(entity_id("sensor", "result_count"))
    assert count.attributes["memory_full"] is True
    assert (
        hass.states.get(entity_id("sensor", "measure_9")).attributes["measure_id"]
        == (65400 + 255) & 0xFFFF
    )


async def test_chlorine(hass: HomeAssistant, setup, poollab, press, entity_id) -> None:
    """Combined chlorine and shock advice, also after a failed read."""
    await setup()
    combined = entity_id("sensor", "combined_chlorine")
    shock = entity_id("binary_sensor", "shock_needed")
    assert hass.states.get(combined).state == "unknown"
    assert hass.states.get(combined).attributes["reason_unavailable"]
    assert hass.states.get(shock).state == "unknown"
    assert hass.states.get(shock).attributes["advice"].startswith("cannot tell")

    poollab.switch_on()
    poollab.records = [
        record(1, 8, 1.0, "2026-07-01T10:00:00"),
        record(2, 1, 1.9, "2026-07-01T10:01:00"),
    ]
    await press("refresh_button")
    poollab.switch_off()
    await press("refresh_button")
    state = hass.states.get(combined)
    assert state.state == "0.9"
    assert state.attributes["free_chlorine"] == 1.0
    assert state.attributes["total_chlorine"] == 1.9
    assert state.attributes["ideal_high"] == 0.5
    assert state.attributes["ideal_range_status"] == "high"
    assert state.attributes["measured_at"] == "2026-07-01T10:01:00+02:00"
    assert "reason_unavailable" not in state.attributes
    state = hass.states.get(shock)
    assert state.state == "on"
    assert state.attributes["combined_chlorine"] == 0.9
    assert state.attributes["free_chlorine"] == 1.0
    assert state.attributes["threshold"] == 0.5
    assert state.attributes["advice"].startswith("shock the pool")

    poollab.switch_on()
    poollab.records.append(record(3, 1, 1.2, "2026-07-01T10:02:00"))
    await press("refresh_button")
    assert hass.states.get(shock).state == "off"
    assert hass.states.get(combined).attributes["ideal_range_status"] == "ok"


async def test_reception(hass: HomeAssistant, setup, poollab, entity_id) -> None:
    """Reception is followed every 30 seconds, without a connection."""
    await setup()
    reachable = entity_id("binary_sensor", "reachable")
    signal = entity_id("sensor", "signal_strength")
    proxy = entity_id("sensor", "proxy")
    assert hass.states.get(reachable).state == "off"
    assert hass.states.get(reachable).attributes["last_read_successful"] is False
    assert hass.states.get(signal).state == "unknown"
    assert hass.states.get(proxy).state == "unknown"

    async def wait() -> None:
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
        await hass.async_block_till_done()

    poollab.switch_on(rssi=-55)
    await wait()
    assert hass.states.get(reachable).state == "on"
    assert hass.states.get(reachable).attributes["rssi"] == -55
    assert hass.states.get(reachable).attributes["received_via"] == "Pool proxy"
    assert hass.states.get(signal).state == "-55"
    assert hass.states.get(proxy).state == "Pool proxy"

    poollab.switch_off()
    await wait()
    assert hass.states.get(reachable).state == "off"
    assert "rssi" not in hass.states.get(reachable).attributes
    assert hass.states.get(signal).state == "unknown"
    assert hass.states.get(proxy).state == "Pool proxy"
    assert hass.states.get(proxy).attributes["in_range"] is False
    assert "rssi" not in hass.states.get(proxy).attributes
    assert poollab.connections == 0


async def test_upgrade(
    hass: HomeAssistant, entry, setup, poollab, press, entity_registry
) -> None:
    """An older installation keeps its entity IDs and last values, device off."""

    def existing(platform: str, suffix: str, object_id: str) -> str:
        return entity_registry.async_get_or_create(
            platform,
            DOMAIN,
            f"{ADDRESS}_{suffix}",
            suggested_object_id=object_id,
            config_entry=entry,
        ).entity_id

    for platform, suffix in BASE_ENTITIES:
        existing(platform, suffix, f"old_{suffix}")
    chlorine = existing("sensor", "measure_8", "pool_chlorine")
    alkalinity = existing("sensor", "measure_10", "pool_alkalinity")
    unknown = existing("sensor", "measure_77", "pool_mystery")
    before = registered(hass, entry)
    mock_restore_cache(
        hass,
        [
            State("sensor.old_battery", "64"),
            State("sensor.old_last_measurement", "2026-06-20T08:00:00+00:00"),
            State("sensor.old_result_count", "256", {"maximum": 256}),
            State("sensor.old_clock_drift", "12"),
            State("sensor.old_combined_chlorine", "0.9"),
            State("binary_sensor.old_shock_needed", "on"),
            State(
                chlorine,
                "6.0",
                {
                    "status": "over_range",
                    "measure_id": 41,
                    "measured_at": "2026-06-20T10:00:00+02:00",
                    "value_is_minimum": True,
                    "range_max": 99,
                    "ideal_low": 99,
                },
            ),
            State(
                alkalinity,
                "unknown",
                {
                    "skipped_reading": "under_range",
                    "skipped_reading_at": "2026-06-20T10:05:00+02:00",
                },
            ),
            State(unknown, "unavailable", {ATTR_RESTORED: True}),
        ],
    )
    hass.config_entries.async_update_entry(
        entry, options={"targets": {"free_chlorine": [0.5, 1.5]}}
    )
    await setup()

    assert registered(hass, entry) == before
    assert hass.states.get("sensor.old_battery").state == "64"
    assert (
        hass.states.get("sensor.old_last_measurement").state
        == "2026-06-20T08:00:00+00:00"
    )
    count = hass.states.get("sensor.old_result_count")
    assert count.state == "256"
    assert count.attributes["memory_full"] is True
    for not_restored in (
        "sensor.old_clock_drift",
        "sensor.old_combined_chlorine",
        "binary_sensor.old_shock_needed",
        unknown,
    ):
        assert hass.states.get(not_restored).state == "unknown"

    state = hass.states.get(chlorine)
    assert state.state == "6.0"
    assert state.attributes["status"] == "over_range"
    assert state.attributes["measure_id"] == 41
    assert state.attributes["measured_at"] == "2026-06-20T10:00:00+02:00"
    assert state.attributes["value_is_minimum"] is True
    assert state.attributes["range_max"] == 6.0
    assert state.attributes["ideal_low"] == 0.5
    state = hass.states.get(alkalinity)
    assert state.state == "unknown"
    assert state.attributes["skipped_reading"] == "under_range"
    assert state.attributes["skipped_reading_at"] == "2026-06-20T10:05:00+02:00"

    # The first read replaces what is there, a type that was only skipped keeps its value.
    poollab.switch_on()
    poollab.records = [
        record(1, 8, 0.0, "2026-07-01T10:00:00", status=1),
        record(2, 10, 100.0, "2026-07-01T10:05:00"),
    ]
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.old_refresh_button"}, blocking=True
    )
    state = hass.states.get(chlorine)
    assert state.state == "6.0"
    assert state.attributes["skipped_reading"] == "under_range"
    state = hass.states.get(alkalinity)
    assert state.state == "100.0"
    assert "skipped_reading" not in state.attributes
    assert registered(hass, entry) == before


async def test_restart_with_device_off(
    hass: HomeAssistant, entry, setup, poollab: FakePoolLab, entity_id
) -> None:
    """What was read before is there after a reload."""
    poollab.records = [record(1, 9, 7.25), record(2, 9, 0.0, status=1)]
    poollab.switch_on()
    await setup()
    sensor = entity_id("sensor", "measure_9")
    before = hass.states.get(sensor)
    poollab.switch_off()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    after = hass.states.get(sensor)
    assert after.state == before.state
    assert after.attributes == before.attributes
    assert hass.states.get(entity_id("sensor", "battery")).state == "87"


async def test_time_zone_of_home_assistant(
    hass: HomeAssistant, setup, poollab, entity_id
) -> None:
    """Times follow the time zone set in Home Assistant."""
    await hass.config.async_set_time_zone("America/New_York")
    poollab.device_time -= 6 * 3600
    poollab.records = [record(1, 9, 7.25, "2026-07-01T05:00:00")]
    poollab.switch_on()
    await setup()
    assert hass.states.get(entity_id("sensor", "clock_drift")).state == "0"
    measured = hass.states.get(entity_id("sensor", "measure_9")).attributes
    assert measured["measured_at"] == "2026-07-01T05:00:00-04:00"
    assert dt_util.parse_datetime(measured["measured_at"])


def test_translations() -> None:
    """Every language has the same keys, and every entity an icon."""

    def load(name: str) -> dict:
        return json.loads((COMPONENT / name).read_text(encoding="utf-8"))

    def keys(tree: object, path: str = "") -> set[str]:
        if not isinstance(tree, dict):
            return {path}
        return {key for k, v in tree.items() for key in keys(v, f"{path}/{k}")}

    strings = load("strings.json")
    assert load("translations/en.json") == strings
    assert keys(load("translations/nl.json")) == keys(strings)
    icons = load("icons.json")["entity"]
    for platform, entities in strings["entity"].items():
        assert icons[platform].keys() == entities.keys()
    assert strings["entity"]["sensor"]["measure_8"]["name"] == "Free chlorine"


async def test_every_known_type_has_a_name(
    hass: HomeAssistant, setup, poollab, entity_id
) -> None:
    """All types get a translated name and the pH ones no unit."""
    poollab.records = [
        record(index, type_id, 1.0)
        for index, type_id in enumerate([*range(1, 4), *range(5, 50)])
    ]
    poollab.switch_on()
    await setup()
    names = set()
    for type_id in (*range(1, 4), *range(5, 50)):
        state = hass.states.get(entity_id("sensor", f"measure_{type_id}"))
        name = state.attributes["friendly_name"]
        names.add(name)
        assert ("unit_of_measurement" not in state.attributes) == (
            state.attributes.get("device_class") == "ph"
        )
        assert name.startswith("PoolLab pH") == (
            state.attributes.get("device_class") == "ph"
        )
    assert len(names) == 48


async def test_failed_chlorine_test_after_a_pair(
    hass: HomeAssistant, setup, poollab, entity_id
) -> None:
    """The old pair says nothing after a newer test without a value."""
    poollab.records = [
        record(1, 8, 1.0, "2026-07-01T10:00:00"),
        record(2, 1, 1.9, "2026-07-01T10:01:00"),
        record(3, 8, 0.0, "2026-07-01T10:05:00", status=1),
    ]
    poollab.switch_on()
    await setup()
    reason = "the latest free chlorine measurement gave no usable value"
    combined = hass.states.get(entity_id("sensor", "combined_chlorine"))
    assert combined.state == "unknown"
    assert combined.attributes["reason_unavailable"] == reason
    shock = hass.states.get(entity_id("binary_sensor", "shock_needed"))
    assert shock.state == "unknown"
    assert shock.attributes["advice"] == f"cannot tell - {reason}"


async def test_clamped_below_the_target(
    hass: HomeAssistant, setup, poollab, entity_id
) -> None:
    """200 or more ppm hardness can be anything against a target of 200 to 400."""
    poollab.records = [record(1, 35, 0.0, status=2)]
    poollab.switch_on()
    await setup()
    state = hass.states.get(entity_id("sensor", "measure_35"))
    assert float(state.state) == 200
    assert state.attributes["value_is_minimum"] is True
    assert "ideal_range_status" not in state.attributes


@pytest.mark.parametrize("last", ["under_range", "nan", "inf", "", "unavailable"])
async def test_restore_of_something_that_is_no_number(
    hass: HomeAssistant, entry, setup, entity_registry, caplog, last: str
) -> None:
    """There is no value then, but the skipped reading does come back."""

    def existing(suffix: str) -> str:
        return entity_registry.async_get_or_create(
            "sensor", DOMAIN, f"{ADDRESS}_{suffix}", config_entry=entry
        ).entity_id

    ph, battery = existing("measure_9"), existing("battery")
    skipped = {
        "status": "ok",
        "skipped_reading": "under_range",
        "skipped_reading_at": "2026-06-20T10:05:00+02:00",
    }
    mock_restore_cache(hass, [State(ph, last, skipped), State(battery, last)])
    await setup()
    state = hass.states.get(ph)
    assert state.state == "unknown"
    assert "status" not in state.attributes
    assert state.attributes["skipped_reading"] == "under_range"
    assert state.attributes["skipped_reading_at"] == "2026-06-20T10:05:00+02:00"
    assert hass.states.get(battery).state == "unknown"


async def test_session_data(
    hass: HomeAssistant, entry, setup, poollab, entity_id
) -> None:
    """Data of the session outlives a reload, but not the removal of the entry."""
    poollab.records = [record(1, 8, 1.0), record(2, 1, 1.9)]
    poollab.switch_on()
    await setup()
    poollab.switch_off()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id("sensor", "combined_chlorine")).state == "0.9"
    assert hass.states.get(entity_id("binary_sensor", "shock_needed")).state == "on"
    assert hass.states.get(entity_id("sensor", "proxy")).state == "Pool proxy"
    assert hass.states.get(entity_id("sensor", "clock_drift")).state == "0"
    assert hass.states.get(entity_id("select", "unit_mode")).state == "ppm"

    await hass.config_entries.async_remove(entry.entry_id)
    again = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS})
    again.add_to_hass(hass)
    assert await hass.config_entries.async_setup(again.entry_id)
    await hass.async_block_till_done()
    for platform, suffix in (
        ("sensor", "combined_chlorine"),
        ("sensor", "proxy"),
        ("binary_sensor", "shock_needed"),
    ):
        assert hass.states.get(entity_id(platform, suffix)).state == "unknown"
