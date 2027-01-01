"""The PoolLab as Home Assistant sees it: what was read, and how to read it."""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
import logging
from typing import Any, NamedTuple
from weakref import WeakValueDictionary

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .catalog import (
    CHLORINE_PAIRS,
    DEFAULT_MODEL,
    DEFAULT_TARGETS,
    MEASURE_TYPES,
    OEM_MODELS,
    MeasureType,
    Target,
    targets_with,
)
from .client import CONNECTION_ERRORS, Connection, PoolLabConnection
from .const import DOMAIN, PARTS_PER_MILLION
from .device_time import clock_drift, to_device_seconds
from .protocol import (
    MAX_RESULTS,
    RESULT_ERROR,
    RESULT_OK,
    Command,
    ProtocolError,
    Record,
    ReportedError,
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
from .readings import (
    CombinedChlorine,
    Reading,
    combined_chlorine,
    last_measurement,
    readings_by_type,
)
from .report2 import ReadReport

_LOGGER = logging.getLogger(__name__)

OPERATION_TIMEOUT = 90
# Extra time for each half cell, or for each request for results to a 2.0; a proxy needs
# many small packets for one response.
HALF_CELL_TIME = 5
# The device switches itself off after about 300 s.
MAX_OPERATION_TIMEOUT = 240
# Not every firmware has to know this command, and a read can do without the answer.
UNIT_TIMEOUT = 5
# A connection soon after the previous one sometimes fails; seconds later it works.
RETRY_DELAY = 2

# The connection was fine, the answer was not.
_ANSWER_ERRORS = (TimeoutError, ProtocolError)

# Weak: a lock exists as long as a device object or a running operation uses it.
_LOCKS: HassKey[WeakValueDictionary[str, asyncio.Lock]] = HassKey(f"{DOMAIN}_locks")

type PoolLabConfigEntry = ConfigEntry[PoolLabDevice]
# It gets the connection of its own model.
type Action = Callable[[Any], Awaitable[None]]


class PoolLabError(HomeAssistantError):
    """An operation failed; the detail is for the log, the translation for the user."""

    def __init__(
        self,
        translation_key: str,
        detail: str,
        placeholders: dict[str, str] | None = None,
    ) -> None:
        """Initialize the error."""
        # Without a message of our own, because Home Assistant would show that instead of
        # the translation to whoever calls the action through the API.
        super().__init__(
            translation_domain=DOMAIN,
            translation_key=translation_key,
            translation_placeholders=placeholders,
        )
        self.detail = detail


class About(NamedTuple):
    """What only a read can tell the device registry."""

    model: str
    sw_version: str
    hw_version: str | None = None


class Failure(NamedTuple):
    """Why a read failed, without text that is not our own."""

    at: datetime
    code: str
    step: str | None
    exception: str | None
    reason: str | None


class ReadResult(NamedTuple):
    """What a successful read gives, for every model."""

    about: About
    battery: int | None
    result_count: int
    clock_drift: int | None
    last_measurement: datetime | None
    readings: dict[int, Reading]


class PoolLabDevice(ABC):
    """Reads the device on request and keeps the result; the part all models share.

    This is no DataUpdateCoordinator: the device is off most of the time, so a failed read
    is normal. A coordinator would log it as an error and make the entities unavailable.

    The object outlives a reload of the entry, for instance after saving the options, so
    that the data of this session and a running operation do too.
    """

    measure_types: Mapping[int, MeasureType]
    default_targets: Mapping[int, Target]
    # Free and total chlorine of the same test.
    chlorine_pairs: tuple[tuple[int, int], ...]
    value_unit: str
    max_results: int
    _not_seen = "not seen by any Bluetooth adapter or proxy"

    def __init__(self, hass: HomeAssistant, address: str) -> None:
        """Initialize the device without contacting it."""
        self.hass = hass
        self.address = address
        self.targets = targets_with(None, self.default_targets)

        self.last_read_successful = False
        # These three are for the diagnostics.
        self.last_read_at: datetime | None = None
        self.last_failure: Failure | None = None
        self.model_decided_by = "default"
        self.about: About | None = None
        self.battery: int | None = None
        self.result_count: int | None = None
        self.clock_drift: int | None = None
        self.last_measurement: datetime | None = None
        self.readings: dict[int, Reading] = {}
        self._last_receiver: str | None = None
        # Of the attempts of the last read that got as far as connecting. Only a 2.0
        # fills it.
        self.reports: list[ReadReport] = []

        # The device accepts one connection at a time. When the entry is removed and added
        # again, an operation of the previous object can still be running.
        self._lock = hass.data.setdefault(_LOCKS, WeakValueDictionary()).setdefault(
            address, asyncio.Lock()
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

    @property
    def last_receiver(self) -> str | None:
        """Return what hears the device, or was the last to do so."""
        if advertisement := self.advertisement:
            self._last_receiver = self.receiver_name(advertisement)
        return self._last_receiver

    async def _async_run(
        self, action: Action | None, *, then_read: bool = True
    ) -> None:
        """Connect, do the action and read, with a second attempt where that is safe.

        An action that fails raises. A read that fails is logged and keeps the previous
        data, also after an action: what the user asked for was done.
        """
        async with self._lock:
            self.reports = []
            loop = asyncio.get_running_loop()
            # One limit for both attempts together.
            deadline = loop.time() + OPERATION_TIMEOUT
            error: PoolLabError | None = PoolLabError("not_seen", self._not_seen)
            step: str | None = None
            for last_attempt in (False, True):
                ble_device = bluetooth.async_ble_device_from_address(
                    self.hass, self.address, connectable=True
                )
                if ble_device is None:
                    break
                connection = self._new_connection()
                connected = False
                try:
                    async with asyncio.timeout_at(deadline) as limit:
                        await connection.open(ble_device)
                        connected = True
                        await connection.enable_notifications()
                        if action:
                            await action(connection)
                            # Done, so a second attempt only reads.
                            action = None
                        if then_read:
                            self._store(await self._async_read_all(connection, limit))
                    error = None
                    break
                except (*CONNECTION_ERRORS, ProtocolError) as err:
                    error = _as_poollab_error(err, connected)
                    step = connection.step
                    if self.reports:
                        # In the connection, running out of time is a CancelledError.
                        self.reports[-1].exception = type(err).__name__
                    # A command that may have arrived is never sent again, unless it only
                    # reads. No answer or a wrong one is not a passing radio problem.
                    may_retry = not connection.command_sent or (
                        action is None and not isinstance(err, _ANSWER_ERRORS)
                    )
                finally:
                    await connection.close()
                _LOGGER.debug("PoolLab %s: %s", self.address, error.detail)
                if (
                    last_attempt
                    or not may_retry
                    or loop.time() + RETRY_DELAY >= deadline
                ):
                    break
                await asyncio.sleep(RETRY_DELAY)

        if error:
            if action:
                # The user gets the translation, without the technical detail.
                _LOGGER.warning("PoolLab %s: %s", self.address, error.detail)
                raise error
            _LOGGER.warning("Could not read PoolLab %s: %s", self.address, error.detail)
            self.last_read_successful = False
            self.last_read_at = dt_util.utcnow()
            self.last_failure = _as_failure(error, step, self.last_read_at)
        self._notify()

    async def async_read(self) -> None:
        """Read everything. A failure is logged and keeps the previous data."""
        await self._async_run(None)

    @abstractmethod
    def _new_connection(self) -> Connection:
        """Return the connection for one attempt."""

    @abstractmethod
    async def _async_read_all(
        self, connection: Any, limit: asyncio.Timeout
    ) -> ReadResult:
        """Read everything over an open connection of this model."""

    @callback
    def _store(self, result: ReadResult) -> None:
        """Take over the result of a successful read."""
        self.last_read_successful = True
        self.last_read_at = dt_util.utcnow()
        self.about = result.about
        self.battery = result.battery
        self.result_count = result.result_count
        self.clock_drift = result.clock_drift
        self.last_measurement = result.last_measurement or self.last_measurement
        for type_id, reading in result.readings.items():
            # Taken out, so that it goes to the end: what this read has is newer than what
            # only an earlier one had.
            previous = self.readings.pop(type_id, Reading())
            self.readings[type_id] = previous.updated_with(reading)

    @property
    def combined_chlorine(self) -> CombinedChlorine | str:
        """Return combined chlorine, or the reason why it is not known."""
        return combined_chlorine(self.readings, self.chlorine_pairs)


class PoolLab1Device(PoolLabDevice):
    """A PoolLab 1.0: what it reads, and the actions it knows."""

    measure_types = MEASURE_TYPES
    default_targets = DEFAULT_TARGETS
    chlorine_pairs = CHLORINE_PAIRS
    value_unit = PARTS_PER_MILLION
    max_results = MAX_RESULTS

    def __init__(self, hass: HomeAssistant, address: str) -> None:
        """Initialize the device without contacting it."""
        super().__init__(hass, address)
        self.unit: str | None = None
        # The device takes over another unit only when it restarts.
        self.unit_after_restart: str | None = None
        self.contrast: int | None = None

    def _new_connection(self) -> PoolLabConnection:
        """Return the connection for one attempt."""
        return PoolLabConnection()

    async def _async_read_all(
        self, connection: PoolLabConnection, limit: asyncio.Timeout
    ) -> ReadResult:
        """Read everything over an open connection."""
        info = parse_info(await connection.exchange(build_frame(Command.GET_INFO)))
        now = connection.answered_at
        frames = get_measures_frames(info.result_count)
        allow_more_time(limit, len(frames), MAX_OPERATION_TIMEOUT)
        records: list[Record] = []
        for frame in frames:
            records += parse_measures(await connection.exchange(frame))
        # Last, because after a failure nothing else can be sent.
        unit = await self._async_read_unit(connection, limit)
        self.unit = unit
        if unit == self.unit_after_restart:
            self.unit_after_restart = None
        tz = dt_util.get_default_time_zone()
        return ReadResult(
            about=About(OEM_MODELS.get(info.oem_id, DEFAULT_MODEL), str(info.firmware)),
            battery=info.battery,
            result_count=info.result_count,
            clock_drift=clock_drift(info.device_seconds, tz, now),
            last_measurement=last_measurement(records, tz, now),
            readings=readings_by_type(records, tz, now),
        )

    async def _async_read_unit(
        self, connection: PoolLabConnection, limit: asyncio.Timeout
    ) -> str | None:
        """Read the unit; not knowing it is no reason to fail the whole read."""
        deadline = limit.when()
        # The results are in. From here only the timeout of the command itself counts,
        # because the limit of the operation would throw them away.
        limit.reschedule(None)
        time_left = deadline is None or (
            deadline - asyncio.get_running_loop().time() >= UNIT_TIMEOUT
        )
        if not time_left:
            _LOGGER.debug("No time left to read the unit")
            return None
        try:
            return await _async_get_unit(connection)
        except (*CONNECTION_ERRORS, ProtocolError) as err:
            _LOGGER.debug("Could not read the unit: %r", err)
            return None

    async def async_set_clock(self) -> None:
        """Set the device clock to the local time and read again."""
        await self._async_command(
            # Not earlier than when it is sent: connecting can take a long time.
            lambda: set_time_frame(
                to_device_seconds(dt_util.utcnow(), dt_util.get_default_time_zone())
            )
        )

    async def async_erase_memory(self) -> None:
        """Erase all stored results and read again."""
        await self._async_command(lambda: build_frame(Command.RESET_MEASURES))

    async def _async_command(self, make_frame: Callable[[], bytes]) -> None:
        """Send a command that answers with a result code, and read again."""
        code = RESULT_OK

        async def action(connection: PoolLabConnection) -> None:
            nonlocal code
            code = parse_result_code(await connection.exchange(make_frame()))
            if code == RESULT_ERROR:
                detail = "the device refused the command"
                _LOGGER.warning("PoolLab %s: %s", self.address, detail)
                raise PoolLabError("refused", detail)

        # Also reads after an unknown code: that shows what really happened.
        await self._async_run(action)
        self._raise_unless_ok(code)

    def _raise_unless_ok(self, code: int) -> None:
        """Report a result code that the API documentation does not know."""
        if code == RESULT_OK:
            return
        detail = f"unknown result code {code}"
        _LOGGER.warning("PoolLab %s answered with %s", self.address, detail)
        raise PoolLabError("unknown_result", detail, {"code": str(code)})

    async def async_set_unit(self, unit: str) -> None:
        """Choose the unit on the display and read again."""

        async def action(connection: PoolLabConnection) -> None:
            # The response says nothing; the read that follows tells the unit in use.
            await connection.exchange(set_unit_frame(unit))
            self.unit_after_restart = unit

        await self._async_run(action)

    async def async_step_contrast(self, command: Command) -> None:
        """Change the contrast by one level."""

        async def action(connection: PoolLabConnection) -> None:
            code, level = parse_contrast(
                await connection.exchange(build_frame(command))
            )
            # The API calls it an error when the contrast is at its limit; for us it is not.
            if code == RESULT_ERROR:
                return
            self._raise_unless_ok(code)
            self.contrast = level

        # A read does not tell the contrast.
        await self._async_run(action, then_read=False)

    async def async_send_final(self, command: Command) -> None:
        """Send restart or sleep."""
        await self._async_run(
            lambda connection: connection.send_final(command), then_read=False
        )


def _as_poollab_error(err: Exception, connected: bool) -> PoolLabError:
    """Tell a failure to connect apart from one after that."""
    if isinstance(err, ReportedError):
        error = PoolLabError("no_answer", f"connected, but {err}")
    elif connected:
        error = PoolLabError("no_answer", f"connected, but no valid answer ({err!r})")
    else:
        error = PoolLabError("cannot_connect", f"seen, but connecting failed ({err!r})")
    error.__cause__ = err
    return error


def _as_failure(error: PoolLabError, step: str | None, at: datetime) -> Failure:
    """Describe an error for the diagnostics, which the user shares with others.

    The text of a ProtocolError is ours, and names no more than numbers and UUIDs. That of
    other errors can hold anything, such as a Bluetooth address.
    """
    cause = error.__cause__
    return Failure(
        at,
        str(error.translation_key),
        step,
        type(cause).__name__ if cause else None,
        str(cause) if isinstance(cause, ProtocolError) else None,
    )


async def _async_get_unit(connection: PoolLabConnection) -> str | None:
    """Ask for the unit on the display."""
    return parse_unit(
        await connection.exchange(build_frame(Command.GET_UNIT), UNIT_TIMEOUT)
    )


def allow_more_time(limit: asyncio.Timeout, requests: int, maximum: float) -> None:
    """Give a read more time when there is much to read."""
    extra = min(requests * HALF_CELL_TIME, maximum - OPERATION_TIMEOUT)
    if (deadline := limit.when()) is not None:
        limit.reschedule(deadline + extra)
