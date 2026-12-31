"""Setup, reading and everything that can go wrong on the radio."""

import asyncio
from collections.abc import Callable
import json
import logging
from pathlib import Path
from unittest.mock import patch

from bleak.exc import BleakError
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.poollab_local.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from tests.fakes import ADDRESS, FakeClient, FakePoolLab, record, wall

READ = [0x01, 0x0A]
CLIENT = "custom_components.poollab_local.client"
DEVICE = "custom_components.poollab_local.device"
TEXTS = json.loads(
    Path("custom_components/poollab_local/strings.json").read_text("utf8")
)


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
    assert poollab.connections == 4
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
    # The operation, and the read of the new start.
    assert poollab.connections == 2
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
    assert poollab.connections == 1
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


@pytest.fixture
def choose(hass: HomeAssistant, entity_id) -> Callable:
    """Return a function that chooses a unit and returns the state after that."""

    async def run(option: str) -> State:
        select = entity_id("select", "unit_mode")
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": select, "option": option},
            blocking=True,
        )
        await hass.async_block_till_done()
        return hass.states.get(select)

    return run


async def test_unit(
    hass: HomeAssistant, setup, poollab, press, entity_id, choose, caplog
) -> None:
    """The device takes over a unit at a restart, which is up to the user."""
    await setup()
    poollab.switch_on()
    select = entity_id("select", "unit_mode")
    assert hass.states.get(select).state == "unknown"

    state = await choose("mg/L")
    assert poollab.frames[0] == bytes.fromhex("ab 0b 00 01 00 00 00")
    assert poollab.commands == [0x0B, *READ]
    assert poollab.connections == 1
    assert state.state == "ppm"
    assert state.attributes["unit_after_restart"] == "mg/L"

    # Not forgotten by a read that says nothing new.
    await press("refresh_button")
    poollab.trouble[0x0A] = BleakError("x")
    await press("refresh_button")
    poollab.trouble.clear()
    assert hass.states.get(select).attributes["unit_after_restart"] == "mg/L"

    await press("restart_button")
    await press("refresh_button")
    state = hass.states.get(select)
    assert state.state == "mg/L"
    assert "unit_after_restart" not in state.attributes
    assert not problems(caplog)


@pytest.mark.parametrize("read_fails", [False, True])
async def test_unit_changed_back(setup, poollab, choose, read_fails: bool) -> None:
    """Choosing the unit in use again leaves nothing to wait for."""
    await setup()
    poollab.switch_on()
    state = await choose("mg/L")
    assert state.attributes["unit_after_restart"] == "mg/L"
    if read_fails:
        poollab.trouble[0x01] = BleakError("x")
    state = await choose("ppm")
    assert poollab.chosen_unit == 0
    assert state.state == "ppm"
    assert "unit_after_restart" not in state.attributes


GATT_ERROR = "Bluetooth GATT Error handle=49 error=133"


@pytest.mark.parametrize("moment", ["connect", "notify"])
@pytest.mark.parametrize(
    ("suffix", "commands"),
    [
        ("refresh_button", READ),
        ("set_time_button", [0x02, *READ]),
        ("contrast_up", [0x08]),
        ("sleep_button", [0x04]),
        ("restart_button", [0x03]),
    ],
)
async def test_retry_before_a_command(
    setup, poollab, press, caplog, moment: str, suffix: str, commands: list[int]
) -> None:
    """A failure before anything was sent gets a second attempt."""
    await setup()
    poollab.switch_on()
    poollab.fail_once[moment] = BleakError(GATT_ERROR)
    await press(suffix)
    assert poollab.commands == commands
    assert not poollab.fail_once
    assert poollab.most_open_connections == 1
    assert poollab.open_connections == 0
    assert not problems(caplog)


async def test_retry_happens_once(setup, poollab, press) -> None:
    """Two attempts, not more."""
    await setup()
    poollab.switch_on()
    attempts = 0

    async def count() -> None:
        nonlocal attempts
        attempts += 1

    poollab.on_connect = count
    poollab.connect_error = BleakError(GATT_ERROR)
    with pytest.raises(HomeAssistantError) as error:
        await press("sleep_button")
    assert error.value.translation_key == "cannot_connect"
    assert attempts == 2


async def test_no_retry_when_the_device_is_gone(setup, poollab, press) -> None:
    """The first failure is the one to report."""
    await setup()
    poollab.switch_on()

    async def leave() -> None:
        poollab.switch_off()

    poollab.on_connect = leave
    poollab.fail_once["notify"] = BleakError(GATT_ERROR)
    with pytest.raises(HomeAssistantError) as error:
        await press("sleep_button")
    assert error.value.translation_key == "no_answer"
    assert poollab.connections == 1


async def test_no_retry_without_time(setup, poollab, press) -> None:
    """The limit is for both attempts together."""
    await setup()
    poollab.switch_on()
    poollab.fail_once["notify"] = BleakError(GATT_ERROR)
    with patch(f"{DEVICE}.RETRY_DELAY", 100), pytest.raises(HomeAssistantError):
        await press("sleep_button")
    assert poollab.connections == 1


