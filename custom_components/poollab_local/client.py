"""One Bluetooth connection to a PoolLab."""

import asyncio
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

COMMAND_TIMEOUT = 20
DISCONNECT_TIMEOUT = 10

# A dying D-Bus socket gives the last two instead of a BleakError.
CONNECTION_ERRORS = (BleakError, TimeoutError, EOFError, BrokenPipeError)


class PoolLabConnection:
    """Exchanges commands over one connection. The device must not be paired."""

    def __init__(self) -> None:
        """Initialize a connection that is not open yet."""
        self._client: BleakClientWithServiceCache | None = None
        self._signal = asyncio.Event()

    async def open(self, ble_device: BLEDevice) -> None:
        """Connect."""
        self._client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            ble_device.name or ble_device.address,
            # Wake up a waiting command, so that it fails now and not after its timeout.
            disconnected_callback=lambda _: self._signal.set(),
        )

    async def enable_notifications(self) -> None:
        """Subscribe to the signal that a response is ready."""
        async with asyncio.timeout(COMMAND_TIMEOUT):
            await self._connected_client.start_notify(MISO_SIGNAL_UUID, self._on_signal)

    async def close(self) -> None:
        """Disconnect; a problem doing so is not worth an error."""
        if self._client is None:
            return
        try:
            async with asyncio.timeout(DISCONNECT_TIMEOUT):
                await self._client.disconnect()
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("Disconnecting failed: %r", err)

    async def exchange(self, frame: bytes) -> bytes:
        """Send a command and return the response."""
        client = self._connected_client
        async with asyncio.timeout(COMMAND_TIMEOUT):
            self._signal.clear()
            await client.write_gatt_char(COMMAND_MOSI_UUID, frame, response=True)
            await self._signal.wait()
            return bytes(await client.read_gatt_char(COMMAND_MISO_UUID))

    async def send_final(self, command: Command) -> None:
        """Send a command that makes the device drop the connection.

        Platforms differ in what they report then, so an error here means it worked.
        """
        client = self._connected_client
        if not client.is_connected:
            raise BleakError("connection lost before the command was sent")
        try:
            async with asyncio.timeout(COMMAND_TIMEOUT):
                await client.write_gatt_char(
                    COMMAND_MOSI_UUID, build_frame(command), response=True
                )
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("Connection dropped after %s: %r", command.name, err)

    @property
    def _connected_client(self) -> BleakClientWithServiceCache:
        """Return the client; open() comes first."""
        assert self._client is not None
        return self._client

    def _on_signal(self, _: BleakGATTCharacteristic, __: bytearray) -> None:
        """Handle the notification; its content means nothing."""
        self._signal.set()
