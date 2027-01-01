"""Frames, answers, choice of values and the battery of the PoolLab 2.0."""

from datetime import UTC, datetime, timedelta
import math

import pytest

from custom_components.poollab_local.catalog2 import (
    CHLORINE_PAIRS,
    DEFAULT_TARGETS_2,
    PARAMETERS,
    battery_percentage,
    is_plausible_voltage,
)
from custom_components.poollab_local.protocol import ProtocolError, ReportedError
from custom_components.poollab_local.protocol2 import (
    Command,
    Record,
    build_frame,
    measurement_requests,
    measurements_parameters,
    parse_measurements,
    parse_quick_info,
    parse_signal,
    parse_voltage,
)
from custom_components.poollab_local.readings import (
    CombinedChlorine,
    Measured,
    Reading,
    Skipped,
    combined_chlorine,
)
from custom_components.poollab_local.readings2 import last_measurement, readings_by_type
from tests.fakes2 import ACCOUNT, FakePoolLab2, record2, utc

NOW = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
TEN = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)


def rec(
    value: float, minute: int | None = 0, status: int = 0, parameter_id: int = 321
) -> Record:
    """Build a record at 10:00 UTC plus some minutes, or without a usable time."""
    seconds = 0 if minute is None else utc("2026-07-01T10:00:00") + minute * 60
    return Record(status, parameter_id, seconds, value)


def read(*records: Record) -> Reading:
    """Return the reading of the one parameter in the records."""
    (reading,) = readings_by_type(list(records), NOW).values()
    return reading


def test_only_reading_commands_exist() -> None:
    """Nothing that changes the device can be sent."""
    assert set(Command) == {0x03, 0x04, 0x21}


def test_frames() -> None:
    """A command is its code and the parameters, little-endian."""
    assert build_frame(Command.GET_BATTERY_VOLTAGE) == b"\x03"
    assert build_frame(Command.GET_QUICK_INFO) == b"\x04"
    second = measurements_parameters(*measurement_requests(21)[1])
    assert build_frame(Command.GET_MEASUREMENTS, second) == bytes.fromhex(
        "21 e0010000 18000000"
    )


@pytest.mark.parametrize(
    ("count", "number", "last"),
    [
        (0, 0, None),
        (1, 1, (0, 24)),
        (20, 1, (0, 480)),
        (21, 2, (480, 24)),
        (1024, 52, (24480, 96)),
    ],
)
def test_requests(count: int, number: int, last: tuple[int, int] | None) -> None:
    """Exactly the stored results are asked for, 20 at a time."""
    requests = measurement_requests(count)
    assert len(requests) == number
    assert (requests[-1] if requests else None) == last
    assert sum(size for _, size in requests) == count * 24


def test_signal() -> None:
    """Data of up to 6 bytes, or a length; more than 8 bytes is fine."""
    voltage = bytes.fromhex("41 01 3c0f0000 0000")
    data = parse_signal(Command.GET_BATTERY_VOLTAGE, voltage.ljust(16, b"\x00"))
    assert data == bytes.fromhex("3c0f00000000")
    assert parse_voltage(data) == 3900
    length = bytes.fromhex("42 01 e001 00000000")
    assert parse_signal(Command.GET_MEASUREMENTS, length) == 480


@pytest.mark.parametrize(
    "signal",
    [
        "",
        "41 01 3c0f0000 00",  # Too short
        "40 01 000000000000",  # SIMPLE
        "41 01 800000000000",  # EXTENDED instead of READMISO
        "43 01 800000000000",
        "42 01 fd0100000000",  # 509 bytes
    ],
)
def test_bad_signal(signal: str) -> None:
    """Anything else than the answer to the command is an error."""
    with pytest.raises(ProtocolError):
        parse_signal(Command.GET_QUICK_INFO, bytes.fromhex(signal))


