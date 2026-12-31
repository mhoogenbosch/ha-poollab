"""The PoolLab as Home Assistant sees it: what was read, and how to read it."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import datetime
import logging

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .catalog import targets_with
from .client import CONNECTION_ERRORS, PoolLabConnection
from .const import CONF_TARGETS, DOMAIN
from .device_time import clock_drift, to_device_seconds
from .protocol import (
    RESULT_ERROR,
    RESULT_OK,
    Command,
    DeviceInfo,
    ProtocolError,
    Record,
    build_frame,
    get_measures_frames,
    parse_contrast,
    parse_info,
    parse_measures,
    parse_result_code,
    parse_unit,
    set_time_frame,
    set_unit_frame,
)
from .readings import Reading, last_measurement, readings_by_type

_LOGGER = logging.getLogger(__name__)

OPERATION_TIMEOUT = 90

_LOCKS: HassKey[dict[str, asyncio.Lock]] = HassKey(DOMAIN)

type PoolLabConfigEntry = ConfigEntry[PoolLabDevice]


class PoolLabError(HomeAssistantError):
    """An operation failed; the message is for the log, the key for the user."""

    def __init__(self, translation_key: str, message: str) -> None:
        """Initialize the error."""
        super().__init__(
            message, translation_domain=DOMAIN, translation_key=translation_key
        )


class PoolLabDevice:
    """Reads the device on request and keeps the result.

    This is no DataUpdateCoordinator: the device is off most of the time, so a failed read
    is normal. A coordinator would log it as an error and make the entities unavailable.
    """

    def __init__(self, hass: HomeAssistant, entry: PoolLabConfigEntry) -> None:
        """Initialize the device without contacting it."""
        self.hass = hass
        self.address: str = entry.data["address"]
        self.targets = targets_with(entry.options.get(CONF_TARGETS, {}))

        self.last_read_successful = False
        self.info: DeviceInfo | None = None
        self.unit: str | None = None
        self.clock_drift: int | None = None
        self.contrast: int | None = None
        self.last_measurement: datetime | None = None
        self.readings: dict[int, Reading] = {}

        # The device accepts one connection at a time. After a reload an operation of the
        # previous object can still be running, so they share the lock.
        self._lock = hass.data.setdefault(_LOCKS, {}).setdefault(
            self.address, asyncio.Lock()
        )
        self._listeners: set[CALLBACK_TYPE] = set()

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call the listener after every change; returns the function to stop that."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def _notify(self) -> None:
        """Tell the entities that something changed."""
        for listener in list(self._listeners):
            listener()

    @property
    def advertisement(self) -> bluetooth.BluetoothServiceInfoBleak | None:
        """Return the last advertisement, or None when the device is not heard now."""
        return bluetooth.async_last_service_info(
            self.hass, self.address, connectable=True
        )

    def receiver_name(self, advertisement: bluetooth.BluetoothServiceInfoBleak) -> str:
        """Return the name of the adapter or proxy that heard an advertisement."""
        scanner = bluetooth.async_scanner_by_source(self.hass, advertisement.source)
        return scanner.name if scanner else advertisement.source

    @asynccontextmanager
    async def _connection(self) -> AsyncGenerator[PoolLabConnection]:
        """Open the only connection, and always close it again."""
        async with self._lock:
            ble_device = bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            if ble_device is None:
                raise PoolLabError(
                    "not_seen", "not seen by any Bluetooth adapter or proxy"
                )
            connection = PoolLabConnection()
            connected = False
            try:
                async with asyncio.timeout(OPERATION_TIMEOUT):
                    await connection.open(ble_device)
                    connected = True
                    await connection.enable_notifications()
                    yield connection
            except (*CONNECTION_ERRORS, ProtocolError) as err:
                if connected:
                    raise PoolLabError(
                        "no_answer", f"connected, but no valid answer ({err!r})"
                    ) from err
                raise PoolLabError(
                    "cannot_connect", f"seen, but connecting failed ({err!r})"
                ) from err
            finally:
                await connection.close()

    async def async_read(self) -> None:
        """Read everything. A failure is logged and keeps the previous data."""
        try:
            async with self._connection() as connection:
                info = parse_info(
                    await connection.exchange(build_frame(Command.GET_INFO))
                )
                now = dt_util.utcnow()
                unit = await self._async_read_unit(connection)
                records: list[Record] = []
                for frame in get_measures_frames(info.result_count):
                    records += parse_measures(await connection.exchange(frame))
        except PoolLabError as err:
            _LOGGER.warning("Could not read PoolLab %s: %s", self.address, err)
            self.last_read_successful = False
        else:
            self._store(info, unit, records, now)
        self._notify()

    async def _async_read_unit(self, connection: PoolLabConnection) -> str | None:
        """Read the unit; not knowing it is no reason to fail the whole read."""
        try:
            return parse_unit(await connection.exchange(build_frame(Command.GET_UNIT)))
        except (*CONNECTION_ERRORS, ProtocolError) as err:
            _LOGGER.debug("Could not read the unit: %r", err)
            return None

    @callback
    def _store(
        self, info: DeviceInfo, unit: str | None, records: list[Record], now: datetime
    ) -> None:
        """Take over the result of a successful read."""
        tz = dt_util.get_default_time_zone()
        self.last_read_successful = True
        self.info = info
        self.unit = unit
        self.clock_drift = clock_drift(info.device_seconds, tz, now)
        self.last_measurement = (
            last_measurement(records, tz, now) or self.last_measurement
        )
        for type_id, reading in readings_by_type(records, tz, now).items():
            previous = self.readings.get(type_id, Reading())
            self.readings[type_id] = previous.updated_with(reading)

    async def async_set_clock(self) -> None:
        """Set the device clock to the local time and read again."""
        async with self._connection() as connection:
            # Not earlier: connecting can take a long time.
            seconds = to_device_seconds(
                dt_util.utcnow(), dt_util.get_default_time_zone()
            )
            _check_result(await connection.exchange(set_time_frame(seconds)))
        await self.async_read()

    async def async_erase_memory(self) -> None:
        """Erase all stored results and read again."""
        async with self._connection() as connection:
            _check_result(
                await connection.exchange(build_frame(Command.RESET_MEASURES))
            )
        await self.async_read()

    async def async_set_unit(self, unit: str) -> None:
        """Change the unit on the display and read again."""
        async with self._connection() as connection:
            # The response to setting says nothing, so ask for the unit afterwards.
            await connection.exchange(set_unit_frame(unit))
            actual = parse_unit(
                await connection.exchange(build_frame(Command.GET_UNIT))
            )
        self.unit = actual
        self._notify()
        if actual != unit:
            raise PoolLabError("unit_not_changed", f"the unit is still {actual}")
        await self.async_read()

    async def async_step_contrast(self, command: Command) -> None:
        """Change the contrast by one level."""
        async with self._connection() as connection:
            code, level = parse_contrast(
                await connection.exchange(build_frame(command))
            )
        # The API calls it an error when the contrast is at its limit; for us it is not.
        if code == RESULT_ERROR:
            return
        _raise_unless_ok(code)
        self.contrast = level
        self._notify()

    async def async_send_final(self, command: Command) -> None:
        """Send restart or sleep."""
        async with self._connection() as connection:
            await connection.send_final(command)


def _check_result(response: bytes) -> None:
    """Raise when the device refused a command."""
    _raise_unless_ok(parse_result_code(response))


def _raise_unless_ok(code: int) -> None:
    """Raise for any result code but OK."""
    if code != RESULT_OK:
        raise PoolLabError("refused", f"command refused with result code {code}")
