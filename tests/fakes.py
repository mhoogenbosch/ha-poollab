"""A PoolLab that answers as the API documentation says."""

import asyncio
from collections.abc import Callable
from datetime import datetime
import struct
from typing import Any

from bleak.exc import BleakError
from habluetooth import BluetoothServiceInfoBleak

from tests.common import make_service_info

ADDRESS = "00:A0:50:12:34:56"
RESPONSE_LENGTH = 250


def wall(text: str) -> int:
    """Return local wall-clock time as the device stores it."""
    return round((datetime.fromisoformat(text) - datetime(1970, 1, 1)).total_seconds())


def record(
    result_id: int,
    type_id: int,
    value: float,
    time: str | int = "2026-07-01T10:00:00",
    status: int = 0,
) -> bytes:
    """Build a stored result."""
    seconds = wall(time) if isinstance(time, str) else time
    return struct.pack("<HBBIf4x", result_id, type_id, status, seconds, value)


class FakePoolLab:
    """The device and the radio around it."""

    client_class: type[FakeClient]

    def __init__(self) -> None:
        """Initialize a device that is switched off."""
        self.info: BluetoothServiceInfoBleak | None = None
        self.records: list[bytes] = []
        self.oem_id = 1
        self.firmware = 105
        self.battery = 87
        self.device_time: int = wall("2026-07-01T12:00:00")
        self.unit = 0
        self.contrast = 28
        self.result_code = 1
        # Set by SET_UNIT; the display follows at a restart.
        self.chosen_unit = 0

        self.frames: list[bytes] = []
        self.connections = 0
        self.open_connections = 0
        self.most_open_connections = 0
        self.connect_error: Exception | None = None
        self.on_connect: Callable[[], Any] | None = None
        # By command: raise it at the write, "silent" for no answer, bytes for that answer.
        self.trouble: dict[int, Exception | str | bytes] = {}
        # By command: seconds until the answer; the device works one command at a time.
        self.delays: dict[int, float] = {}
        # Raised once: at "connect", at "notify", at the write of a command, or, for
        # ("answer", command), when its response is read.
        self.fail_once: dict[int | str | tuple[str, int], Exception] = {}
        self.connect_options: dict[str, Any] = {}
        self.client: FakeClient | None = None

    def switch_on(self, rssi: int = -60) -> None:
        """Start advertising."""
        self.info = make_service_info(ADDRESS, rssi=rssi)

    def switch_off(self) -> None:
        """Stop advertising."""
        self.info = None

    @property
    def commands(self) -> list[int]:
        """Return the commands that were received."""
        return [frame[1] for frame in self.frames]

    async def connect(
        self, client_class: type, ble_device: Any, name: str, **kwargs: Any
    ) -> FakeClient:
        """Stand in for establish_connection."""
        self.connect_options = kwargs
        await asyncio.sleep(0)
        if self.on_connect:
            await self.on_connect()
        if self.connect_error:
            raise self.connect_error
        self.raise_once("connect")
        self.client = self.client_class(self, kwargs["disconnected_callback"])
        self.connections += 1
        self.open_connections += 1
        self.most_open_connections = max(
            self.most_open_connections, self.open_connections
        )
        return self.client

    def raise_once(self, moment: int | str | tuple[str, int]) -> None:
        """Fail if this is the moment for it."""
        if error := self.fail_once.pop(moment, None):
            raise error

    def answer(self, frame: bytes) -> bytes:
        """Execute a command."""
        preamble, command = struct.unpack_from("<BH", frame)
        assert preamble == 0xAB
        assert len(frame) <= 128
        body = b""
        if command == 0x01:
            body = struct.pack(
                "<HHHQ6sH",
                self.oem_id,
                self.firmware,
                len(self.records),
                self.device_time,
                bytes.fromhex(ADDRESS.replace(":", "")),
                self.battery,
            )
        elif command == 0x02:
            if self.result_code == 1:
                self.device_time = struct.unpack_from("<I", frame, 3)[0]
            body = bytes([self.result_code])
        elif command == 0x05:
            cell, half = struct.unpack_from("<HB", frame, 3)
            start = (cell * 2 + half) * 8
            body = b"".join(self.records[start : start + 8])
        elif command == 0x06:
            if self.result_code == 1:
                self.records = []
            body = bytes([self.result_code])
        elif command in (0x08, 0x09):
            level = self.contrast + (1 if command == 0x08 else -1)
            if 18 <= level <= 38:
                self.contrast = level
                body = struct.pack("<BH", 1, level)
            else:
                body = b"\x02"
        elif command == 0x0A:
            body = bytes([self.unit])
        elif command == 0x0B:
            self.chosen_unit = frame[3]
        return (b"\xab" + body).ljust(RESPONSE_LENGTH, b"\x00")


class FakeClient:
    """Bleak client of one connection."""

    def __init__(self, device: FakePoolLab, disconnected: Callable[[Any], None]):
        """Initialize an open connection."""
        self.device = device
        self.is_connected = True
        self._disconnected = disconnected
        self._notify: Callable[[Any, bytearray], None] | None = None
        self._response = b""
        self._busy_until = 0.0

    async def start_notify(self, uuid: str, callback: Any) -> None:
        """Subscribe."""
        assert uuid == "c2296c06-c7e0-4657-b42e-c8330826454c"
        self.device.raise_once("notify")
        self._notify = callback

    async def write_gatt_char(self, uuid: str, frame: bytes, response: bool) -> None:
        """Receive a command."""
        assert uuid == "91bfa536-3036-4901-8813-3635fced7b90"
        assert response
        assert self._notify, "notifications come first"
        if not self.is_connected:
            raise BleakError("not connected")
        self.device.frames.append(bytes(frame))
        await asyncio.sleep(0)
        command = frame[1]
        trouble = self.device.trouble.get(command)
        if isinstance(trouble, Exception):
            raise trouble
        self.device.raise_once(command)
        if command == 0x03:
            self.device.unit = self.device.chosen_unit
        if command in (0x03, 0x04):
            self.drop()
            return
        if trouble == "silent":
            return
        if trouble == "drop":
            asyncio.get_running_loop().call_soon(self.drop)
            return
        answer = trouble if isinstance(trouble, bytes) else self.device.answer(frame)
        loop = asyncio.get_running_loop()
        self._busy_until = max(loop.time(), self._busy_until) + self.device.delays.get(
            command, 0
        )
        loop.call_at(self._busy_until, self._respond, answer)

    def _respond(self, answer: bytes) -> None:
        """Make an answer ready, also when nobody waits for it any more."""
        self._response = answer
        if self.is_connected:
            assert self._notify
            # The content of the notification means nothing.
            self._notify(None, bytearray(b"\xff"))

    async def read_gatt_char(self, uuid: str) -> bytearray:
        """Return the response."""
        assert uuid == "2ff18b59-195d-4ee1-b78c-0cbde3eff9c2"
        if not self.is_connected:
            raise BleakError("not connected")
        self.device.raise_once(("answer", self.device.commands[-1]))
        return bytearray(self._response)

    def drop(self) -> None:
        """Lose the connection."""
        if self.is_connected:
            self.is_connected = False
            self.device.open_connections -= 1
            self._disconnected(self)

    async def disconnect(self) -> None:
        """Close the connection."""
        await asyncio.sleep(0)
        self.drop()


FakePoolLab.client_class = FakeClient
