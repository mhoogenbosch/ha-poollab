"""Commands and answers of the PoolLab 2.0 Bluetooth API.

Everything here is a pure function on bytes. The layouts come from the manufacturer's
"PoolLab2 BLE API Reference" of January 30, 2024; all integers are little-endian.

No error text holds bytes of an answer: one of them contains a cloud account name.
"""

from enum import IntEnum
import math
import re
import struct
from typing import Any, NamedTuple

from .protocol import ProtocolError, ReportedError

MAX_RESULTS = 1024
MAX_READ_LENGTH = 508

_RECORDS_PER_REQUEST = 20
_SIGNAL_LENGTH = 8
_STATUS_SUCCESS = 0x01
_STATUS_ERRORS = {
    0x02: "it does not know the command (status 0x02)",
    0x03: "it did not authorize the command (status 0x03)",
    0x04: "its battery is too low, charge it and try again (status 0x04)",
    0x05: "it rejected the parameters of the command (status 0x05)",
    0x06: "its database is read-only until it restarts (status 0x06)",
    0x40: "it is busy with an upgrade, try again when that is done (status 0x40)",
    0x41: "it is not in upgrade mode (status 0x41)",
    0x42: "its upgrade failed (status 0x42)",
}

_VOLTAGE = struct.Struct("<I")
# Firmware version, hardware revision, number of results, clock. Bytes 44 to 107 hold the
# name of the user's cloud account, so those are skipped and never become a value.
_QUICK_INFO = struct.Struct("<HB105xHQ")
_QUICK_INFO_LENGTH = 128
# Source ID, status, parameter ID, time, value; the rest is reserved.
_RECORD = struct.Struct("<xBH4xQf4x")
RECORD_SIZE = _RECORD.size

# For the diagnostics only, and the same warning: these are the parts that can be shown.
# Firmware version, hardware revision, OEM ID, database version, NVM version.
_INFO_START = struct.Struct("<HBBIH")
# Number of results, clock, seconds to dim and to switch off, number of sources.
_INFO_END = struct.Struct("<HQHH2xH2x")
_INFO_END_OFFSET = 108
# In between: the serial number, other numbers and the cloud account.
_SERIAL = re.compile(rb"[ -~]{16}")
_SERIAL_END = 26
_ACCOUNT_OFFSET = 44
_RAW_RECORD = struct.Struct("<BBH4xQf4x")
# Longer than any row of readable characters that the numbers can form by chance.
_TEXT = re.compile(rb"[ -~]{7}")


class Command(IntEnum):
    """Commands. All of them only read; the integration changes nothing on a 2.0."""

    GET_BATTERY_VOLTAGE = 0x03
    GET_QUICK_INFO = 0x04
    GET_MEASUREMENTS = 0x21


class AnswerType(IntEnum):
    """What a notification announces."""

    EXTENDED = 0x41  # The data is in the notification itself.
    READMISO = 0x42  # The data is to be read, with its length in the notification.


_ANSWER_TYPES = {
    Command.GET_BATTERY_VOLTAGE: AnswerType.EXTENDED,
    Command.GET_QUICK_INFO: AnswerType.READMISO,
    Command.GET_MEASUREMENTS: AnswerType.READMISO,
}


class QuickInfo(NamedTuple):
    """What we use of the answer to GET_QUICK_INFO."""

    firmware: int
    hardware: int
    result_count: int
    utc_seconds: int


class Record(NamedTuple):
    """One stored measurement result."""

    status: int
    parameter_id: int
    utc_seconds: int
    value: float


def build_frame(command: Command, parameters: bytes = b"") -> bytes:
    """Build a command frame."""
    return bytes([command]) + parameters


def measurement_requests(result_count: int) -> list[tuple[int, int]]:
    """Return the offsets and sizes in bytes that fetch every stored result."""
    total = result_count * _RECORD.size
    step = _RECORDS_PER_REQUEST * _RECORD.size
    return [(offset, min(step, total - offset)) for offset in range(0, total, step)]


def measurements_parameters(offset: int, size: int) -> bytes:
    """Build the parameters of GET_MEASUREMENTS."""
    return struct.pack("<II", offset, size)