@pytest.mark.parametrize("answer_type", [0x40, 0x41, 0x42])
@pytest.mark.parametrize(
    ("status", "text"),
    [
        (0x02, "does not know the command"),
        (0x03, "did not authorize"),
        (0x04, "battery is too low"),
        (0x05, "rejected the parameters"),
        (0x06, "read-only"),
        (0x40, "busy with an upgrade"),
        (0x41, "not in upgrade mode"),
        (0x42, "upgrade failed"),
        (0x00, "unknown status 0x00"),
        (0x99, "unknown status 0x99"),
    ],
)
def test_status(answer_type: int, status: int, text: str) -> None:
    """Every error is named, whatever type it comes with."""
    with pytest.raises(ReportedError, match=text):
        parse_signal(
            Command.GET_BATTERY_VOLTAGE, bytes([answer_type, status, *[0] * 6])
        )


def test_quick_info() -> None:
    """The fields sit where page 16 draws them, and the account is not among them."""
    device = FakePoolLab2()
    device.result_count = 0x0203
    device.firmware = 0x0104
    info = parse_quick_info(device.quick_info())
    assert info == (0x0104, 1, 0x0203, utc("2026-07-01T10:00:00"))
    assert ACCOUNT not in repr(info)


@pytest.mark.parametrize("count", [1025, 0xFFFF])
def test_impossible_quick_info(count: int) -> None:
    """Too many results or too few bytes; the error holds no account data."""
    device = FakePoolLab2()
    device.result_count = count
    with pytest.raises(ProtocolError, match=str(count)) as error:
        parse_quick_info(device.quick_info())
    assert "someone" not in repr(error.value)
    with pytest.raises(ProtocolError, match="127 bytes") as error:
        parse_quick_info(device.quick_info()[:127])
    assert "someone" not in repr(error.value)


def test_measurements() -> None:
    """The fields sit where page 42 puts them; unusable records are left out."""
    good = bytes.fromhex(
        "05 01 4101 aaaaaaaa 8877665544332211 0000c03f bbbbbbbb"  # 321 = 0x0141
    )
    data = b"".join(
        [
            bytes(24),
            record2(0, 1.0),
            record2(321, math.nan),
            record2(321, -math.inf),
            good,
        ]
    )
    asked = len(data)
    assert parse_measurements(data, asked) == [(1, 321, 0x1122334455667788, 1.5)]
    for wrong in (data[:-1], data[:-24], data + bytes(24)):
        with pytest.raises(ProtocolError):
            parse_measurements(wrong, asked)


def test_newest_by_time() -> None:
    """The time decides, then the place in the memory; an unknown time is oldest."""
    assert read(rec(1.0, 5), rec(2.0, 0)).value == Measured(
        1.0, None, TEN + timedelta(minutes=5)
    )
    assert read(rec(1.0), rec(2.0)).value == Measured(2.0, None, TEN)
    assert read(rec(1.0), rec(2.0, None)).value == Measured(1.0, None, TEN)
    assert read(rec(1.0, None), rec(2.0, None)).value == Measured(2.0, None, None)


@pytest.mark.parametrize(
    ("seconds", "known"),
    [
        (0, False),
        (utc("2014-12-31T23:59:59"), False),
        (utc("2015-01-01T00:00:00"), True),
        (utc("2027-07-02T12:00:00"), True),
        (utc("2027-07-02T12:00:01"), False),
        (2**64 - 1, False),
    ],
)
def test_garbage_times(seconds: int, known: bool) -> None:
    """Before 2015 or more than 366 days ahead is unknown, and never an error."""
    record = Record(0, 321, seconds, 1.0)
    assert (last_measurement([record], NOW) is not None) is known
    value = read(record).value
    assert value
    assert (value.measured_at is not None) is known


def test_last_measurement() -> None:
    """The newest known time of all, results outside the range too."""
    records = [rec(1.0, 3), rec(0.0, 9, status=1, parameter_id=341), rec(1.0, None)]
    assert last_measurement(records, NOW) == TEN + timedelta(minutes=9)
    assert last_measurement([], NOW) is None


