"""From stored records to the values shown, without any Home Assistant code."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, tzinfo

from .catalog import CHLORINE_PAIRS, MEASURE_TYPES
from .const import PARTS_PER_MILLION
from .device_time import record_time
from .protocol import Record

STATUS_OK = "ok"
STATUS_UNDER_RANGE = "under_range"
STATUS_OVER_RANGE = "over_range"
STATUS_UNKNOWN = "unknown"

_STATUSES = {0: STATUS_OK, 1: STATUS_UNDER_RANGE, 2: STATUS_OVER_RANGE}

COMBINED_CHLORINE_LIMIT = 0.5
_ID_COUNT = 1 << 16
_MAX_PAIR_GAP = timedelta(minutes=15)


@dataclass(frozen=True)
class Measured:
    """A usable value."""

    value: float
    measure_id: int | None
    measured_at: datetime | None
    # The result was over range: the real value is this or more.
    is_minimum: bool = False


@dataclass(frozen=True)
class Skipped:
    """A result that holds no usable value."""

    reason: str
    measured_at: datetime | None


@dataclass(frozen=True)
class Reading:
    """What is known about one measurement type."""

    value: Measured | None = None
    # Only set when it is newer than the value.
    skipped: Skipped | None = None

    def updated_with(self, newer: Reading) -> Reading:
        """Return the reading of a later read, keeping our value if that has none."""
        if newer.value is None:
            return replace(newer, value=self.value)
        return newer


@dataclass(frozen=True)
class CombinedChlorine:
    """Combined chlorine and the pair it was worked out from."""

    value: float
    free: float
    total: float
    measured_at: datetime


def _is_newer(a: Record, b: Record) -> bool:
    """Compare result IDs, which wrap at 16 bits. Only valid within one read."""
    return (a.result_id - b.result_id) % _ID_COUNT < _ID_COUNT / 2


def _newest(records: Iterable[Record]) -> Record | None:
    """Return the newest record."""
    newest = None
    for record in records:
        if newest is None or _is_newer(record, newest):
            newest = record
    return newest


def _is_usable(record: Record) -> bool:
    """Tell whether a record gives a value, exact or clamped."""
    status = _STATUSES.get(record.status)
    return status == STATUS_OK or (
        status == STATUS_OVER_RANGE and record.type_id in MEASURE_TYPES
    )


def _reading(records: list[Record], tz: tzinfo, now: datetime) -> Reading:
    """Choose the value and the skipped reading from the records of one type."""
    usable = _newest(record for record in records if _is_usable(record))
    skipped = _newest(record for record in records if not _is_usable(record))
    value = None
    if usable:
        over_range = _STATUSES[usable.status] == STATUS_OVER_RANGE
        value = Measured(
            # The device reports 0.0 when over range, so that number means nothing.
            MEASURE_TYPES[usable.type_id].range_max if over_range else usable.value,
            usable.result_id,
            record_time(usable.device_seconds, tz, now),
            is_minimum=over_range,
        )
    if skipped is None or (usable and not _is_newer(skipped, usable)):
        return Reading(value)
    return Reading(
        value,
        Skipped(
            _STATUSES.get(skipped.status, STATUS_UNKNOWN),
            record_time(skipped.device_seconds, tz, now),
        ),
    )


def readings_by_type(
    records: list[Record], tz: tzinfo, now: datetime
) -> dict[int, Reading]:
    """Work out the reading of every type in one read."""
    by_type: dict[int, list[Record]] = {}
    for record in records:
        by_type.setdefault(record.type_id, []).append(record)
    return {type_id: _reading(same, tz, now) for type_id, same in by_type.items()}


def last_measurement(
    records: list[Record], tz: tzinfo, now: datetime
) -> datetime | None:
    """Return the time of the newest record that has a known time."""
    newest = _newest(
        record
        for record in records
        if record_time(record.device_seconds, tz, now) is not None
    )
    return newest and record_time(newest.device_seconds, tz, now)


def measured_range_status(
    measured: Measured, low: float, high: float, decimals: int
) -> str | None:
    """Compare a measurement with a target range; None when it cannot be told.

    Of a result over range only the minimum is known. That is too high when the minimum
    already is, and otherwise it can be anything from there.
    """
    status = range_status(measured.value, low, high, decimals)
    return None if measured.is_minimum and status != "high" else status


def range_status(value: float, low: float, high: float, decimals: int) -> str:
    """Compare a value with a target range; the bounds are fine.

    The device sends 32-bit floats: 7.4 arrives as 7.4000001. Without rounding to the
    resolution of the test that would count as above 7.4.
    """
    rounded = round(value, decimals)
    if rounded < low:
        return "low"
    if rounded > high:
        return "high"
    return "ok"


def combined_chlorine(
    readings: Mapping[int, Reading],
    pairs: tuple[tuple[int, int], ...] = CHLORINE_PAIRS,
) -> CombinedChlorine | str:
    """Return total minus free chlorine, or the reason why that is not possible.

    The pairs are free and total chlorine of one test. With more tests only the one done
    last counts, as an older pair of another test says nothing about the water of now.
    The readings are in the order in which they were stored, the newest last.
    """
    free, total = pairs[0]
    for type_id in readings:
        for pair in pairs:
            if type_id in pair:
                free, total = pair
    return _combine(readings.get(free, Reading()), readings.get(total, Reading()))


def _combine(  # noqa: PLR0911 - one for each reason
    free_reading: Reading, total_reading: Reading
) -> CombinedChlorine | str:
    """Return total minus free chlorine of one test, or why that is not possible."""
    # The value from before a failed test says nothing about the water of now.
    if free_reading.skipped:
        return "the latest free chlorine measurement gave no usable value"
    if total_reading.skipped:
        return "the latest total chlorine measurement gave no usable value"
    free = free_reading.value
    total = total_reading.value
    if free is None:
        return "free chlorine has not been measured"
    if total is None:
        return "total chlorine has not been measured"
    if free.is_minimum or total.is_minimum:
        return "a chlorine reading is over range"
    if free.measured_at is None or total.measured_at is None:
        return "the time of a chlorine reading is unknown"
    if abs(total.measured_at - free.measured_at) > _MAX_PAIR_GAP:
        return "free and total chlorine were measured more than 15 minutes apart"
    # Below zero is measurement noise. Rounding to the resolution of the test keeps
    # float noise from pushing exactly 0.50 over the limit.
    value = max(0.0, round(total.value - free.value, 2))
    return CombinedChlorine(
        value, round(free.value, 2), round(total.value, 2), total.measured_at
    )


def chlorine_advice(
    combined: CombinedChlorine | str, minimum_free: float, unit: str = PARTS_PER_MILLION
) -> str:
    """Say in words what to do about chlorine."""
    if isinstance(combined, str):
        return f"cannot tell - {combined}"
    if combined.value > COMBINED_CHLORINE_LIMIT:
        return (
            f"shock the pool - {combined.value:.2f} {unit} chloramines, "
            f"above the {COMBINED_CHLORINE_LIMIT} {unit} target"
        )
    if combined.free < minimum_free:
        return (
            f"no shocking needed, but free chlorine is only {combined.free:.2f} {unit}"
            " - add chlorine"
        )
    return "no shocking needed"
