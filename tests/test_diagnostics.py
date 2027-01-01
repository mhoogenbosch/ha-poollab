"""The diagnostics download: complete enough to help, without personal data."""

import asyncio
from http import HTTPStatus
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from bleak.exc import BleakError
import pytest

from custom_components.poollab_local.diagnostics import (
    async_get_config_entry_diagnostics,
)
from homeassistant.components.bluetooth import BaseHaRemoteScanner, HaScanner
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from tests.fakes import ADDRESS, record
from tests.fakes2 import ACCOUNT, MISO_CMD, MISO_SIG, MOSI, SERVICE, record2
from tests.test_poollab2 import old_entry, start

CLIENT2 = "custom_components.poollab_local.client2"
SCANNER = "homeassistant.components.bluetooth.async_scanner_by_source"
SECRETS = (
    ACCOUNT,
    ACCOUNT.partition("@")[0],
    "SERIAL0123456789",
    ADDRESS,
    ADDRESS.replace(":", ""),
    "AA:BB:CC:DD:EE:FF",
    "Pool proxy",
    "My tester",
    "Amsterdam",
)


async def download(hass: HomeAssistant, entry) -> dict[str, Any]:
    """Return the diagnostics, after a check that they can be shared."""
    result = await async_get_config_entry_diagnostics(hass, entry)
    # Strict: no NaN and nothing that needs the help of Home Assistant.
    text = json.dumps(result, allow_nan=False)
    for secret in SECRETS:
        # Pieces as well, because a record could hold a part of it.
        for start_at in range(0, max(1, len(secret) - 7), 4):
            piece = secret[start_at : start_at + 8]
            assert piece.lower() not in text.lower()
            assert piece.encode().hex() not in text
    assert entry.entry_id not in text
    return result


async def test_before_any_read(hass: HomeAssistant, entry2, setup2, poollab2) -> None:
    """There is little to tell, and no connection is made for it."""
    await setup2()
    poollab2.switch_on()
    assert await download(hass, entry2) == {
        "integration_version": "3.1.0b1",
        "model": "2.0",
        "model_decided_by": "stored",
        "last_read": {"at": None, "successful": False},
        "last_failure": None,
        "last_successful_read": None,
        "attempts": [],
    }
    assert poollab2.connections == 0


async def test_success(hass: HomeAssistant, entry2, setup2, poollab2, freezer) -> None:
    """Everything that answers the open questions of the specification."""
    poollab2.firmware = 222
    poollab2.records = [
        record2(341, 7.25, "2026-07-01T08:00:00"),
        record2(325, 1_000_000.0, "2026-07-01T07:00:00", status=1),
        record2(321, float("nan"), 0),
    ]
    poollab2.switch_on()
    await setup2()
    result = await download(hass, entry2)
    assert result["last_read"] == {
        "at": "2026-07-01T10:00:00+00:00",
        "successful": True,
    }
    assert result["last_failure"] is None
    assert result["last_successful_read"] == {
        "firmware": "222",
        "stored_results": 3,
        "battery_percentage": 65,
        "clock_drift_seconds": 0,
    }
    (attempt,) = result["attempts"]
    steps = attempt.pop("seconds_per_step")
    assert list(steps) == [
        "connect",
        "notifications",
        "battery",
        "quick_info",
        "measurements",
    ]
    assert all(isinstance(seconds, float) for seconds in steps.values())
    assert attempt == {
        "started_at": "2026-07-01T10:00:00+00:00",
        "received_via": None,
        "mtu": None,
        "failed_step": None,
        "exception": None,
        "services": ["generic", SERVICE],
        "characteristics": [
            {"uuid": MISO_CMD, "properties": ["read", "write"]},
            {"uuid": MISO_SIG, "properties": ["read", "notify"]},
            {"uuid": MOSI, "properties": ["write", "write-without-response"]},
        ],
        "write_characteristic": MOSI,
        "answers": [
            {
                "command": "GET_BATTERY_VOLTAGE",
                "notification_length": 8,
                "type": "41",
                "status": "01",
                "length": None,
            },
            {
                "command": "GET_QUICK_INFO",
                "notification_length": 8,
                "type": "42",
                "status": "01",
                "length": 128,
                "received": 508,
            },
            {
                "command": "GET_MEASUREMENTS",
                "notification_length": 8,
                "type": "42",
                "status": "01",
                "length": 72,
                "received": 508,
            },
        ],
        "battery_millivolts": 3900,
        "device_info": {
            "bytes_0_to_9": {
                "hex": "de0001094d0000000000",
                "firmware": 222,
                "hardware": 1,
                "oem_id": 9,
                "database": 77,
                "nvm": 0,
            },
            "bytes_108_to_127": {
                "hex": "0300"
                + poollab2.device_time.to_bytes(8, "little").hex()
                + "ff" * 10,
                "result_count": 3,
                "seconds": poollab2.device_time,
                "time": "2026-07-01T10:00:00+00:00",
                "auto_dim": 65535,
                "auto_off": 65535,
                "sources": 65535,
            },
            "home_assistant_utc": "2026-07-01T10:00:00+00:00",
            "home_assistant_utc_offset_minutes": 120,
        },
        "results": {
            "read": 3,
            "withheld": 0,
            "newest": [
                {
                    "position": 0,
                    "hex": poollab2.records[0].hex(),
                    "source_id": 3,
                    "status": 0,
                    "parameter_id": 341,
                    "seconds": 1782892800,
                    "value": 7.25,
                    "time": "2026-07-01T08:00:00+00:00",
                },
                {
                    "position": 1,
                    "hex": poollab2.records[1].hex(),
                    "source_id": 3,
                    "status": 1,
                    "parameter_id": 325,
                    "seconds": 1782889200,
                    "value": 1000000.0,
                    "time": "2026-07-01T07:00:00+00:00",
                },
                {
                    "position": 2,
                    "hex": poollab2.records[2].hex(),
                    "source_id": 3,
                    "status": 0,
                    "parameter_id": 321,
                    "seconds": 0,
                    "value": "nan",
                    "time": None,
                },
            ],
        },
    }


