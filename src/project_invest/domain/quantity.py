from decimal import Decimal, ROUND_FLOOR
from math import isfinite


def floor_quantity(value: float, step: float) -> float:
    if not isfinite(value) or not isfinite(step) or step <= 0:
        raise ValueError("Quantity must be finite and the step must be finite and positive")
    return float(
        (Decimal(str(max(0, value))) / Decimal(str(step))).to_integral_value(
            rounding=ROUND_FLOOR
        )
        * Decimal(str(step))
    )
