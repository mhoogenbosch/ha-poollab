"""What the PoolLab 2.0 can measure, its target ranges and its battery.

From the maker's list on https://poollab.org/v2/en/parameter-list.
"""

from itertools import pairwise

from .catalog import DEFAULT_TARGETS, MeasureType

FREE_CHLORINE = 321
FREE_CHLORINE_LIQUID = 322
TOTAL_CHLORINE = 325
TOTAL_CHLORINE_LIQUID = 326

# Free and total chlorine of the same test, first the one with tablets.
CHLORINE_PAIRS = (
    (FREE_CHLORINE, TOTAL_CHLORINE),
    (FREE_CHLORINE_LIQUID, TOTAL_CHLORINE_LIQUID),
)

PARAMETERS = {
    290: MeasureType(0, 200, 0),  # Total alkalinity, liquid
    312: MeasureType(0, 20.0, 2),  # Active oxygen
    313: MeasureType(0, 200, 0),  # Total alkalinity
    314: MeasureType(0, 0.3, 2),  # Aluminium
    315: MeasureType(0, 1.2, 2),  # Ammonia
    316: MeasureType(0, 13.0, 2),  # Bromine
    317: MeasureType(0, 9.0, 2),  # Bromine, liquid
    318: MeasureType(0, 500, 0),  # Calcium hardness
    319: MeasureType(0, 8.7, 2),  # Monochloramine
    320: MeasureType(0, 14.5, 2),  # Dichloramine
    FREE_CHLORINE: MeasureType(0, 6.0, 2),
    FREE_CHLORINE_LIQUID: MeasureType(0, 4.0, 2),
    323: MeasureType(0, 6.0, 2),  # Combined chlorine as the device works it out
    324: MeasureType(0, 4.0, 2),  # Same, liquid
    TOTAL_CHLORINE: MeasureType(0, 6.0, 2),
    TOTAL_CHLORINE_LIQUID: MeasureType(0, 4.0, 2),
    327: MeasureType(5, 200, 0),  # Chlorine HR (KI)
    328: MeasureType(0, 11.0, 2),  # Chlorine dioxide
    329: MeasureType(0, 7.5, 2),  # Chlorine dioxide, liquid
    330: MeasureType(0, 5.0, 2),  # Free copper
    331: MeasureType(0, 5.0, 2),  # Total copper
    332: MeasureType(0, 5.0, 2),  # Combined copper
    333: MeasureType(0, 100, 0),  # Cyanuric acid
    334: MeasureType(0, 2.4, 2),  # Hydrogen peroxide LR
    335: MeasureType(0, 180, 0),  # Hydrogen peroxide HR
    336: MeasureType(0, 1.0, 2),  # Iron
    337: MeasureType(1, 50, 0),  # Nitrate
    338: MeasureType(0, 1.5, 2),  # Nitrite
    339: MeasureType(0, 4.0, 2),  # Ozone
    340: MeasureType(0, 2.7, 2),  # Ozone, liquid
    341: MeasureType(6.5, 8.4, 2, is_ph=True),
    342: MeasureType(6.5, 8.4, 2, is_ph=True),  # Liquid
    343: MeasureType(5, 60, 0),  # PHMB
    344: MeasureType(0, 4.0, 2),  # Phosphate LR
    345: MeasureType(0, 80, 0),  # Phosphate HR
    346: MeasureType(0.7, 12.0, 1),  # Potassium
    347: MeasureType(5, 100, 0),  # Sulphate
    348: MeasureType(0, 500, 0),  # Total hardness
    349: MeasureType(0.1, 2.5, 2),  # Urea
    350: MeasureType(0, 1.0, 2),  # Zinc
    351: MeasureType(0, 6.0, 2),  # Free chlorine, chloramine test
}

# Parameters that measure the same share one target.
_TARGET_PARAMETERS = {
    "free_chlorine": (FREE_CHLORINE, FREE_CHLORINE_LIQUID, 351),
    "total_chlorine": (TOTAL_CHLORINE, TOTAL_CHLORINE_LIQUID),
    "bromine": (316, 317),
    "ph": (341, 342),
    "alkalinity": (313, 290),
    "cyanuric_acid": (333,),
    "hardness": (318,),
}

DEFAULT_TARGETS_2 = {
    parameter_id: target
    for target in DEFAULT_TARGETS.values()
    for parameter_id in _TARGET_PARAMETERS[target.key]
}

# Millivolts and percentage. This curve is our own, for a single lithium cell: the maker
# publishes none, and the device only tells the voltage.
_BATTERY_CURVE = (
    (3550, 0),
    (3700, 15),
    (3800, 45),
    (3900, 65),
    (4000, 80),
    (4100, 90),
    (4200, 100),
)
_BATTERY_STEP = 5
_MIN_PLAUSIBLE_VOLTAGE = 2500
_MAX_PLAUSIBLE_VOLTAGE = 5000


def is_plausible_voltage(millivolts: int) -> bool:
    """Tell whether this can be the voltage of the battery."""
    return _MIN_PLAUSIBLE_VOLTAGE <= millivolts <= _MAX_PLAUSIBLE_VOLTAGE


def battery_percentage(millivolts: int) -> int:
    """Estimate how full the battery is, in steps that do not suggest precision."""
    voltage = max(millivolts, _BATTERY_CURVE[0][0])
    for (low, low_percentage), (high, high_percentage) in pairwise(_BATTERY_CURVE):
        if voltage < high:
            part = (voltage - low) / (high - low)
            percentage = low_percentage + part * (high_percentage - low_percentage)
            return int(percentage / _BATTERY_STEP + 0.5) * _BATTERY_STEP
    # Above the curve it is probably charging: the maker expects up to 4600 mV.
    return 100
