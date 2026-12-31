"""The device clock holds local time dressed up as Unix time."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.poollab_local.device_time import (
    clock_drift,
    record_time,
    to_device_seconds,
)
from tests.fakes import wall

TZ = ZoneInfo("Europe/Amsterdam")
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def utc(text: str) -> datetime:
    """Return a moment in UTC."""
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.mark.parametrize(
    ("moment", "local"),
    [
        ("2026-01-15T11:00:00", "2026-01-15T12:00:00"),
        ("2026-07-15T10:00:00", "2026-07-15T12:00:00"),
        # Either side of the change to summer time.
        ("2026-03-29T00:59:59", "2026-03-29T01:59:59"),
        ("2026-03-29T01:00:00", "2026-03-29T03:00:00"),
        # The first 02:30 of the change to winter time.
        ("2026-10-25T00:30:00", "2026-10-25T02:30:00"),
    ],
)
def test_both_directions(moment: str, local: str) -> None:
    """Setting the clock and reading a time use the same conversion."""
    assert to_device_seconds(utc(moment), TZ) == wall(local)
    assert record_time(wall(local), TZ, NOW) == utc(moment)


def test_setting_in_second_occurrence() -> None:
    """The second 02:30 gives the same wall clock as the first."""
    assert to_device_seconds(utc("2026-10-25T01:30:00"), TZ) == wall(
        "2026-10-25T02:30:00"
    )


def test_time_that_does_not_exist() -> None:
    """A device still on winter time can store 02:30 on the day that hour is skipped."""
    assert record_time(wall("2026-03-29T02:30:00"), TZ, NOW) == utc(
        "2026-03-29T01:30:00"
    )


@pytest.mark.parametrize(
    ("local", "known"),
    [
        ("2014-12-31T23:59:59", False),
        ("2015-01-01T00:00:00", True),
        ("2027-12-02T13:00:00", True),
        ("2027-12-02T13:00:01", False),
    ],
)
def test_bounds(local: str, known: bool) -> None:
    """Before 2015 or more than 366 days ahead is garbage."""
    assert (record_time(wall(local), TZ, NOW) is not None) is known
    assert (clock_drift(wall(local), TZ, NOW) is not None) is known


@pytest.mark.parametrize("seconds", [0, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF])
def test_garbage(seconds: int) -> None:
    """Numbers datetime cannot hold do not raise."""
    assert record_time(seconds, TZ, NOW) is None
    assert clock_drift(seconds, TZ, NOW) is None


@pytest.mark.parametrize(
    ("now", "local", "drift"),
    [
        ("2026-07-01T10:00:00", "2026-07-01T12:00:05", 5),
        ("2026-07-01T10:00:00", "2026-07-01T11:00:00", -3600),
        # 02:30 in the first and in the second occurrence.
        ("2026-10-25T00:30:00", "2026-10-25T02:30:10", 10),
        ("2026-10-25T01:30:00", "2026-10-25T02:30:10", 10),
        # Not adjusted after a change of the clock.
        ("2026-10-25T01:00:00", "2026-10-25T03:00:00", 3600),
        # 02:30 does not exist that day; a clock still on winter time is read as right.
        ("2026-03-29T01:30:00", "2026-03-29T02:30:00", 0),
    ],
)
def test_clock_drift(now: str, local: str, drift: int) -> None:
    """Drift takes the occurrence nearest to now."""
    assert clock_drift(wall(local), TZ, utc(now)) == drift
