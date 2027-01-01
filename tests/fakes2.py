"""A PoolLab 2.0 that answers as the API documentation says."""

import asyncio
from datetime import UTC, datetime
import struct
from types import SimpleNamespace
from typing import Any

from bleak.exc import BleakError

from tests.common import make_service_info
from tests.fakes import ADDRESS, FakeClient, FakePoolLab

SERVICE = "593fae78-d97c-438d-92e4-fc082b5ec218"
MOSI = "79989c85-b98e-4a73-a3aa-ba95e55e5eed"
MISO_CMD = "0304b80f-ff49-4d59-9b7a-6c53f716c959"
MISO_SIG = "4e1765d2-8517-4a6a-a8a1-39d8fcbbd40c"
ACCOUNT = "someone.private@example.com"
# The only commands that may ever be sent.
READ_ONLY = {0x03, 0x04, 0x21}


def utc(text: str) -> int:
    """Return a time as the device stores it."""
    return round(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


def record2(
    parameter_id: int,
    value: float,
    time: str | int = "2026-07-01T08:00:00",
    status: int = 0,
) -> bytes:
    """Build a stored result of 24 bytes."""
    seconds = utc(time) if isinstance(time, str) else time
    return struct.pack("<BBH4xQf4x", 3, status, parameter_id, seconds, value)


def characteristic(uuid: str, *properties: str) -> SimpleNamespace:
    """Build a GATT characteristic."""
    return SimpleNamespace(uuid=uuid, properties=list(properties))


class FakePoolLab2(FakePoolLab):
    """The device and the radio around it."""

    def __init__(self) -> None:
        """Initialize a device that is switched off."""
        super().__init__()
        self.firmware = 7
        self.millivolts = 3900
        self.device_time = utc("2026-07-01T10:00:00")
        self.result_count: int | None = None
        # By command: a status instead of an answer.
        self.status: dict[int, int] = {}
        # By command: this notification instead of the usual one.
        self.signals: dict[int, bytes] = {}
        self.service_uuid = SERVICE
        self.characteristics = [
            characteristic(MISO_CMD, "read", "write"),
            characteristic(MISO_SIG, "read", "notify"),
            characteristic(MOSI, "write", "write-without-response"),
        ]

    def switch_on(self, rssi: int = -60) -> None:
        """Start advertising."""
        self.info = make_service_info(
            ADDRESS, name="PoolLab2", service_uuids=(), rssi=rssi
        )

    @property
    def commands(self) -> list[int]:
        """Return the commands that were received."""
        return [frame[0] for frame in self.frames]

    def quick_info(self) -> bytes:
        """Build the 128 bytes of GET_QUICK_INFO from the drawing, field by field."""
        count = len(self.records) if self.result_count is None else self.result_count
        info = bytearray(128)
        info[0:2] = self.firmware.to_bytes(2, "little")
        info[2] = 1  # Hardware revision
        info[3] = 9  # OEM ID
        info[4:8] = (77).to_bytes(4, "little")  # Database version
        info[10:26] = b"SERIAL0123456789"
        info[44:108] = ACCOUNT.encode().ljust(64, b"\x00")
        info[108:110] = count.to_bytes(2, "little")
        info[110:118] = self.device_time.to_bytes(8, "little")
        info[118:128] = b"\xff" * 10
        return bytes(info)

    def answer(self, frame: bytes) -> bytes:
        """Return the data to read after a command."""
        if frame[0] == 0x04:
            return self.quick_info()
        offset, size = struct.unpack("<II", frame[1:])
        assert 1 <= size <= 480
        assert offset + size <= 24576
        return b"".join(self.records)[offset : offset + size]


class FakeServices(list[SimpleNamespace]):
    """The GATT services."""

    def get_service(self, uuid: str) -> SimpleNamespace | None:
        """Return the service with a UUID."""
        return next((service for service in self if service.uuid == uuid), None)


class FakeClient2(FakeClient):
    """Bleak client of one connection."""

    device: FakePoolLab2
    _memory = b""
    mtu_size = 247

    @property
    def services(self) -> Any:
        """Return the GATT services."""
        return FakeServices(
            [
                SimpleNamespace(uuid="generic", characteristics=[]),
                SimpleNamespace(
                    uuid=self.device.service_uuid,
                    characteristics=self.device.characteristics,
                ),
            ]
        )

    async def start_notify(self, uuid: str, callback: Any) -> None:
        """Subscribe."""
        assert uuid == MISO_SIG
        self.device.raise_once("notify")
        self._notify = callback

    async def write_gatt_char(self, uuid: str, frame: bytes, response: bool) -> None:
        """Receive a command."""
        assert uuid == MOSI
        (mosi,) = (item for item in self.device.characteristics if item.uuid == MOSI)
        assert response == ("write" in mosi.properties)
        assert self._notify, "notifications come first"
        command = frame[0]
        assert command in READ_ONLY
        self.device.frames.append(bytes(frame))
        await asyncio.sleep(0)
        trouble = self.device.trouble.get(command)
        if isinstance(trouble, Exception):
            raise trouble
        self.device.raise_once(command)
        if trouble == "silent":
            return
        loop = asyncio.get_running_loop()
        if trouble == "drop":
            loop.call_soon(self.drop)
            return
        signal = self._execute(frame, trouble)
        loop.call_later(self.device.delays.get(command, 0), self._signal, signal)

    def _execute(self, frame: bytes, answer: bytes | str | None) -> bytes:
        """Execute a command and return the notification."""
        command = frame[0]
        if command in self.device.signals:
            return self.device.signals[command]
        if status := self.device.status.get(command):
            return bytes([0x40, status]).ljust(8, b"\x00")
        if command == 0x03:
            return struct.pack("<BBI2x", 0x41, 1, self.device.millivolts)
        data = self.device.answer(frame)
        # The characteristic is 508 bytes wide, and what was there before stays.
        self._memory = data + self._memory[len(data) :].ljust(508 - len(data), b"\x00")
        if isinstance(answer, bytes):
            self._memory = answer
        return struct.pack("<BBH4x", 0x42, 1, len(data))

    def _signal(self, signal: bytes) -> None:
        """Send a notification."""
        if self.is_connected:
            assert self._notify
            self._notify(None, bytearray(signal))

    async def read_gatt_char(self, uuid: str) -> bytearray:
        """Return the data of the last answer."""
        assert uuid == MISO_CMD
        if not self.is_connected:
            raise BleakError("not connected")
        self.device.raise_once(("answer", self.device.commands[-1]))
        return bytearray(self._memory)


FakePoolLab2.client_class = FakeClient2
