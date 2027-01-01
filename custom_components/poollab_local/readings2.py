"""From the stored records of a PoolLab 2.0 to the values shown.

Without any Home Assistant code. The result is the same as for the 1.0, see readings.
"""

from dataclasses import replace
from datetime import UTC, datetime

from .catalog2 import PARAMETERS
from .device_time import record_time
from .protocol2 import Record
from .readings import (
    STATUS_OK,
    STATUS_OVER_RANGE,
    STATUS_UNDER_RANGE,
    STATUS_UNKNOWN,
    Measured,
    Reading,
    Skipped,
)

_STATUS_NORMAL = 0
_STATUS_OUTSIDE_RANGE = 1
# The value for over range in the maker's API for WiFi, and with a minus for under range.
# Not known is whether Bluetooth gives it too.
_OVERFLOW = 1_000_000


def _utc_time(record: Record, now: datetime) -> datetime | None:
    """Return when a result was stored; None when unknown. The 2.0 keeps real UTC."""
    return record_time(record.utc_seconds, UTC, now)


def _status(record: Record) -> str:
    """Tell which side of the range a result is on; the device only says outside."""
    if record.value >= _OVERFLOW:
        return STATUS_OVER_RANGE
    if record.value <= -_OVERFLOW:
        return STATUS_UNDER_RANGE
    if record.status == _STATUS_NORMAL:
        return STATUS_OK
    parameter = PARAMETERS.get(record.parameter_id)
    if record.status == _STATUS_OUTSIDE_RANGE and parameter:
        if record.value > parameter.range_max:
            return STATUS_OVER_RANGE
        if record.value < parameter.range_min:
            return STATUS_UNDER_RANGE
    return STATUS_UNKNOWN


def readings_by_type(records: list[Record], now: datetime) -> dict[int, Reading]:
    """Work out the reading of every parameter in one read.

    There are no result IDs, so the time decides what is newest. At equal times, and among
    records without a known time, that is the one further in the memory: sorting keeps
    their order. A record without a known time counts as older than all others.
    The result is in the order of the newest record of each parameter, newest last.
    """
    timed = [(_utc_time(record, now), record) for record in records]
    timed.sort(key=lambda item: item[0].timestamp() if item[0] else 0)
    readings: dict[int, Reading] = {}
    for measured_at, record in timed:
        status = _status(record)
        parameter = PARAMETERS.get(record.parameter_id)
        # Taken out, so that it goes to the end.
        previous = readings.pop(record.parameter_id, Reading())
        if status == STATUS_OK:
            reading = Reading(Measured(record.value, None, measured_at))
        elif status == STATUS_OVER_RANGE and parameter:
            reading = Reading(
                Measured(parameter.range_max, None, measured_at, is_minimum=True)
            )
        else:
            reading = replace(previous, skipped=Skipped(status, measured_at))
        readings[record.parameter_id] = reading
    return readings


def last_measurement(records: list[Record], now: datetime) -> datetime | None:
    """Return the newest known time."""
    times = (_utc_time(record, now) for record in records)
    return max((time for time in times if time), default=None)
