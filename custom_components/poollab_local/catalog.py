"""What the PoolLab 1.0 can measure, its brand names and the target ranges.

From pages 21 to 23 of the API documentation. Where the user manual differs, it wins.
"""

from collections.abc import Mapping
from math import isfinite
from typing import NamedTuple


class MeasureType(NamedTuple):
    """Properties of a measurement type."""

    range_min: float
    range_max: float
    decimals: int
    is_ph: bool = False


class Target(NamedTuple):
    """Target range of a parameter."""

    key: str
    low: float
    high: float


TOTAL_CHLORINE = 1
FREE_CHLORINE = 8
CHLORINE_PAIRS = ((FREE_CHLORINE, TOTAL_CHLORINE),)

MEASURE_TYPES = {
    # Manual p. 32. The 0.60 in the API documentation cannot be right.
    TOTAL_CHLORINE: MeasureType(0, 8.0, 2),
    2: MeasureType(0, 4.0, 2),  # Ozone
    3: MeasureType(0, 11.4, 1),  # Chlorine dioxide
    5: MeasureType(0, 30, 1),  # Active oxygen
    6: MeasureType(0, 13.5, 1),  # Bromine
    7: MeasureType(0, 2.9, 2),  # Hydrogen peroxide
    FREE_CHLORINE: MeasureType(0, 6.0, 2),
    9: MeasureType(6.5, 8.4, 2, is_ph=True),
    10: MeasureType(
        0, 200, 0
    ),  # Total alkalinity; manual p. 22, API documentation: 300
    11: MeasureType(0, 160, 0),  # Cyanuric acid
    12: MeasureType(0, 200, 0),  # Hydrogen peroxide HR
    13: MeasureType(0, 500, 1),  # Total hardness HR
    14: MeasureType(0, 200, 1),  # Isothiazolinone
    15: MeasureType(0, 1.65, 2),  # Nitrite LR
    16: MeasureType(0, 50, 1),  # Nitrate
    17: MeasureType(0, 1.5, 2),  # Phosphate
    18: MeasureType(0, 1.0, 2),  # Iron LR
    19: MeasureType(0, 10, 2),  # Dissolved oxygen
    20: MeasureType(0, 1.3, 2),  # Ammonia
    21: MeasureType(0, 6.0, 2),  # Silica
    22: MeasureType(0, 5.0, 2),  # Copper
    23: MeasureType(0, 500, 0),  # Calcium
    24: MeasureType(0, 4.0, 2),  # Ozone in presence of chlorine
    25: MeasureType(0, 100, 0),  # Magnesium
    26: MeasureType(0.8, 12, 1),  # Potassium
    27: MeasureType(8.0, 9.3, 2, is_ph=True),  # HR
    28: MeasureType(5.2, 6.8, 2, is_ph=True),  # LR
    29: MeasureType(8.0, 9.3, 2, is_ph=True),  # HR, saltwater
    30: MeasureType(8.0, 9.3, 2, is_ph=True),  # HR, seawater
    31: MeasureType(5.2, 6.8, 2, is_ph=True),  # LR, saltwater
    32: MeasureType(5.2, 6.8, 2, is_ph=True),  # LR, seawater
    33: MeasureType(6.5, 8.4, 2, is_ph=True),  # MR, saltwater
    34: MeasureType(6.5, 8.4, 2, is_ph=True),  # MR, seawater
    35: MeasureType(0, 200, 0),  # Total hardness
    36: MeasureType(6.5, 8.4, 2, is_ph=True),  # MR
    37: MeasureType(0, 21.47, 2),  # Iodine
    38: MeasureType(0, 2.51, 2),  # Urea
    39: MeasureType(5, 60, 0),  # PHMB
    40: MeasureType(0, 200, 0),  # Total alkalinity, seawater
    41: MeasureType(0.03, 8.0, 2),  # Total chlorine, liquid
    42: MeasureType(0, 4.07, 2),  # Ozone, liquid
    43: MeasureType(0, 11.42, 2),  # Chlorine dioxide, liquid
    44: MeasureType(0, 30, 1),  # Active oxygen, liquid
    45: MeasureType(0, 13.55, 1),  # Bromine, liquid
    46: MeasureType(0, 2.9, 2),  # Hydrogen peroxide, liquid
    47: MeasureType(0.03, 8.0, 2),  # Free chlorine, liquid
    48: MeasureType(6.5, 8.4, 2, is_ph=True),  # Liquid
    49: MeasureType(0, 4.07, 2),  # Ozone in presence of chlorine, liquid
}

DEFAULT_MODEL = "PoolLab 1.0"

# The IDs that are missing here are internal versions.
OEM_MODELS = {
    1: DEFAULT_MODEL,
    2: "9-in-1 Multitest",
    3: "ISOLab 1.0",
    4: "Aquaviva",
    5: "FinWell Pro",
    7: "FOLKPOOL",
    11: "Poolsana",
    12: "Dutrion",
    13: "SPC",
    14: "Steinbach",
    16: "Evolution",
}

DEFAULT_TARGETS = {
    FREE_CHLORINE: Target("free_chlorine", 1.0, 3.0),
    TOTAL_CHLORINE: Target("total_chlorine", 1.0, 3.0),
    6: Target("bromine", 2.0, 4.0),
    9: Target("ph", 7.0, 7.4),
    10: Target("alkalinity", 80, 120),
    11: Target("cyanuric_acid", 30, 50),
    35: Target("hardness", 200, 400),
}


def _as_range(bounds: object) -> tuple[float, float] | None:
    """Return stored options as a range; None when they do not hold a usable one."""
    match bounds:
        case [int() | float() as low, int() | float() as high] if (
            bool not in (type(low), type(high))  # In Python a bool is an int.
            and isfinite(low)
            and isfinite(high)
            and low < high
        ):
            return low, high
    return None


def targets_with(
    saved: object, defaults: Mapping[int, Target] = DEFAULT_TARGETS
) -> dict[int, Target]:
    """Return the target ranges by type, with the usable ones the user saved.

    Stored options can come from an earlier version or be edited by hand. A range that
    makes no sense gives the default for that parameter, and never an error.
    """
    ranges = saved if isinstance(saved, Mapping) else {}
    return {
        type_id: Target(target.key, *bounds)
        if (bounds := _as_range(ranges.get(target.key)))
        else target
        for type_id, target in defaults.items()
    }
