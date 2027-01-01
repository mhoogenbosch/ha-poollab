"""Frames and responses of the PoolLab 1.0 Bluetooth API, version 2.

Everything here is a pure function on bytes. The layouts come from the manufacturer's
interface documentation; all integers are little-endian.
"""

from enum import IntEnum
import math
import struct
from typing import NamedTuple

PREAMBLE = 0xAB
# Longer frames are allowed (up to 128 bytes), but the device handles short ones faster.
FRAME_LENGTH = 7

RESULT_OK = 0x01
RESULT_ERROR = 0x02

MAX_RESULTS = 256
RECORDS_PER_HALF_CELL = 8
MAX_HALF_CELLS = MAX_RESULTS // RECORDS_PER_HALF_CELL

UNIT_MODES = ("ppm", "mg/L")  # The position is the value on the wire.

# Active ID, firmware version, result count, device time, MAC address, battery level.
_INFO = struct.Struct("<HHHQ6xH")
# Result ID, type, status, time, value, reserved.
_RECORD = struct.Struct("<HBBIf4x")


class Command(IntEnum):
    """Command IDs."""

    GET_INFO = 0x0001
    SET_TIME = 0x0002
    RESET_DEVICE = 0x0003
    SLEEP_DEVICE = 0x0004
    GET_MEASURES = 0x0005
    RESET_MEASURES = 0x0006
    CONTRAST_PLUS = 0x0008
    CONTRAST_MINUS = 0x0009
    GET_UNIT = 0x000A
    SET_UNIT = 0x000B


class ProtocolError(Exception):
    """The device sent something that is not a valid response."""


class ReportedError(ProtocolError):
    """Like its parent, with a text that by itself tells the user what is wrong."""


class DeviceInfo(NamedTuple):
    """Response to GET_INFO."""

    oem_id: int
    firmware: int
    result_count: int
    device_seconds: int
    battery: int


class Record(NamedTuple):
    """One stored measurement result."""

    result_id: int
    type_id: int
    status: int
    device_seconds: int
    value: float


def build_frame(command: Command, parameters: bytes = b"") -> bytes:
    """Build a command frame, padded with zeros."""
    frame = struct.pack("<BH", PREAMBLE, command) + parameters
    return frame.ljust(FRAME_LENGTH, b"\x00")


def set_time_frame(device_seconds: int) -> bytes:
    """Build the frame that sets the device clock."""
    return build_frame(Command.SET_TIME, struct.pack("<I", device_seconds))


def set_unit_frame(unit: str) -> bytes:
    """Build the frame that sets the unit on the display."""
    return build_frame(Command.SET_UNIT, bytes([UNIT_MODES.index(unit)]))


def get_measures_frames(result_count: int) -> list[bytes]:
    """Build the frames that fetch every half cell in use, oldest cell first."""
    half_cells = min(math.ceil(result_count / RECORDS_PER_HALF_CELL), MAX_HALF_CELLS)
    return [
        build_frame(Command.GET_MEASURES, struct.pack("<HB", *divmod(index, 2)))
        for index in range(half_cells)
    ]


def _payload(response: bytes, length: int) -> bytes:
    """Check the preamble and return the given number of bytes after it."""
    if len(response) < length + 1:
        raise ProtocolError(f"response of {len(response)} bytes is too short")
    if response[0] != PREAMBLE:
        raise ProtocolError(f"response starts with 0x{response[0]:02x}")
    return response[1 : length + 1]


def parse_info(response: bytes) -> DeviceInfo:
    """Parse the response to GET_INFO."""
    return DeviceInfo(*_INFO.unpack(_payload(response, _INFO.size)))


def parse_unit(response: bytes) -> str | None:
    """Parse the response to GET_UNIT; None for a mode we do not know."""
    mode = _payload(response, 1)[0]
    return UNIT_MODES[mode] if mode < len(UNIT_MODES) else None


def parse_result_code(response: bytes) -> int:
    """Parse the result code of SET_TIME and RESET_MEASURES."""
    return _payload(response, 1)[0]


def parse_contrast(response: bytes) -> tuple[int, int]:
    """Parse the response to a contrast step into a result code and a level."""
    code, level = struct.unpack("<BH", _payload(response, 3))
    return code, level


def parse_measures(response: bytes) -> list[Record]:
    """Parse one half cell, leaving out empty and unusable records."""
    payload = _payload(response, _RECORD.size * RECORDS_PER_HALF_CELL)
    records = []
    for offset in range(0, len(payload), _RECORD.size):
        raw = payload[offset : offset + _RECORD.size]
        if not any(raw):
            continue
        record = Record(*_RECORD.unpack(raw))
        # Seen on hardware: a record can hold NaN or infinity.
        if math.isfinite(record.value):
            records.append(record)
    return records
