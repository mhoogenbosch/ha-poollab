"""Setup, reading and everything that can go wrong on the radio."""

import asyncio
from collections.abc import Callable
import logging
from unittest.mock import patch

from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.poollab_local.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from tests.fakes import ADDRESS, FakeClient, FakePoolLab, record, wall

READ = [0x01, 0x0A]
CLIENT = "custom_components.poollab_local.client"
DEVICE = "custom_components.poollab_local.device"


def problems(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return what the integration logged at WARNING or higher."""
    return [
        entry
        for entry in caplog.records
        if entry.levelno >= logging.WARNING
        and entry.name != "asyncio"  # Remarks about a slow test machine.
        and ("poollab" in entry.name.lower() or "poollab" in entry.getMessage().lower())
        # Home Assistant says this about every custom integration.
        and "has not been tested by Home Assistant" not in entry.getMessage()
    ]


async def test_setup_with_device_off(
    hass: HomeAssistant, entry, setup, poollab, press, entity_id, caplog
) -> None:
    """The entry loads, nothing is logged and everything is available."""
    await setup()
    assert entry.state is ConfigEntryState.LOADED
    assert poollab.connections == 0
    assert not problems(caplog)
    states = hass.states.async_all()
    assert states
    assert not [state for state in states if state.state == "unavailable"]


async def test_startup_read(hass: HomeAssistant, setup, poollab, entity_id) -> None:
    """A device that is on is read at startup, and disconnected."""
    poollab.records = [record(i, 9, 7.2) for i in range(1, 10)]
    poollab.switch_on()
    await setup()
    assert poollab.commands == [0x01, 0x05, 0x05, 0x0A]
    assert poollab.open_connections == 0
    assert hass.states.get(entity_id("sensor", "measure_9")).state != "unknown"


async def test_setup_does_not_wait_for_the_read(
    hass: HomeAssistant, entry, poollab
) -> None:
    """A device that is slow to connect does not hold up the start."""
    release = asyncio.Event()
    poollab.on_connect = release.wait
    poollab.switch_on()
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.last_read_successful


async def test_device_registry(hass: HomeAssistant, entry, setup, poollab) -> None:
    """Model and firmware follow a read and survive a start with the device off."""
    poollab.oem_id = 14
    poollab.switch_on()
    await setup()

    def check() -> None:
        (device,) = dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        assert device.identifiers == {(DOMAIN, ADDRESS)}
        assert ("bluetooth", ADDRESS) in device.connections
        assert device.name == "PoolLab"
        assert device.manufacturer == "Water-i.d."
        assert device.model == "Steinbach"
        assert device.sw_version == "105"

    check()
    poollab.switch_off()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    check()


@pytest.mark.parametrize("oem_id", [0, 6, 99])
async def test_model_of_internal_versions(
    hass: HomeAssistant, entry, setup, poollab, oem_id: int
) -> None:
    """Unknown and internal versions are just a PoolLab."""
    poollab.oem_id = oem_id
    poollab.switch_on()
    await setup()
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.model == "PoolLab 1.0"


async def test_fetch_after_failed_reads(
    hass: HomeAssistant, entry, setup, poollab, press, entity_id, caplog
) -> None:
    """Pressing works again and again, with one warning per failure."""
    await setup()
    for count in (1, 2, 3):
        await press("refresh_button")
        assert len(problems(caplog)) == count
    assert "not seen by any Bluetooth adapter or proxy" in caplog.text
    assert all(entry.levelno == logging.WARNING for entry in problems(caplog))
    assert "Traceback" not in caplog.text
    assert hass.states.get(entity_id("button", "refresh_button")).state != "unavailable"

    poollab.switch_on()
    await press("refresh_button")
    assert entry.runtime_data.last_read_successful
    assert len(problems(caplog)) == 3


@pytest.mark.parametrize(
    ("break_it", "text"),
    [
        (
            lambda device: setattr(device, "connect_error", BleakError("no slot")),
            "seen, but connecting failed",
        ),
        (
            lambda device: device.trouble.update({0x01: "silent"}),
            "connected, but no valid answer",
        ),
        (
            lambda device: device.trouble.update({0x01: "drop"}),
            "connected, but no valid answer",
        ),
        (
            lambda device: device.trouble.update({0x01: BleakError("write")}),
            "connected, but no valid answer",
        ),
        (
            lambda device: device.trouble.update({0x01: b"\xab\x01"}),
            "connected, but no valid answer",
        ),
        (
            lambda device: device.trouble.update({0x05: bytes(250)}),
            "connected, but no valid answer",
        ),
        (
            lambda device: device.trouble.update({0x05: EOFError()}),
            "connected, but no valid answer",
        ),
    ],
)
async def test_failed_read_keeps_data(
    hass: HomeAssistant,
    entry,
    setup,
    poollab,
    press,
    entity_id,
    caplog,
    break_it: Callable[[FakePoolLab], None],
    text: str,
) -> None:
    """Every kind of failure: one warning, old data, no open connection."""
    poollab.records = [record(1, 9, 7.25)]
    poollab.switch_on()
    await setup()
    poollab.records = [record(1, 9, 7.25), record(2, 9, 8.0)]
    poollab.battery = 5
    break_it(poollab)
    with patch("custom_components.poollab_local.client.COMMAND_TIMEOUT", 0.05):
        await press("refresh_button")
    (problem,) = problems(caplog)
    assert problem.levelno == logging.WARNING
    assert not problem.exc_info
    assert text in problem.getMessage()
    assert hass.states.get(entity_id("sensor", "measure_9")).state == "7.25"
    assert hass.states.get(entity_id("sensor", "battery")).state == "87"
    assert not entry.runtime_data.last_read_successful
    assert poollab.open_connections == 0

    poollab.connect_error = None
    poollab.trouble.clear()
    await press("refresh_button")
    assert hass.states.get(entity_id("sensor", "measure_9")).state == "8.0"


@pytest.mark.parametrize("trouble", ["silent", BleakError("x"), b"", b"\xab\x09"])
async def test_unit_failure_does_not_fail_the_read(
    hass: HomeAssistant, entry, setup, poollab, press, entity_id, caplog, trouble
) -> None:
    """The rest of the read goes on, the unit is unknown."""
    poollab.records = [record(1, 9, 7.25)]
    poollab.switch_on()
    await setup()
    assert hass.states.get(entity_id("select", "unit_mode")).state == "ppm"
    poollab.trouble[0x0A] = trouble
    poollab.battery = 50
    with patch(f"{DEVICE}.UNIT_TIMEOUT", 0.05):
        await press("refresh_button")
    assert entry.runtime_data.last_read_successful
    assert hass.states.get(entity_id("sensor", "battery")).state == "50"
    assert hass.states.get(entity_id("select", "unit_mode")).state == "unknown"
    assert not problems(caplog)


@pytest.mark.parametrize(
    ("hang_in", "text"),
    [("connect", "connecting failed"), ("command", "no valid answer")],
)
async def test_operation_timeout(
    hass: HomeAssistant, entry, setup, poollab, press, caplog, hang_in: str, text: str
) -> None:
    """A whole operation has a limit too, and leaves nothing behind."""
    await setup()
    poollab.switch_on()
    if hang_in == "connect":
        poollab.on_connect = asyncio.Event().wait
    else:
        poollab.trouble[0x01] = "silent"
    with patch("custom_components.poollab_local.device.OPERATION_TIMEOUT", 0.05):
        await press("refresh_button")
    (problem,) = problems(caplog)
    assert text in problem.getMessage()
    assert poollab.open_connections == 0
    poollab.on_connect = None
    poollab.trouble.clear()
    await press("refresh_button")
    assert entry.runtime_data.last_read_successful


async def test_disconnect_after_cancellation(entry, setup, poollab) -> None:
    """A cancelled read closes its connection and frees the way for the next."""
    await setup()
    poollab.switch_on()
    poollab.trouble[0x01] = "silent"
    task = asyncio.create_task(entry.runtime_data.async_read())
    while not poollab.frames:  # noqa: ASYNC110
        await asyncio.sleep(0)
    assert poollab.open_connections == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert poollab.open_connections == 0
    poollab.trouble.clear()
    await entry.runtime_data.async_read()
    assert entry.runtime_data.last_read_successful


async def test_hanging_disconnect(entry, setup, poollab) -> None:
    """A disconnect that never ends does not block the next operation."""
    await setup()
    poollab.switch_on()

    async def never(_: object) -> None:
        await asyncio.Event().wait()

    with (
        patch("tests.fakes.FakeClient.disconnect", never),
        patch("custom_components.poollab_local.client.DISCONNECT_TIMEOUT", 0.05),
    ):
        await entry.runtime_data.async_read()
    assert entry.runtime_data.last_read_successful


async def test_simultaneous_presses(entry, setup, poollab, press) -> None:
    """Operations wait their turn, one connection at a time."""
    await setup()
    poollab.switch_on()
    await asyncio.gather(
        press("refresh_button"),
        press("contrast_up"),
        press("refresh_button"),
        press("set_time_button"),
    )
    assert poollab.connections == 5
    assert poollab.most_open_connections == 1
    assert poollab.contrast == 29


@pytest.mark.parametrize("suffix", ["refresh_button", "set_time_button"])
async def test_reload_during_operation(
    hass: HomeAssistant, entry, setup, poollab, press, suffix: str
) -> None:
    """Saving options during an operation does not open a second connection."""
    await setup()
    poollab.switch_on()
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait() -> None:
        started.set()
        await release.wait()

    poollab.on_connect = wait
    operation = asyncio.create_task(press(suffix))
    await started.wait()
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert poollab.connections == 0
    release.set()
    await operation
    await hass.async_block_till_done(wait_background_tasks=True)
    # The operation, the read after setting the clock, and the read of the new start.
    assert poollab.connections == (2 if suffix == "refresh_button" else 3)
    assert poollab.most_open_connections == 1
    assert entry.runtime_data.last_read_successful


async def test_remove_during_operation(
    hass: HomeAssistant, entry, setup, poollab, press
) -> None:
    """A read that outlives its entry ends quietly."""
    await setup()
    poollab.switch_on()
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait() -> None:
        started.set()
        await release.wait()

    poollab.on_connect = wait
    operation = asyncio.create_task(press("refresh_button"))
    await started.wait()
    await hass.config_entries.async_remove(entry.entry_id)
    # Added again while the old operation runs: still one connection at a time.
    again = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS})
    again.add_to_hass(hass)
    assert await hass.config_entries.async_setup(again.entry_id)
    release.set()
    await operation
    await hass.async_block_till_done(wait_background_tasks=True)
    assert again.runtime_data.last_read_successful
    assert poollab.connections == 2
    assert poollab.most_open_connections == 1
    assert poollab.open_connections == 0
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)


async def test_unload(hass: HomeAssistant, entry, setup) -> None:
    """The entry unloads."""
    await setup()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_set_clock(
    entry, setup, poollab, press, freezer: FrozenDateTimeFactory
) -> None:
    """The clock gets local time, as of the moment the command is sent."""
    await setup()
    poollab.switch_on()

    async def slow() -> None:
        poollab.on_connect = None
        freezer.tick(40)

    poollab.on_connect = slow
    await press("set_time_button")
    expected = wall("2026-07-01T12:00:40")
    assert poollab.frames[0] == b"\xab\x02\x00" + expected.to_bytes(4, "little")
    assert poollab.commands == [0x02, *READ]
    assert entry.runtime_data.clock_drift == 0


@pytest.mark.parametrize("suffix", ["set_time_button", "erase_memory"])
async def test_refused(
    hass: HomeAssistant, entity_registry, entity_id, setup, poollab, press, suffix
) -> None:
    """A refused command is an error for the user, without a read."""
    await setup()
    if suffix == "erase_memory":
        entity_registry.async_update_entity(
            entity_id("button", suffix), disabled_by=None
        )
        await hass.config_entries.async_reload(
            hass.config_entries.async_entries(DOMAIN)[0].entry_id
        )
        await hass.async_block_till_done()
    poollab.switch_on()
    poollab.result_code = 2
    with pytest.raises(HomeAssistantError) as error:
        await press(suffix)
    assert error.value.translation_key == "refused"
    assert len(poollab.frames) == 1
    assert poollab.open_connections == 0


@pytest.mark.parametrize(
    "suffix", ["set_time_button", "sleep_button", "restart_button", "contrast_up"]
)
async def test_buttons_raise_when_off(setup, press, suffix: str) -> None:
    """All buttons but fetch tell the user what is wrong."""
    await setup()
    with pytest.raises(HomeAssistantError) as error:
        await press(suffix)
    assert error.value.translation_domain == DOMAIN
    assert error.value.translation_key == "not_seen"


@pytest.mark.parametrize(
    ("suffix", "command"), [("sleep_button", 0x04), ("restart_button", 0x03)]
)
@pytest.mark.parametrize(
    "error", [None, BleakError("gone"), TimeoutError(), EOFError()]
)
async def test_sleep_and_restart(
    entry, setup, poollab, press, suffix: str, command: int, error
) -> None:
    """Losing the connection is success, whatever the platform makes of it."""
    await setup()
    poollab.switch_on()
    if error:
        poollab.trouble[command] = error
    await press(suffix)
    assert poollab.commands == [command]
    assert poollab.open_connections == 0


@pytest.mark.parametrize("suffix", ["sleep_button", "restart_button"])
async def test_sleep_and_restart_without_connection(
    setup, poollab, press, suffix: str
) -> None:
    """Failing to connect is not success."""
    await setup()
    poollab.switch_on()
    poollab.connect_error = BleakError("nope")
    with pytest.raises(HomeAssistantError) as error:
        await press(suffix)
    assert error.value.translation_key == "cannot_connect"


async def test_sleep_when_connection_is_lost_before(setup, poollab, press) -> None:
    """A connection that dies before the command was sent is not success either."""
    await setup()
    poollab.switch_on()

    async def start_notify(client, *_: object) -> None:
        client.drop()

    with (
        patch("tests.fakes.FakeClient.start_notify", start_notify),
        pytest.raises(HomeAssistantError) as error,
    ):
        await press("sleep_button")
    assert error.value.translation_key == "no_answer"


async def test_contrast(hass, entity_registry, entry, setup, poollab, press) -> None:
    """A step updates the level at once; at the limit nothing happens."""
    await setup()
    poollab.switch_on()
    poollab.contrast = 37
    await press("contrast_up")
    assert entry.runtime_data.contrast == 38
    await press("contrast_up")
    assert entry.runtime_data.contrast == 38
    await press("contrast_down")
    assert entry.runtime_data.contrast == 37
    assert poollab.commands == [0x08, 0x08, 0x09]


async def test_unit(hass: HomeAssistant, setup, poollab, entity_id) -> None:
    """The unit is set, checked and followed by a read."""
    await setup()
    poollab.switch_on()
    select = entity_id("select", "unit_mode")
    assert hass.states.get(select).state == "unknown"

    async def choose(option: str) -> None:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select, "option": option},
            blocking=True,
        )

    await choose("mg/L")
    assert poollab.frames[0] == bytes.fromhex("ab 0b 00 01 00 00 00")
    assert poollab.commands == [0x0B, 0x0A, *READ]
    assert hass.states.get(select).state == "mg/L"

    poollab.frames.clear()
    poollab.ignores_unit = True
    with pytest.raises(HomeAssistantError) as error:
        await choose("ppm")
    assert error.value.translation_key == "unit_not_changed"
    assert poollab.commands == [0x0B, 0x0A]
    assert hass.states.get(select).state == "mg/L"


async def test_action_succeeds_when_the_read_after_it_fails(
    setup, poollab, press, caplog
) -> None:
    """The clock was set, so the press did not fail."""
    await setup()
    poollab.switch_on()
    poollab.trouble[0x01] = BleakError("x")
    await press("set_time_button")
    assert len(problems(caplog)) == 1


@pytest.mark.parametrize("unit", [0, 1])
async def test_late_unit_answer(
    hass: HomeAssistant, entry, setup, poollab, press, unit: int
) -> None:
    """An answer after its timeout is not taken for that of another command."""
    await setup()
    poollab.unit = unit
    poollab.records = [record(i, 9, 7.0 + i / 100) for i in range(1, 13)]
    poollab.delays[0x0A] = 0.1
    poollab.switch_on()
    with patch(f"{DEVICE}.UNIT_TIMEOUT", 0.05):
        for _ in range(2):
            await press("refresh_button")
            assert entry.runtime_data.last_read_successful
            assert entry.runtime_data.unit is None
            assert set(entry.runtime_data.readings) == {9}
            assert entry.runtime_data.readings[9].value.measure_id == 12
    await asyncio.sleep(0.1)
    assert poollab.commands == [0x01, 0x05, 0x05, 0x0A] * 2


@pytest.mark.parametrize("command", [0x01, 0x05])
async def test_nothing_is_sent_after_a_timeout(
    entry, setup, poollab, press, command: int
) -> None:
    """After a timeout the connection is of no use any more."""
    await setup()
    poollab.records = [record(i, 9, 7.0) for i in range(1, 13)]
    poollab.delays[command] = 0.1
    poollab.switch_on()
    with patch(f"{CLIENT}.COMMAND_TIMEOUT", 0.05):
        await press("refresh_button")
    assert not entry.runtime_data.last_read_successful
    assert poollab.commands[-1] == command
    assert poollab.commands.count(command) == 1
    assert poollab.open_connections == 0
    await asyncio.sleep(0.1)  # The answer still comes.


async def test_time_grows_with_the_memory(entry, setup, poollab, press) -> None:
    """A full memory gets more time than an operation normally may take."""
    await setup()
    poollab.records = [record(i, 9, 7.0) for i in range(256)]
    poollab.delays[0x05] = 0.01
    poollab.switch_on()
    with (
        patch(f"{DEVICE}.OPERATION_TIMEOUT", 0.2),
        patch(f"{DEVICE}.HALF_CELL_TIME", 0.1),
    ):
        await press("refresh_button")
        assert entry.runtime_data.last_read_successful
        # But there is a maximum.
        with patch(f"{DEVICE}.MAX_OPERATION_TIMEOUT", 0.25):
            await press("refresh_button")
    assert not entry.runtime_data.last_read_successful


async def test_connecting_has_its_own_limit(setup, poollab, press, caplog) -> None:
    """A device that is gone does not hold the lock for the whole operation time."""
    await setup()
    poollab.switch_on()
    poollab.on_connect = asyncio.Event().wait
    with patch(f"{CLIENT}.CONNECT_TIMEOUT", 0.05):
        await press("refresh_button")
    (problem,) = problems(caplog)
    assert "connecting failed" in problem.getMessage()
    poollab.on_connect = None
    await press("refresh_button")
    assert poollab.connect_options["max_attempts"] == 2


async def test_clock_drift_is_taken_when_the_answer_arrives(
    entry, setup, poollab, press, freezer: FrozenDateTimeFactory
) -> None:
    """Reading the response over a slow proxy does not count as drift."""
    await setup()
    poollab.switch_on()
    original = FakeClient.read_gatt_char

    async def slow_read(self: FakeClient, uuid: str) -> bytearray:
        freezer.tick(9)
        return await original(self, uuid)

    with patch("tests.fakes.FakeClient.read_gatt_char", slow_read):
        await press("refresh_button")
    assert entry.runtime_data.clock_drift == 0


@pytest.mark.parametrize("read_fails", [False, True])
async def test_unknown_result_code(
    entry, setup, poollab, press, caplog, read_fails: bool
) -> None:
    """Nobody knows what happened, so read again and say just that."""
    await setup()
    poollab.switch_on()
    poollab.result_code = 7
    if read_fails:
        poollab.trouble[0x01] = BleakError("x")
    with pytest.raises(HomeAssistantError) as error:
        await press("set_time_button")
    assert error.value.translation_key == "unknown_result"
    assert error.value.translation_placeholders == {"code": "7"}
    assert "unknown result code 7" in caplog.text
    assert poollab.commands[:2] == [0x02, 0x01]
    assert entry.runtime_data.last_read_successful is not read_fails


async def test_unknown_result_code_of_contrast(entry, setup, poollab, press) -> None:
    """Only 0x02 means that the contrast is at its limit."""
    await setup()
    poollab.switch_on()
    poollab.trouble[0x08] = b"\xab\x07\x1c\x00"
    with pytest.raises(HomeAssistantError) as error:
        await press("contrast_up")
    assert error.value.translation_key == "unknown_result"
    assert entry.runtime_data.contrast is None


async def test_limit_during_the_unit_does_not_lose_the_results(
    entry, setup, poollab, press, caplog
) -> None:
    """When everything was read, too little time for the unit is no failure."""
    await setup()
    poollab.records = [record(1, 9, 7.25)]
    poollab.trouble[0x0A] = "silent"
    poollab.switch_on()
    with (
        patch(f"{DEVICE}.OPERATION_TIMEOUT", 0.2),
        patch(f"{DEVICE}.HALF_CELL_TIME", 0),
        patch(f"{DEVICE}.UNIT_TIMEOUT", 0.5),
    ):
        await press("refresh_button")
    assert entry.runtime_data.last_read_successful
    assert entry.runtime_data.readings[9].value.measure_id == 1
    assert entry.runtime_data.unit is None
    assert not problems(caplog)
    assert poollab.open_connections == 0


async def test_cancellation_during_the_unit(entry, setup, poollab) -> None:
    """A cancellation from outside is not taken for a missing unit."""
    await setup()
    poollab.trouble[0x0A] = "silent"
    poollab.switch_on()
    task = asyncio.create_task(entry.runtime_data.async_read())
    async with asyncio.timeout(5):
        while 0x0A not in poollab.commands:  # noqa: ASYNC110
            await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not entry.runtime_data.last_read_successful
    assert poollab.open_connections == 0
