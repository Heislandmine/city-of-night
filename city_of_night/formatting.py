from decimal import ROUND_HALF_UP, Decimal


def number(value: float, places: int = 2) -> str:
    rounded = Decimal(str(value)).quantize(
        Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP
    )
    return format(rounded, "f").rstrip("0").rstrip(".") if rounded else "0"


def signed(value: float, places: int = 2) -> str:
    return ("+" if value > 0 else "") + number(value, places)