@pytest.mark.parametrize(
    ("value", "status", "parameter_id", "expected"),
    [
        (1.0, 0, 321, "ok"),
        (7.0, 0, 321, "ok"),
        (1_000_000.0, 0, 321, "over"),
        (1_000_000.0, 1, 321, "over"),
        (1_000_000.0, 9, 321, "over"),
        (-1_000_000.0, 0, 321, "under_range"),
        (-1_000_000.0, 1, 321, "under_range"),
        (6.5, 1, 321, "over"),
        (-0.5, 1, 321, "under_range"),
        (6.0, 1, 341, "under_range"),
        (9.0, 1, 341, "over"),
        (3.0, 1, 321, "unknown"),
        (3.0, 1, 999, "unknown"),
        (3.0, 2, 321, "unknown"),
        (7.0, 2, 321, "unknown"),
        (1_000_000.0, 1, 999, "over_range"),
        (3.0, 0, 999, "ok"),
    ],
)
def test_outside_the_range(
    value: float, status: int, parameter_id: int, expected: str
) -> None:
    """Over range gives the top of the range as a minimum, the rest is skipped."""
    reading = read(rec(value, 0, status, parameter_id))
    if expected == "ok":
        assert reading == Reading(Measured(value, None, TEN))
    elif expected == "over":
        top = PARAMETERS[parameter_id].range_max
        assert reading == Reading(Measured(top, None, TEN, is_minimum=True))
    else:
        assert reading == Reading(None, Skipped(expected, TEN))


def test_skipped_only_when_newer() -> None:
    """A skipped reading is shown until there is a newer value."""
    later = TEN + timedelta(minutes=5)
    assert read(rec(-1.0, 5, 1), rec(2.0)) == Reading(
        Measured(2.0, None, TEN), Skipped("under_range", later)
    )
    assert read(rec(2.0, 5), rec(-1.0, 0, 1)) == Reading(Measured(2.0, None, later))


def pair(
    free: float, total: float, minute: int = 0, *, liquid: bool = False
) -> list[Record]:
    """Build free and total chlorine of one test."""
    free_id, total_id = CHLORINE_PAIRS[liquid]
    return [rec(free, minute, 0, free_id), rec(total, minute + 1, 0, total_id)]


def combine(records: list[Record]) -> CombinedChlorine | str:
    """Work out combined chlorine."""
    return combined_chlorine(readings_by_type(records, NOW), CHLORINE_PAIRS)


NO_FREE = "free chlorine has not been measured"
NO_TOTAL = "total chlorine has not been measured"
FAILED_FREE = "the latest free chlorine measurement gave no usable value"
FAILED_TOTAL = "the latest total chlorine measurement gave no usable value"
TABLETS, LIQUID = pair(1.0, 1.9), pair(1.0, 1.2, 10, liquid=True)


@pytest.mark.parametrize(
    ("records", "expected"),
    [
        (TABLETS, 0.9),
        (LIQUID, 0.2),
        (TABLETS + LIQUID, 0.2),
        (LIQUID + TABLETS, 0.2),  # The time decides, not the place in the memory.
        (pair(1.0, 1.9, 20) + LIQUID, 0.9),
        # A newer test that failed or is not complete: never the older pair.
        ([*TABLETS, rec(-1.0, 30, 1, 322)], FAILED_FREE),
        ([*TABLETS, rec(-1.0, 30, 1, 326)], FAILED_TOTAL),
        ([*TABLETS, *LIQUID, rec(-1.0, 30, 1, 326)], FAILED_TOTAL),
        ([*TABLETS, rec(1.0, 30, 0, 326)], NO_FREE),
        ([*LIQUID, rec(1.0, 30, 0, 321)], NO_TOTAL),
        ([*TABLETS, *LIQUID, rec(1.0, 30, 0, 321)], "more than 15 minutes apart"),
        # At equal times the one further in the memory.
        ([*TABLETS, rec(1.0, 1, 0, 322)], NO_TOTAL),
        ([rec(1.0, 1, 0, 322), *TABLETS], 0.9),
        # A record without a known time is the oldest.
        ([*TABLETS, rec(1.0, None, 0, 322)], 0.9),
        # Free chlorine of the chloramine test plays no part.
        ([*TABLETS, rec(1.0, 30, 0, 351)], 0.9),
        ([rec(1.0, 0, 0, 351), rec(1.9, 1, 0, 325)], NO_FREE),
        # Half of one test and half of the other is no pair.
        ([rec(1.0, 0, 0, 321), rec(1.9, 1, 0, 326)], NO_FREE),
    ],
)
def test_chlorine_of_the_newest_test(
    records: list[Record], expected: float | str
) -> None:
    """Only the test that was done last counts, like on the 1.0."""
    combined = combine(records)
    if isinstance(expected, str):
        assert isinstance(combined, str)
        assert expected in combined
    else:
        assert isinstance(combined, CombinedChlorine)
        assert combined.value == expected


