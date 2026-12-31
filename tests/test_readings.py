"""Choice of values, combined chlorine and advice."""

from datetime import UTC, datetime, timedelta
import re

import pytest

from custom_components.poollab_local.catalog import (
    DEFAULT_TARGETS,
    MEASURE_TYPES,
    targets_with,
)
from custom_components.poollab_local.protocol import Record
from custom_components.poollab_local.readings import (
    CombinedChlorine,
    Measured,
    Reading,
    Skipped,
    chlorine_advice,
    combined_chlorine,
    last_measurement,
    measured_range_status,
    range_status,
    readings_by_type,
)
from tests.fakes import wall

NOW = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
TEN = datetime(2026, 7, 1, 10, 0, tzinfo=UTC)


def rec(
    result_id: int, value: float, status: int = 0, type_id: int = 8, minute: int = 0
) -> Record:
    """Build a record at 10:00 plus some minutes."""
    return Record(
        result_id, type_id, status, wall("2026-07-01T10:00:00") + minute * 60, value
    )


def read(*records: Record, type_id: int = 8) -> Reading:
    """Return the reading of one type."""
    return readings_by_type(list(records), UTC, NOW)[type_id]


def test_newest_by_id_not_by_time_or_order() -> None:
    """The result ID decides."""
    reading = read(rec(3, 1.5, minute=0), rec(2, 2.5, minute=30))
    assert reading == Reading(Measured(1.5, 3, TEN))


def test_id_wrap() -> None:
    """ID 2 comes after 65534."""
    reading = read(rec(65534, 1.0), rec(65535, 1.1), rec(1, 1.2), rec(2, 1.3))
    assert reading.value
    assert reading.value.measure_id == 2


@pytest.mark.parametrize(
    ("status", "reason"), [(1, "under_range"), (9, "unknown"), (255, "unknown")]
)
def test_skipped_when_newer(status: int, reason: str) -> None:
    """An unusable result does not replace the value."""
    reading = read(rec(1, 1.5), rec(2, 0.0, status, minute=5))
    assert reading == Reading(
        Measured(1.5, 1, TEN), Skipped(reason, TEN + timedelta(minutes=5))
    )


def test_skipped_when_older() -> None:
    """An unusable result before the value is not shown."""
    assert read(rec(1, 0.0, 1), rec(2, 1.5)).skipped is None
    # Also across the wrap.
    assert read(rec(65535, 0.0, 1), rec(0, 1.5)).skipped is None


def test_only_skipped() -> None:
    """Without a value the skipped reading is all there is."""
    assert read(rec(1, 0.0, 1)) == Reading(None, Skipped("under_range", TEN))


def test_over_range_is_clamped() -> None:
    """The 0.0 of the device becomes the top of the range."""
    assert read(rec(1, 1.5), rec(2, 0.0, 2)).value == Measured(
        6.0, 2, TEN, is_minimum=True
    )


def test_over_range_of_unknown_type() -> None:
    """Without a known range there is nothing to clamp to."""
    assert read(rec(1, 0.0, 2, type_id=77), type_id=77) == Reading(
        None, Skipped("over_range", TEN)
    )


def test_later_read_without_value_keeps_value() -> None:
    """After erasing, a failed test does not wipe the value from before."""
    old = Reading(Measured(1.5, 200, TEN))
    new = Reading(None, Skipped("under_range", NOW))
    assert old.updated_with(new) == Reading(old.value, new.skipped)
    fresh = Reading(Measured(2.0, 1, NOW))
    assert Reading(old.value, new.skipped).updated_with(fresh) == fresh


def test_last_measurement() -> None:
    """The newest record with a known time counts, skipped ones included."""
    records = [rec(1, 1.0), rec(2, 0.0, 1, minute=7), Record(3, 8, 0, 0, 1.0)]
    assert last_measurement(records, UTC, NOW) == TEN + timedelta(minutes=7)
    assert last_measurement([], UTC, NOW) is None


@pytest.mark.parametrize(
    ("value", "status"),
    [(6.99, "low"), (7.0, "ok"), (7.400000095, "ok"), (7.41, "high")],
)
def test_range_status(value: float, status: str) -> None:
    """The bounds are ok, 32-bit float noise included."""
    assert range_status(value, 7.0, 7.4, 2) == status


@pytest.mark.parametrize(
    ("value", "is_minimum", "status"),
    [
        (200, False, "ok"),
        (200, True, None),
        (150, True, None),
        (400, True, None),
        (401, True, "high"),
    ],
)
def test_range_status_of_a_minimum(
    value: float, is_minimum: bool, status: str | None
) -> None:
    """Over range is only known to be too high when the minimum is."""
    measured = Measured(value, 1, TEN, is_minimum)
    assert measured_range_status(measured, 200, 400, 0) == status