async def test_utc_offset_of_zero(
    hass: HomeAssistant, entry2, setup2, poollab2
) -> None:
    """A house on UTC has an offset too."""
    await hass.config.async_set_time_zone("UTC")
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["device_info"]["home_assistant_utc_offset_minutes"] == 0


async def test_newest_results(hass: HomeAssistant, entry2, setup2, poollab2) -> None:
    """At most 40, with their place in the whole memory."""
    poollab2.records = [record2(341, 7.0, 1_780_000_000 + i) for i in range(100)]
    poollab2.records[5] = record2(341, 7.0, 1_780_000_999)
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["results"]["read"] == 100
    positions = [item["position"] for item in attempt["results"]["newest"]]
    assert positions == [5, *range(99, 60, -1)]


@pytest.mark.parametrize(
    ("break_it", "step", "code", "exception", "reason", "answers"),
    [
        (
            lambda d: setattr(d, "connect_error", BleakError(f"{ADDRESS} gone")),
            "connect",
            "cannot_connect",
            "BleakError",
            None,
            0,
        ),
        (
            lambda d: setattr(d, "service_uuid", "other"),
            "notifications",
            "no_answer",
            "ReportedError",
            "does not have the service",
            0,
        ),
        (
            lambda d: d.status.update({0x03: 4}),
            "battery",
            "no_answer",
            "ReportedError",
            "battery is too low",
            1,
        ),
        (
            lambda d: d.trouble.update({0x04: "silent"}),
            "quick_info",
            "no_answer",
            "TimeoutError",
            None,
            1,
        ),
        (
            lambda d: setattr(d, "result_count", 2000),
            "quick_info",
            "no_answer",
            "ProtocolError",
            "impossible number of results: 2000",
            2,
        ),
        (
            lambda d: d.trouble.update({0x21: BleakError(f"{ADDRESS} gone")}),
            "measurements",
            "no_answer",
            "BleakError",
            None,
            2,
        ),
    ],
)
async def test_failure(
    hass: HomeAssistant,
    entry2,
    setup2,
    poollab2,
    press,
    break_it,
    step: str,
    code: str,
    exception: str,
    reason: str | None,
    answers: int,
) -> None:
    """What was collected before the failure is there, and no text of others."""
    await setup2()
    poollab2.records = [record2(341, 7.25)]
    poollab2.switch_on()
    break_it(poollab2)
    with patch(f"{CLIENT2}.COMMAND_TIMEOUT", 0.05):
        await press("refresh_button")
    result = await download(hass, entry2)
    assert result["last_read"]["successful"] is False
    failure = result["last_failure"]
    assert failure["at"] == result["last_read"]["at"] == "2026-07-01T10:00:00+00:00"
    assert (failure["code"], failure["step"]) == (code, step)
    assert failure["exception"] == exception
    assert (reason or "") in (failure["reason"] or "")
    assert bool(reason) == bool(failure["reason"])
    assert len(result["attempts"]) == poollab2.connections or step == "connect"
    attempt = result["attempts"][-1]
    assert attempt["failed_step"] == step
    assert list(attempt["seconds_per_step"])[-1] == step
    assert len(attempt["answers"]) == answers
    assert attempt["battery_millivolts"] == (
        3900 if answers > 1 or step == "quick_info" else None
    )
    assert (attempt["device_info"] is None) == (answers < 2)


