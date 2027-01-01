"""One Bluetooth connection to a PoolLab."""

import asyncio
from datetime import UTC, datetime
import logging

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .protocol import Command, build_frame

_LOGGER = logging.getLogger(__name__)

COMMAND_MOSI_UUID = "91bfa536-3036-4901-8813-3635fced7b90"
COMMAND_MISO_UUID = "2ff18b59-195d-4ee1-b78c-0cbde3eff9c2"
MISO_SIGNAL_UUID = "c2296c06-c7e0-4657-b42e-c8330826454c"

# An absent device must not keep others waiting for the whole time an operation may take.
CONNECT_ATTEMPTS = 2
CONNECT_TIMEOUT = 45
COMMAND_TIMEOUT = 20
DISCONNECT_TIMEOUT = 10

# A dying D-Bus socket gives the last two instead of a BleakError.
CONNECTION_ERRORS = (BleakError, TimeoutError, EOFError, BrokenPipeError)


class Connection:
    """What the connection to every model has in common. Never pair the device.

    A response does not tell which command it belongs to. When a command timed out, its
    answer can still arrive and would be taken for that of the next one. So after a
    failed exchange the connection must be closed, without sending anything else.
    """

    _signal_uuid: str

    def __init__(self) -> None:
        """Initialize a connection that is not open yet."""
        self._client: BleakClientWithServiceCache | None = None
        self._signal = asyncio.Event()
        # From then on the device may have carried out a command.
        self.command_sent = False
        # What it is doing; only a PoolLab 2.0 keeps track.
        self.step: str | None = None
        # When the last response was ready.
        self.answered_at = datetime.now(UTC)

    async def open(self, ble_device: BLEDevice) -> None:
        """Connect."""
        # The timeout as well: some errors do not count as an attempt.
        async with asyncio.timeout(CONNECT_TIMEOUT):
            self._client = await establish_connection(
                BleakClientWithServiceCache,
                ble_device,
                ble_device.name or ble_device.address,
                # Wake up a waiting command, so that it fails now and not after its timeout.
                disconnected_callback=lambda _: self._signal.set(),
                max_attempts=CONNECT_ATTEMPTS,
            )

    async def enable_notifications(self) -> None:
        """Subscribe to the signal that a response is ready."""
        async with asyncio.timeout(COMMAND_TIMEOUT):
            await self._connected_client.start_notify(
                self._signal_uuid, self._on_signal
            )

    async def close(self) -> None:
        """Disconnect; a problem doing so is not worth an error."""
        if self._client is None:
            return
        try:
            async with asyncio.timeout(DISCONNECT_TIMEOUT):
                await self._client.disconnect()
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("Disconnecting failed: %r", err)

    def _check_connected(self) -> None:
        """Fail while it is still certain that the device did not get the command."""
        if not self._connected_client.is_connected:
            raise BleakError("connection lost before the command was sent")

    async def _write(self, uuid: str, frame: bytes, *, response: bool = True) -> None:
        """Write a command."""
        self.command_sent = True
        await self._connected_client.write_gatt_char(uuid, frame, response=response)

    @property
    def _connected_client(self) -> BleakClientWithServiceCache:
        """Return the client; open() comes first."""
        assert self._client is not None
        return self._client

    def _on_signal(self, _: BleakGATTCharacteristic, __: bytearray) -> None:
        """Handle the notification."""
        self.answered_at = datetime.now(UTC)
        self._signal.set()


class PoolLabConnection(Connection):
    """Exchanges commands with a PoolLab 1.0. Its notification has no useful content."""

    _signal_uuid = MISO_SIGNAL_UUID

    async def exchange(self, frame: bytes, timeout: float | None = None) -> bytes:  # noqa: ASYNC109
        """Send a command and return the response."""
        self._check_connected()
        async with asyncio.timeout(COMMAND_TIMEOUT if timeout is None else timeout):
            self._signal.clear()
            await self._write(COMMAND_MOSI_UUID, frame)
            await self._signal.wait()
            return bytes(await self._connected_client.read_gatt_char(COMMAND_MISO_UUID))

    async def send_final(self, command: Command) -> None:
        """Send a command that makes the device drop the connection.

        Platforms differ in what they report then, so an error here means it worked.
        """
        self._check_connected()
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                await self._write(COMMAND_MOSI_UUID, build_frame(command))
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("Connection dropped after %s: %r", command.name, err)