def parse_signal(command: Command, signal: bytes) -> bytes | int:
    """Check a notification; return its data, or the length of the data to read."""
    if len(signal) < _SIGNAL_LENGTH:
        raise ProtocolError(f"notification of {len(signal)} bytes is too short")
    answer_type, status = signal[:2]
    # First the status: nothing says that an error has the usual type.
    if status != _STATUS_SUCCESS:
        reason = _STATUS_ERRORS.get(status, f"unknown status 0x{status:02x}")
        raise ReportedError(f"the PoolLab refused {command.name}: {reason}")
    if answer_type != _ANSWER_TYPES[command]:
        raise ProtocolError(f"answer of type 0x{answer_type:02x} to {command.name}")
    if answer_type == AnswerType.EXTENDED:
        return signal[2:_SIGNAL_LENGTH]
    length = int.from_bytes(signal[2:4], "little")
    if length > MAX_READ_LENGTH:
        raise ProtocolError(f"answer of {length} bytes to {command.name} is too long")
    return length


def parse_voltage(data: bytes) -> int:
    """Parse the answer to GET_BATTERY_VOLTAGE into millivolts."""
    (millivolts,) = _VOLTAGE.unpack_from(data)
    return int(millivolts)


def parse_quick_info(data: bytes) -> QuickInfo:
    """Parse the answer to GET_QUICK_INFO."""
    if len(data) < _QUICK_INFO_LENGTH:
        raise ProtocolError(f"device info of {len(data)} bytes is too short")
    info = QuickInfo(*_QUICK_INFO.unpack_from(data))
    # The layout in the documentation is hard to read here, so do not trust it blindly.
    if info.result_count > MAX_RESULTS:
        raise ProtocolError(f"impossible number of results: {info.result_count}")
    return info


def parse_measurements(data: bytes, asked: int) -> list[Record]:
    """Parse one answer to GET_MEASUREMENTS, leaving out empty and unusable records."""
    if len(data) != asked:
        raise ProtocolError(f"{len(data)} bytes of results instead of {asked}")
    return [
        record
        for fields in _RECORD.iter_unpack(data)
        # An empty record is all zeros, so it has parameter ID 0 as well.
        if (record := Record(*fields)).parameter_id and math.isfinite(record.value)
    ]


def looks_like_text(data: bytes) -> bool:
    """Tell whether there is text in data that should only hold numbers.

    If the layout is not what the documentation says, or an answer is left from an earlier
    command, this keeps the name of the cloud account out of the diagnostics.
    """
    return _TEXT.search(data) is not None


def quick_info_parts(data: bytes) -> tuple[bytes, bytes] | None:
    """Return the two parts of GET_QUICK_INFO without personal data.

    None: withheld. The serial number has to be exactly where it belongs, or the layout is
    not as documented and a part could hold a piece of it or of the cloud account.
    """
    start = data[: _INFO_START.size]
    end = data[_INFO_END_OFFSET : _INFO_END_OFFSET + _INFO_END.size]
    if not _SERIAL.fullmatch(data[_INFO_START.size : _SERIAL_END]) or any(
        looks_like_text(part)
        for part in (start, data[_SERIAL_END:_ACCOUNT_OFFSET], end)
    ):
        return None
    return start, end


def decode_info_start(data: bytes) -> dict[str, Any]:
    """Name the numbers in the first part, if it is complete."""
    if len(data) != _INFO_START.size:
        return {}
    names = ("firmware", "hardware", "oem_id", "database", "nvm")
    return dict(zip(names, _INFO_START.unpack(data), strict=True))


def decode_info_end(data: bytes) -> dict[str, Any]:
    """Name the numbers in the last part, if it is complete."""
    if len(data) != _INFO_END.size:
        return {}
    names = ("result_count", "seconds", "auto_dim", "auto_off", "sources")
    return dict(zip(names, _INFO_END.unpack(data), strict=True))


def decode_record(data: bytes) -> dict[str, Any]:
    """Name the numbers in a record."""
    names = ("source_id", "status", "parameter_id", "seconds", "value")
    return dict(zip(names, _RAW_RECORD.unpack(data), strict=True))


def describe_signal(command: Command, signal: bytes) -> dict[str, Any]:
    """Name the header of a notification, also of a wrong one."""
    return {
        "command": command.name,
        "notification_length": len(signal),
        "type": signal[:1].hex(),
        "status": signal[1:2].hex(),
        "length": int.from_bytes(signal[2:4], "little")
        if signal[:1] == bytes([AnswerType.READMISO])
        else None,
    }