def chlorine(
    free: float = 1.0,
    total: float = 1.2,
    gap: timedelta = timedelta(),
    **changes: object,
) -> CombinedChlorine | str:
    """Work out combined chlorine."""
    return combined_chlorine(
        {
            8: Reading(Measured(free, 1, TEN)),
            1: Reading(Measured(total, 2, TEN + gap)),
            **changes.get("replace", {}),  # type: ignore[dict-item]
        }
    )


def test_combined_chlorine() -> None:
    """Total minus free, with the time of total."""
    assert chlorine(1.0, 1.9, timedelta(minutes=1)) == CombinedChlorine(
        0.9, 1.0, 1.9, TEN + timedelta(minutes=1)
    )
    noise = chlorine(1.2, 1.1)
    assert isinstance(noise, CombinedChlorine)
    assert noise.value == 0.0


@pytest.mark.parametrize("minutes", [-15, 15])
def test_pair_within_15_minutes(minutes: int) -> None:
    """Fifteen minutes is fine in both directions, a second more is not."""
    gap = timedelta(minutes=minutes)
    assert isinstance(chlorine(gap=gap), CombinedChlorine)
    assert isinstance(chlorine(gap=gap * (901 / 900)), str)


@pytest.mark.parametrize(
    "replaced",
    [
        {8: Reading()},
        {1: Reading()},
        {8: Reading(None, Skipped("under_range", TEN))},
        {8: Reading(Measured(6.0, 1, TEN, is_minimum=True))},
        {1: Reading(Measured(8.0, 1, TEN, is_minimum=True))},
        {8: Reading(Measured(1.0, 1, None))},
        {1: Reading(Measured(1.0, 1, None))},
        # A newer test that failed: the value is from before it.
        {8: Reading(Measured(1.0, 1, TEN), Skipped("under_range", NOW))},
        {1: Reading(Measured(1.9, 1, TEN), Skipped("unknown", NOW))},
    ],
)
def test_no_pair(replaced: dict[int, Reading]) -> None:
    """Without a trustworthy pair there is a reason instead of a value."""
    reason = chlorine(replace=replaced)
    assert isinstance(reason, str)
    assert chlorine_advice(reason, 1.0) == f"cannot tell - {reason}"


def test_advice() -> None:
    """The four sentences."""
    # 32-bit floats: 1.6 - 1.1 is a bit more than 0.5, but not above the limit.
    limit = chlorine(1.10000002384, 1.60000014305)
    assert isinstance(limit, CombinedChlorine)
    assert limit.value == 0.5
    assert (limit.free, limit.total) == (1.1, 1.6)
    assert chlorine_advice(limit, 1.0) == "no shocking needed"
    assert chlorine_advice(chlorine(1.0, 1.9), 1.0) == (
        "shock the pool - 0.90 ppm chloramines, above the 0.5 ppm target"
    )
    assert chlorine_advice(chlorine(0.3, 0.4), 1.0) == (
        "no shocking needed, but free chlorine is only 0.30 ppm - add chlorine"
    )
    assert chlorine_advice(chlorine(0.3, 0.4), 0.2) == "no shocking needed"


def test_catalog() -> None:
    """All 48 types, with the corrections from the manual."""
    assert set(MEASURE_TYPES) == set(range(1, 50)) - {4}
    assert MEASURE_TYPES[1].range_max == 8.0
    assert MEASURE_TYPES[10].range_max == 200
    assert {t for t, m in MEASURE_TYPES.items() if m.is_ph} == {
        9,
        *range(27, 35),
        36,
        48,
    }
    assert all(re.fullmatch("[a-z_]+", t.key) for t in DEFAULT_TARGETS.values())


def test_saved_targets() -> None:
    """Saved targets replace the default ones, the rest stays."""
    targets = targets_with({"ph": [7.1, 7.3]})
    assert targets[9][1:] == (7.1, 7.3)
    assert targets[8][1:] == (1.0, 3.0)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        [7.0],
        [7.0, 7.4, 8.0],
        ["7", "8"],
        [None, 7.4],
        [True, 7.4],
        [float("nan"), 7.4],
        [7.0, float("inf")],
        [7.4, 7.4],
        [7.4, 7.0],
        {"low": 7.0, "high": 7.4},
        "78",
        7,
    ],
)
def test_malformed_target(bad: object) -> None:
    """One bad range gives its default, the others are kept."""
    targets = targets_with({"ph": bad, "bromine": [1, 2]})
    assert targets[9] == DEFAULT_TARGETS[9]
    assert targets[6][1:] == (1, 2)


@pytest.mark.parametrize("bad", [None, [], "x", 3])
def test_malformed_targets(bad: object) -> None:
    """Anything but a mapping gives the defaults."""
    assert targets_with(bad) == DEFAULT_TARGETS
