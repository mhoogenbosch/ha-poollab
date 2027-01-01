"""What one attempt to read a PoolLab 2.0 collected, for the diagnostics download.

The user puts that file on the internet, so this works with a list of what is allowed in.
Nothing else of an answer is kept: one of them holds a serial number and the name of the
user's cloud account.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .protocol2 import RECORD_SIZE, looks_like_text, quick_info_parts

PROXY = "proxy"
LOCAL_ADAPTER = "local adapter"


@dataclass
class ReadReport:
    """It is filled along the way, so after a failure it has what came before that."""

    started_at: datetime
    received_via: str | None
    mtu: int | None = None
    services: list[str] = field(default_factory=list)
    characteristics: list[dict[str, Any]] = field(default_factory=list)
    write_characteristic: str | None = None
    # Seconds per step.
    durations: dict[str, float] = field(default_factory=dict)
    failed_step: str | None = None
    exception: str | None = None
    # Of every answer: command, type, status and length.
    answers: list[dict[str, Any]] = field(default_factory=list)
    millivolts: int | None = None
    quick_info_at: datetime | None = None
    # The two allowed parts; None: withheld, when there is a time.
    quick_info: tuple[bytes, bytes] | None = None
    # Position in the memory and the record itself.
    results: list[tuple[int, bytes]] = field(default_factory=list)
    results_withheld: int = 0

    def take_quick_info(self, data: bytes, at: datetime) -> None:
        """Keep the two allowed parts of the device info."""
        self.quick_info_at = at
        self.quick_info = quick_info_parts(data)

    def take_results(self, offset: int, data: bytes) -> None:
        """Keep the records, unless the answer is not what we think it is."""
        count = len(data) // RECORD_SIZE
        if looks_like_text(data):
            self.results_withheld += count
            return
        self.results += [
            (
                offset // RECORD_SIZE + index,
                data[index * RECORD_SIZE : (index + 1) * RECORD_SIZE],
            )
            for index in range(count)
        ]