async def test_attempts(hass: HomeAssistant, entry2, setup2, poollab2, press) -> None:
    """Both attempts of the last read are there, and nothing of an earlier read."""
    await setup2()
    poollab2.records = [record2(341, 7.25)] * 21
    poollab2.fail_once[("answer", 0x21)] = BleakError("radio")
    poollab2.switch_on()
    await press("refresh_button")
    result = await download(hass, entry2)
    assert result["last_read"]["successful"] is True
    assert [item["failed_step"] for item in result["attempts"]] == [
        "measurements",
        None,
    ]
    assert [item["results"]["read"] for item in result["attempts"]] == [0, 21]

    poollab2.switch_off()
    await press("refresh_button")
    result = await download(hass, entry2)
    assert result["attempts"] == []
    assert result["last_failure"] == {
        "at": "2026-07-01T10:00:00+00:00",
        "code": "not_seen",
        "step": None,
        "exception": None,
        "reason": None,
    }

    # After a read that works, the failure stays known.
    poollab2.switch_on()
    await press("refresh_button")
    result = await download(hass, entry2)
    assert len(result["attempts"]) == 1
    assert result["last_failure"]["code"] == "not_seen"


@pytest.mark.parametrize(
    ("scanner", "via", "mtu"),
    [
        (Mock(spec=BaseHaRemoteScanner), "proxy", 247),
        (Mock(spec=HaScanner), "local adapter", None),
        (SimpleNamespace(name="Pool proxy"), None, None),
        (None, None, None),
    ],
)
async def test_receiver(
    hass: HomeAssistant, entry2, setup2, poollab2, scanner, via, mtu
) -> None:
    """Only the kind of receiver is told, never its name."""
    if scanner:
        scanner.name = "Pool proxy"
    poollab2.switch_on()
    with patch(SCANNER, lambda *_: scanner):
        await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert (attempt["received_via"], attempt["mtu"]) == (via, mtu)


def shifted(data: bytes, by: int) -> bytes:
    """Return the device info as if the layout were different."""
    return (bytes(by) + data)[:128] if by >= 0 else data[-by:] + bytes(-by)


@pytest.mark.parametrize("by", [*range(-12, 13), 20, 40, 50, 60])
async def test_another_layout(
    hass: HomeAssistant, entry2, setup2, poollab2, by: int
) -> None:
    """If the documentation is wrong about the layout, both parts are left out."""
    original = poollab2.quick_info
    poollab2.quick_info = lambda: shifted(original(), by)
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    info = attempt["device_info"]
    assert ("withheld" in info) == (by != 0)
    assert ("bytes_0_to_9" in info) == ("bytes_108_to_127" in info) == (by == 0)
    assert info["home_assistant_utc"] == "2026-07-01T10:00:00+00:00"


def changed(data: bytes, offset: int, new: bytes) -> bytes:
    """Return the device info with something else in one place."""
    return data[:offset] + new + data[offset + len(new) :]


@pytest.mark.parametrize(
    ("offset", "new"),
    [
        (0, b"SERIAL0"),
        (10, b"\x00"),
        (25, b"\x00"),
        (25, b"\xe9"),
        (27, b"private"),
        (37, b"private"),
        (108, b"private"),
        (121, b"private"),
    ],
)
async def test_text_in_the_wrong_place(
    hass: HomeAssistant, entry2, setup2, poollab2, offset: int, new: bytes
) -> None:
    """The serial number has to be where it belongs, and no text around it."""
    poollab2.trouble[0x04] = changed(poollab2.quick_info(), offset, new)
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["device_info"] == {
        "withheld": "the layout of the answer is not as documented",
        "home_assistant_utc": "2026-07-01T10:00:00+00:00",
        "home_assistant_utc_offset_minutes": 120,
    }


@pytest.mark.parametrize(("length", "is_shown"), [(0, False), (30, True), (112, True)])
async def test_short_device_info(
    hass: HomeAssistant, entry2, setup2, poollab2, length: int, is_shown: bool
) -> None:
    """An answer that is too short is shown as far as it goes."""
    data = poollab2.quick_info()[:length]
    poollab2.quick_info = lambda: data
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["answers"][-1]["length"] == length
    info = attempt["device_info"]
    assert ("withheld" in info) != is_shown
    if is_shown:
        assert info["bytes_0_to_9"]["firmware"] == 7
        assert info["bytes_108_to_127"] == {"hex": data[108:].hex()}


