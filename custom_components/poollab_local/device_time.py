"""Conversion between real time and the clock of the PoolLab.

The device knows no time zones. What the API calls Unix time is the local wall-clock time,
encoded as if it were UTC.
"""

from datetime import UTC, datetime, timedelta, tzinfo

_EPOCH = datetime(1970, 1, 1)
_OLDEST = datetime(2015, 1, 1)
_MAX_AHEAD = timedelta(days=366)


def _wall_clock(moment: datetime, tz: tzinfo) -> datetime:
    """Return local wall-clock time without a time zone."""
    return moment.astimezone(tz).replace(tzinfo=None)


def to_device_seconds(moment: datetime, tz: tzinfo) -> int:
    """Convert a moment to the number the device clock should hold."""
    return round((_wall_clock(moment, tz) - _EPOCH).total_seconds())


def _to_wall_clock(device_seconds: int, tz: tzinfo, now: datetime) -> datetime | None:
    """Decode a device time; None when it is garbage."""
    latest = _wall_clock(now, tz) + _MAX_AHEAD
    # Compare numbers: garbage can be far outside of what datetime can hold.
    if (
        not (_OLDEST - _EPOCH).total_seconds()
        <= device_seconds
        <= (latest - _EPOCH).total_seconds()
    ):
        return None
    return _EPOCH + timedelta(seconds=device_seconds)


def record_time(device_seconds: int, tz: tzinfo, now: datetime) -> datetime | None:
    """Return when a result was stored, in UTC; None when unknown.

    An hour that occurs twice in autumn is taken as the first occurrence (fold=0).
    """
    wall_clock = _to_wall_clock(device_seconds, tz, now)
    if wall_clock is None:
        return None
    return wall_clock.replace(tzinfo=tz).astimezone(UTC)


def clock_drift(device_seconds: int, tz: tzinfo, now: datetime) -> int | None:
    """Return device time minus real time in seconds; None when unknown.

    An hour that occurs twice in autumn is taken as the occurrence nearest to now.
    """
    wall_clock = _to_wall_clock(device_seconds, tz, now)
    if wall_clock is None:
        return None
    drifts = [
        round((wall_clock.replace(tzinfo=tz, fold=fold) - now).total_seconds())
        for fold in (0, 1)
    ]
    return min(drifts, key=abs)
