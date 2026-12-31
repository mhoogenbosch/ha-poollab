"""Frames and responses, byte for byte."""

import math
import struct

import pytest

from custom_components.poollab_local.protocol import (
    Command,
    DeviceInfo,
    ProtocolError,
    build_frame,
    get_measures_frames,
    parse_contrast,
    parse_info,
    parse_measures,
    parse_unit,
    set_time_frame,
    set_unit_frame,
)
from tests.fakes import record


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (Command.GET_INFO, "ab 01 00 00 00 00 00"),
        (Command.RESET_DEVICE, "ab 03 00 00 00 00 00"),
        (Command.SLEEP_DEVICE, "ab 04 00 00 00 00 00"),
        (Command.RESET_MEASURES, "ab 06 00 00 00 00 00"),
        (Command.CONTRAST_PLUS, "ab 08 00 00 00 00 00"),
        (Command.CONTRAST_MINUS, "ab 09 00 00 00 00 00"),
        (Command.GET_UNIT, "ab 0a 00 00 00 00 00"),
    ],
)
def test_frames_without_parameters(command: Command, expected: str) -> None:
    """Commands are the preamble, a 16-bit ID and zeros."""
    assert build_frame(command) == bytes.fromhex(expected)


def test_frames_with_parameters() -> None:
    """Parameters are little-endian."""
    assert set_time_frame(0x12345678) == bytes.fromhex("ab 02 00 78 56 34 12")
    assert set_unit_frame("ppm") == bytes.fromhex("ab 0b 00 00 00 00 00")
    assert set_unit_frame("mg/L") == bytes.fromhex("ab 0b 00 01 00 00 00")


@pytest.mark.parametrize(
    ("count", "half_cells"),
    [(0, 0), (1, 1), (7, 1), (8, 1), (9, 2), (16, 2), (17, 3), (256, 32), (999, 32)],
)
def test_number_of_half_cells(count: int, half_cells: int) -> None:
    """Only half cells in use are fetched, 32 at most."""
    assert len(get_measures_frames(count)) == half_cells


def test_half_cell_order() -> None:
    """The lower half of a cell comes before the upper half."""
    frames = get_measures_frames(256)
    assert frames[0] == bytes.fromhex("ab 05 00 00 00 00 00")
    assert frames[1] == bytes.fromhex("ab 05 00 00 00 01 00")
    assert frames[2] == bytes.fromhex("ab 05 00 01 00 00 00")
    assert frames[31] == bytes.fromhex("ab 05 00 0f 00 01 00")


def test_parse_info() -> None:
    """The fields sit where page 9 puts them."""
    response = bytes.fromhex(
        "ab 0300 6900 0b00 78563412 00000000 00a050123456 5700"
    ).ljust(250, b"\x00")
    assert parse_info(response) == DeviceInfo(3, 105, 11, 0x12345678, 87)


def test_parse_measures() -> None:
    """Empty records and non-finite values are left out."""
    good = bytes.fromhex("0102 08 01 78563412 0000c03f 00000000")
    response = b"\xab" + b"".join(
        [good, bytes(16), record(5, 9, math.nan), record(6, 9, math.inf)]
    )
    assert parse_measures(response.ljust(250, b"\x00")) == [
        (0x0201, 8, 1, 0x12345678, 1.5)
    ]


def test_record_is_only_empty_when_all_bytes_are_zero() -> None:
    """A reserved byte is enough to make a record count."""
    response = b"\xab" + bytes(15) + b"\x01"
    assert parse_measures(response.ljust(250, b"\x00")) == [(0, 0, 0, 0, 0.0)]


def test_parse_unit_and_contrast() -> None:
    """The unit is in B1, the contrast level in B2 and B3."""
    assert parse_unit(b"\xab\x00") == "ppm"
    assert parse_unit(b"\xab\x01") == "mg/L"
    assert parse_unit(b"\xab\x07") is None
    assert parse_contrast(b"\xab\x01\x1c\x00") == (1, 28)


@pytest.mark.parametrize("response", [b"", b"\xab", b"\xab" * 22, bytes(250)])
def test_bad_response(response: bytes) -> None:
    """Too short or without preamble is an error."""
    with pytest.raises(ProtocolError):
        parse_info(response)


def test_measures_too_short() -> None:
    """Half a response is an error too."""
    with pytest.raises(ProtocolError):
        parse_measures(b"\xab" + struct.pack("<120x"))