@pytest.mark.parametrize("moment", [0x01, 0x05, ("answer", 0x01), ("answer", 0x05)])
async def test_retry_during_a_read(
    entry, setup, poollab, press, caplog, moment: int | tuple[str, int]
) -> None:
    """Reading twice does no harm, so a read starts again on a new connection."""
    await setup()
    poollab.switch_on()
    poollab.records = [record(1, 9, 7.25)]
    poollab.fail_once[moment] = BleakError(GATT_ERROR)
    await press("refresh_button")
    assert entry.runtime_data.last_read_successful
    failed = moment if isinstance(moment, int) else moment[1]
    before = [0x01] if failed == 0x01 else [0x01, 0x05]
    assert poollab.commands == [*before, 0x01, 0x05, 0x0A]
    assert poollab.connections == 2
    assert not problems(caplog)


@pytest.mark.parametrize("trouble", ["silent", b"\xab\x01"])
async def test_no_retry_after_a_bad_answer(
    entry, setup, poollab, press, trouble: str | bytes
) -> None:
    """A device that does not answer well is not a passing radio problem."""
    await setup()
    poollab.switch_on()
    poollab.trouble[0x01] = trouble
    with patch(f"{CLIENT}.COMMAND_TIMEOUT", 0.05):
        await press("refresh_button")
    assert not entry.runtime_data.last_read_successful
    assert poollab.commands == [0x01]


@pytest.mark.parametrize("at_answer", [False, True])
@pytest.mark.parametrize(
    ("suffix", "command"), [("set_time_button", 0x02), ("contrast_up", 0x08)]
)
async def test_action_is_never_sent_twice(
    setup, poollab, press, suffix: str, command: int, at_answer: bool
) -> None:
    """After an error at the write, the device may have done it already."""
    await setup()
    poollab.switch_on()
    poollab.fail_once[("answer", command) if at_answer else command] = BleakError("x")
    with pytest.raises(HomeAssistantError) as error:
        await press(suffix)
    assert error.value.translation_key == "no_answer"
    assert poollab.commands == [command]
    assert poollab.connections == 1


async def test_unit_is_never_sent_twice(setup, poollab, choose) -> None:
    """The same goes for the unit."""
    await setup()
    poollab.switch_on()
    poollab.fail_once[0x0B] = BleakError("x")
    with pytest.raises(HomeAssistantError):
        await choose("mg/L")
    assert poollab.commands == [0x0B]


async def test_retry_of_the_read_after_an_action(
    entry, setup, poollab, press, caplog
) -> None:
    """Only the read is done again, not the action."""
    await setup()
    poollab.switch_on()
    poollab.fail_once[0x01] = BleakError("Bluetooth GATT Error handle=45 error=133")
    await press("set_time_button")
    assert poollab.commands == [0x02, 0x01, *READ]
    assert poollab.connections == 2
    assert entry.runtime_data.last_read_successful
    assert not problems(caplog)


async def test_limit_during_the_read_after_an_action(
    setup, poollab, press, caplog
) -> None:
    """The action was carried out, so the press does not fail."""
    await setup()
    poollab.switch_on()
    poollab.trouble[0x01] = "silent"
    with patch(f"{DEVICE}.OPERATION_TIMEOUT", 0.1):
        await press("set_time_button")
    assert poollab.commands == [0x02, 0x01]
    (problem,) = problems(caplog)
    assert "Could not read" in problem.getMessage()


@pytest.mark.parametrize(
    ("moment", "result_code", "text"),
    [
        (0x02, 1, GATT_ERROR),
        (None, 2, "the device refused the command"),
        (None, 7, "unknown result code 7"),
    ],
)
async def test_failed_action_is_logged_once(
    setup, poollab, press, caplog, moment: int | None, result_code: int, text: str
) -> None:
    """The log has the technical detail that the user does not get."""
    await setup()
    poollab.switch_on()
    poollab.result_code = result_code
    if moment:
        poollab.fail_once[moment] = BleakError(GATT_ERROR)
    with pytest.raises(HomeAssistantError) as error:
        await press("set_time_button")
    (problem,) = problems(caplog)
    assert problem.levelno == logging.WARNING
    assert text in problem.getMessage()
    assert text not in str(error.value)


async def test_failed_connection_is_logged_once(setup, poollab, press, caplog) -> None:
    """Two failed attempts are one failure."""
    await setup()
    poollab.switch_on()
    poollab.connect_error = BleakError(GATT_ERROR)
    with pytest.raises(HomeAssistantError):
        await press("sleep_button")
    (problem,) = problems(caplog)
    assert GATT_ERROR in problem.getMessage()


async def test_message_for_the_user(
    hass: HomeAssistant, entity_id, setup, poollab, press, hass_ws_client
) -> None:
    """Every route gives the translated text; the technical one is for the log."""
    await setup()
    poollab.switch_on()
    poollab.connect_error = BleakError(GATT_ERROR)
    # Home Assistant leaves out the last full stop.
    expected = TEXTS["exceptions"]["cannot_connect"]["message"].rstrip(".")
    with pytest.raises(HomeAssistantError) as error:
        await press("sleep_button")
    assert str(error.value) == expected

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "call_service",
            "domain": "button",
            "service": "press",
            "service_data": {"entity_id": entity_id("button", "sleep_button")},
        }
    )
    answer = await client.receive_json()
    assert answer["error"]["message"] == expected
    assert answer["error"]["translation_key"] == "cannot_connect"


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
