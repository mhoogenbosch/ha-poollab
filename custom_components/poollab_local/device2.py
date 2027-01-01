"""The PoolLab 2.0: read only."""

import asyncio
from datetime import UTC
import logging

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .catalog2 import (
    CHLORINE_PAIRS,
    DEFAULT_TARGETS_2,
    PARAMETERS,
    battery_percentage,
    is_plausible_voltage,
)
from .client2 import PoolLab2Connection
from .const import MILLIGRAMS_PER_LITRE
from .device import About, PoolLabDevice, ReadResult, allow_more_time
from .device_time import clock_drift
from .protocol2 import (
    MAX_RESULTS,
    Command,
    Record,
    measurement_requests,
    measurements_parameters,
    parse_measurements,
    parse_quick_info,
    parse_voltage,
)
from .readings2 import last_measurement, readings_by_type
from .report2 import LOCAL_ADAPTER, PROXY, ReadReport

_LOGGER = logging.getLogger(__name__)

# Enough for a full memory of 1024 results, which takes 52 requests.
MAX_OPERATION_TIMEOUT = 360
# Below this the device can switch off its radio at any moment, says the documentation.
LOW_VOLTAGE = 3700


class PoolLab2Device(PoolLabDevice):
    """Reads a PoolLab 2.0. It sends no command that changes anything on the device."""

    measure_types = PARAMETERS
    default_targets = DEFAULT_TARGETS_2
    chlorine_pairs = CHLORINE_PAIRS
    value_unit = MILLIGRAMS_PER_LITRE
    max_results = MAX_RESULTS
    _not_seen = (
        "not seen by any Bluetooth adapter or proxy. Its Bluetooth is off after switching"
        " on: press the lower-right button twice, the Bluetooth symbol then turns green"
    )

    # In volts; None before a read, or when the device gave an impossible value.
    battery_voltage: float | None = None

    def __init__(self, hass: HomeAssistant, address: str) -> None:
        """Initialize the device without contacting it."""
        super().__init__(hass, address)
        # Of the attempts of the last read that got as far as connecting.
        self.reports: list[ReadReport] = []

    def _new_connection(self, *, is_first: bool) -> PoolLab2Connection:
        """Return a connection with a report of its own."""
        if is_first:
            self.reports = []
        report = ReadReport(dt_util.utcnow(), self._received_via())
        self.reports.append(report)
        return PoolLab2Connection(report)

    def _received_via(self) -> str | None:
        """Tell what kind of receiver hears the device; its name can hold a room."""
        if advertisement := self.advertisement:
            scanner = bluetooth.async_scanner_by_source(self.hass, advertisement.source)
            if isinstance(scanner, bluetooth.BaseHaRemoteScanner):
                return PROXY
            if isinstance(scanner, bluetooth.HaScanner):
                return LOCAL_ADAPTER
        return None

    async def _async_read_all(
        self, connection: PoolLab2Connection, limit: asyncio.Timeout
    ) -> ReadResult:
        """Read everything over an open connection."""
        report = connection.report
        # First, as the documentation recommends.
        with connection.doing("battery"):
            millivolts = parse_voltage(
                await connection.exchange(Command.GET_BATTERY_VOLTAGE)
            )
        report.millivolts = millivolts
        if millivolts < LOW_VOLTAGE:
            # Going on can do no harm, because a read changes nothing.
            _LOGGER.debug("Battery voltage is only %s mV", millivolts)
        with connection.doing("quick_info"):
            data = await connection.exchange(Command.GET_QUICK_INFO)
            now = connection.answered_at
            report.take_quick_info(data, now)
            info = parse_quick_info(data)
        requests = measurement_requests(info.result_count)
        allow_more_time(limit, len(requests), MAX_OPERATION_TIMEOUT)
        records: list[Record] = []
        with connection.doing("measurements"):
            for offset, size in requests:
                data = await connection.exchange(
                    Command.GET_MEASUREMENTS, measurements_parameters(offset, size)
                )
                report.take_results(offset, data)
                records += parse_measurements(data, size)
        plausible = is_plausible_voltage(millivolts)
        self.battery_voltage = millivolts / 1000 if plausible else None
        return ReadResult(
            about=About("PoolLab 2.0", str(info.firmware), str(info.hardware)),
            battery=battery_percentage(millivolts) if plausible else None,
            result_count=info.result_count,
            # The 2.0 keeps real UTC, unlike the 1.0.
            clock_drift=clock_drift(info.utc_seconds, UTC, now),
            last_measurement=last_measurement(records, now),
            readings=readings_by_type(records, now),
        )
