from decimal import Decimal, ROUND_FLOOR


def floor_quantity(value: float, step: float) -> float:
    if step <= 0:
        raise ValueError("Quantity step must be positive")
    return float(
        (Decimal(str(max(0, value))) / Decimal(str(step))).to_integral_value(
            rounding=ROUND_FLOOR
        )
        * Decimal(str(step))
    )