def test_reason_of_the_newest_test() -> None:
    """Without a pair the reason is about the test that was done last."""
    free_only, total_only = rec(1.0, 0, 0, 321), rec(1.0, 5, 0, 326)
    no_free = "free chlorine has not been measured"
    no_total = "total chlorine has not been measured"
    assert combine([]) == no_free
    assert combine([free_only]) == no_total
    assert combine([free_only, total_only]) == no_free
    assert combine([rec(1.0, 9, 0, 321), total_only]) == no_total
    assert combine([rec(1.0, None, 0, 326)]) == no_free
    assert combine([rec(1.0, None, 0, 322)]) == no_total
    failed = rec(-1.0, 30, 1, 322)
    assert combine([free_only, failed]) == (
        "the latest free chlorine measurement gave no usable value"
    )


def test_parameters() -> None:
    """All 41 of the maker's list; those with a target are in the specification."""
    assert len(PARAMETERS) == 41
    assert PARAMETERS[346] == (0.7, 12, 1, False)
    assert PARAMETERS[349] == (0.1, 2.5, 2, False)
    assert {i for i, parameter in PARAMETERS.items() if parameter.is_ph} == {341, 342}
    assert {i: target.key for i, target in DEFAULT_TARGETS_2.items()} == {
        321: "free_chlorine",
        322: "free_chlorine",
        351: "free_chlorine",
        325: "total_chlorine",
        326: "total_chlorine",
        316: "bromine",
        317: "bromine",
        341: "ph",
        342: "ph",
        313: "alkalinity",
        290: "alkalinity",
        333: "cyanuric_acid",
        318: "hardness",
    }


@pytest.mark.parametrize(
    ("millivolts", "percentage"),
    [
        # The points of the curve.
        (3550, 0),
        (3700, 15),
        (3800, 45),
        (3900, 65),
        (4000, 80),
        (4100, 90),
        (4200, 100),
        # Between them, rounded to 5: 17.4, 17.7, 30, 53, 97 and 98.
        (3708, 15),
        (3709, 20),
        (3750, 30),
        (3840, 55),
        (4170, 95),
        (4180, 100),
        # Exactly halfway goes up: 2.5 and 12.5.
        (3575, 5),
        (3675, 15),
        # Outside the curve.
        (2500, 0),
        (3549, 0),
        (4201, 100),
        (4600, 100),
        (5000, 100),
    ],
)
def test_battery_percentage(millivolts: int, percentage: int) -> None:
    """Linear between the points, clamped, in steps of 5."""
    assert battery_percentage(millivolts) == percentage


def test_plausible_voltage() -> None:
    """Both limits are still plausible."""
    voltages = (0, 2499, 2500, 5000, 5001, 2**32 - 1)
    assert [is_plausible_voltage(voltage) for voltage in voltages] == [
        False,
        False,
        True,
        True,
        False,
        False,
    ]
