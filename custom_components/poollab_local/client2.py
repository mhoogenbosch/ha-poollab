"""One Bluetooth connection to a PoolLab 2.0."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
import logging

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from .client import COMMAND_TIMEOUT, Connection
from .const import SERVICE_UUID_2
from .protocol import ProtocolError, ReportedError
from .protocol2 import Command, build_frame, describe_signal, parse_signal
from .report2 import PROXY, ReadReport

_LOGGER = logging.getLogger(__name__)

MISO_CMD_UUID = "0304b80f-ff49-4d59-9b7a-6c53f716c959"
MISO_SIG_UUID = "4e1765d2-8517-4a6a-a8a1-39d8fcbbd40c"


class PoolLab2Connection(Connection):
    """Exchanges commands with a PoolLab 2.0. Never logs an answer: see protocol2."""

    _signal_uuid = MISO_SIG_UUID

    def __init__(self, report: ReadReport) -> None:
        """Initialize a connection that is not open yet."""
        super().__init__()
        self.report = report
        self._mosi: BleakGATTCharacteristic | None = None
        self._notification: bytes | None = None

    @contextmanager
    def doing(self, step: str) -> Iterator[None]:
        """Keep track of a step: how long it took and whether it failed."""
        self.step = step
        loop = asyncio.get_running_loop()
        start = loop.time()
        try:
            yield
        except BaseException as err:
            self.report.failed_step = step
            self.report.exception = type(err).__name__
            raise
        finally:
            self.report.durations[step] = round(loop.time() - start, 3)

    async def open(self, ble_device: BLEDevice) -> None:
        """Connect."""
        with self.doing("connect"):
            await super().open(ble_device)
        # A local adapter does not know it, and logs a warning when asked.
        if self.report.received_via == PROXY:
            self.report.mtu = getattr(self._connected_client, "mtu_size", None)

    async def enable_notifications(self) -> None:
        """Find the characteristics and subscribe to the answers."""
        with self.doing("notifications"):
            self._mosi = self._find_mosi()
            self.report.write_characteristic = self._mosi.uuid
            _LOGGER.debug("Commands go to characteristic %s", self._mosi.uuid)
            await super().enable_notifications()

    def _find_mosi(self) -> BleakGATTCharacteristic:
        """Return the characteristic for commands.

        The documentation prints its UUID with a digit too many. Instead of guessing which
        one, take the only other characteristic of the service that can be written.
        """
        services = self._connected_client.services
        self.report.services = [service.uuid for service in services]
        service = services.get_service(SERVICE_UUID_2)
        if service is None:
            raise ReportedError(
                f"it does not have the service of a PoolLab 2.0 ({SERVICE_UUID_2})"
            )
        self.report.characteristics = [
            {
                "uuid": characteristic.uuid,
                "properties": list(characteristic.properties),
            }
            for characteristic in service.characteristics
        ]
        found = [characteristic.uuid for characteristic in service.characteristics]
        writable = [
            characteristic
            for characteristic in service.characteristics
            if characteristic.uuid not in (MISO_CMD_UUID, MISO_SIG_UUID)
            and {"write", "write-without-response"} & set(characteristic.properties)
        ]
        if len(writable) != 1 or not {MISO_CMD_UUID, MISO_SIG_UUID} <= set(found):
            raise ReportedError(
                "its characteristics are not those of a PoolLab 2.0; found "
                + (", ".join(found) or "none")
            )
        return writable[0]

    async def exchange(self, command: Command, parameters: bytes = b"") -> bytes:
        """Send a command and return the data of the answer."""
        self._check_connected()
        # enable_notifications() comes first.
        assert self._mosi is not None
        async with asyncio.timeout(COMMAND_TIMEOUT):
            self._signal.clear()
            self._notification = None
            await self._write(
                self._mosi.uuid,
                build_frame(command, parameters),
                response="write" in self._mosi.properties,
            )
            await self._signal.wait()
            # A lost connection also ends the wait.
            if self._notification is None:
                raise BleakError("connection lost before the answer")
            header = describe_signal(command, self._notification)
            self.report.answers.append(header)
            answer = parse_signal(command, self._notification)
            if isinstance(answer, bytes):
                return answer
            data = await self._connected_client.read_gatt_char(MISO_CMD_UUID)
        header["received"] = len(data)
        if len(data) < answer:
            raise ProtocolError(f"answer of {len(data)} bytes instead of {answer}")
        # What follows can be left from an earlier answer.
        return bytes(data[:answer])

    def _on_signal(
        self, characteristic: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        """Keep the notification; unlike with the 1.0 it has content."""
        self._notification = bytes(data)
        super()._on_signal(characteristic, data)
