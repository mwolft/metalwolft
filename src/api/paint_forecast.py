"""Read-only, approximate paint needs; actual stock changes only through movements."""

from decimal import Decimal, ROUND_CEILING


DEFAULT_LITERS_PER_UNIT = Decimal("0.600")
LITER = Decimal("0.001")


def paint_category(value):
    category = str(value or "").strip().casefold()
    return "imprimacion" if category in {"imprimación", "imprimacion"} else category


def forecast_paint(units, rate, stock, package_liters):
    rate = Decimal(rate)
    need = (Decimal(units) * rate).quantize(LITER)
    available = Decimal(stock).quantize(LITER)
    deficit = max(need - available, Decimal("0.000"))
    package = Decimal(package_liters)
    if package <= 0 or rate <= 0 or units < 0:
        raise ValueError("Invalid paint forecast inputs.")
    bottles = int((deficit / package).to_integral_value(rounding=ROUND_CEILING))
    coverage = Decimal("100") if not need else min(Decimal("100"), available * 100 / need)
    return {
        "needed": need, "available": available, "deficit": deficit,
        "bottles": bottles, "package_liters": package,
        "coverage_percent": int(coverage),
    }
