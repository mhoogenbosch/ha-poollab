"""The diagnostics download. It shows what the last read collected and never connects.

Everything in it is named here. So there is nothing to redact: the Bluetooth address, the
title of the entry and the names of adapters and proxies are simply not used.
"""

from datetime import UTC, datetime
import math
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .device import PoolLabConfigEntry, PoolLabDevice
from .device2 import PoolLab2Device
from .device_time import record_time
from .protocol2 import decode_info_end, decode_info_start, decode_record
from .report2 import ReadReport

NEWEST_RESULTS = 40
WITHHELD = "the layout of the answer is not as documented"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PoolLabConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of an entry."""
    device = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    failure = device.last_failure
    result: dict[str, Any] = {
        "integration_version": str(integration.version),
        "model": "2.0" if isinstance(device, PoolLab2Device) else "1.0",
        "model_decided_by": device.model_decided_by,
        "last_read": {
            "at": _iso(device.last_read_at),
            "successful": device.last_read_successful,
        },
        "last_failure": failure and {**failure._asdict(), "at": _iso(failure.at)},
        "last_successful_read": _values(device),
    }
    if isinstance(device, PoolLab2Device):
        result["attempts"] = [_attempt(report) for report in device.reports]
    return result


def _iso(moment: datetime | None) -> str | None:
    """Format a time, always in UTC."""
    return moment.astimezone(UTC).isoformat() if moment else None


def _values(device: PoolLabDevice) -> dict[str, Any] | None:
    """Return the values that the entities show."""
    if not device.about:
        return None
    return {
        "firmware": device.about.sw_version,
        "stored_results": device.result_count,
        "battery_percentage": device.battery,
        "clock_drift_seconds": device.clock_drift,
    }


def _attempt(report: ReadReport) -> dict[str, Any]:
    """Return what one connection to a PoolLab 2.0 gave."""
    return {
        "started_at": _iso(report.started_at),
        "received_via": report.received_via,
        "mtu": report.mtu,
        "seconds_per_step": report.durations,
        "failed_step": report.failed_step,
        "exception": report.exception,
        "services": report.services,
        "characteristics": report.characteristics,
        "write_characteristic": report.write_characteristic,
        "answers": report.answers,
        "battery_millivolts": report.millivolts,
        "device_info": _device_info(report),
        "results": _results(report),
    }


def _device_info(report: ReadReport) -> dict[str, Any] | None:
    """Return the allowed parts of the device info, and our own time to compare with."""
    if report.quick_info_at is None:
        return None
    result: dict[str, Any] = {"withheld": WITHHELD}
    # An answer that is too short gives an empty part, and that is shown too.
    if report.quick_info is not None:
        start, end = report.quick_info
        result = {
            "bytes_0_to_9": {"hex": start.hex(), **decode_info_start(start)},
            "bytes_108_to_127": {
                "hex": end.hex(),
                **_with_time(decode_info_end(end), report.quick_info_at),
            },
        }
    return {
        **result,
        "home_assistant_utc": _iso(report.quick_info_at),
        "home_assistant_utc_offset_minutes": _offset_minutes(report.quick_info_at),
    }


def _offset_minutes(moment: datetime) -> float | None:
    """Return how far local time is ahead of UTC."""
    offset = dt_util.as_local(moment).utcoffset()
    return None if offset is None else offset.total_seconds() / 60


def _with_time(decoded: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Add a readable time; None when the number is no sensible time."""
    if "seconds" in decoded:
        decoded["time"] = _iso(record_time(decoded["seconds"], UTC, now))
    return decoded


def _results(report: ReadReport) -> dict[str, Any]:
    """Return the newest results, newest first."""
    now = report.quick_info_at or report.started_at
    results = []
    for position, raw in report.results:
        decoded = _with_time(decode_record(raw), now)
        if not math.isfinite(decoded["value"]):
            decoded["value"] = str(decoded["value"])  # JSON does not know these.
        results.append({"position": position, "hex": raw.hex(), **decoded})
    # The same order as for the sensors: an unknown time is the oldest.
    results.sort(key=lambda item: (item["time"] or "", item["position"]), reverse=True)
    return {
        "read": len(results),
        "withheld": report.results_withheld,
        "newest": results[:NEWEST_RESULTS],
    }