async def test_out_of_time(hass: HomeAssistant, entry2, setup2, poollab2) -> None:
    """The limit for the whole read shows as such, not as a cancellation."""
    poollab2.trouble[0x04] = "silent"
    poollab2.switch_on()
    with patch("custom_components.poollab_local.device.OPERATION_TIMEOUT", 0.1):
        await setup2()
    result = await download(hass, entry2)
    assert result["last_failure"]["exception"] == "TimeoutError"
    (attempt,) = result["attempts"]
    assert attempt["failed_step"] == "quick_info"
    assert attempt["exception"] == "TimeoutError"


async def test_cancelled(hass: HomeAssistant, entry2, setup2, poollab2) -> None:
    """A read that is really cancelled stays a cancellation."""
    await setup2()
    poollab2.trouble[0x04] = "silent"
    poollab2.switch_on()
    task = hass.async_create_task(entry2.runtime_data.async_read())
    await asyncio.sleep(0.05)
    assert poollab2.commands == [0x03, 0x04]
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["exception"] == "CancelledError"


async def test_old_answer_instead_of_results(
    hass: HomeAssistant, entry2, setup2, poollab2
) -> None:
    """The device info can still be in the memory when the results are read."""
    poollab2.records = [record2(341, 7.25)] * 5
    poollab2.trouble[0x21] = poollab2.quick_info()
    poollab2.switch_on()
    await setup2()
    (attempt,) = (await download(hass, entry2))["attempts"]
    assert attempt["results"] == {"read": 0, "withheld": 5, "newest": []}


@pytest.mark.parametrize(
    ("title", "seen", "word"),
    [
        ("PoolLab2", False, "title"),
        ("My tester", True, "advertisement"),
        ("PoolLab2", True, "advertisement"),
    ],
)
async def test_model_decision(
    hass: HomeAssistant, poollab2, title: str, seen: bool, word: str
) -> None:
    """The file tells how an entry of 3.0.1 was recognised, as long as it is known."""
    entry = old_entry(hass, title)
    if seen:
        poollab2.switch_on()
    await start(hass, entry)
    for _ in range(2):
        result = await download(hass, entry)
        assert (result["model"], result["model_decided_by"]) == ("2.0", word)
        assert ("model" in entry.data) == seen
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


async def test_poollab_1(hass: HomeAssistant, entry, setup, poollab, press) -> None:
    """The 1.0 has a small one."""
    poollab.records = [record(1, 9, 7.25)]
    poollab.switch_on()
    await setup()
    expected = {
        "integration_version": "3.1.0b1",
        "model": "1.0",
        "model_decided_by": "advertisement",
        "last_read": {"at": "2026-07-01T10:00:00+00:00", "successful": True},
        "last_failure": None,
        "last_successful_read": {
            "firmware": "105",
            "stored_results": 1,
            "battery_percentage": 87,
            "clock_drift_seconds": 0,
        },
    }
    assert await download(hass, entry) == expected
    poollab.trouble[0x01] = b"\xab"
    await press("refresh_button")
    result = await download(hass, entry)
    assert result["last_failure"] == {
        "at": "2026-07-01T10:00:00+00:00",
        "code": "no_answer",
        "step": None,
        "exception": "ProtocolError",
        "reason": "response of 1 bytes is too short",
    }
    assert result["last_successful_read"] == expected["last_successful_read"]


async def test_poollab_1_off(hass: HomeAssistant, entry, setup) -> None:
    """Without a read and without an advertisement it is a 1.0 by default."""
    await setup()
    result = await download(hass, entry)
    assert (result["model"], result["model_decided_by"]) == ("1.0", "default")
    assert result["last_successful_read"] is None


async def test_real_download(
    hass: HomeAssistant, entry2, setup2, poollab2, hass_client
) -> None:
    """Home Assistant offers the file and can write it."""
    assert await async_setup_component(hass, "diagnostics", {})
    poollab2.records = [record2(341, 7.25)]
    poollab2.switch_on()
    await setup2()
    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry2.entry_id}")
    assert response.status == HTTPStatus.OK
    text = await response.text()
    assert json.loads(text)["data"] == await download(hass, entry2)
    for secret in (ACCOUNT, "SERIAL0123", ADDRESS, "Pool proxy", entry2.title):
        assert secret not in text
