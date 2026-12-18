"""Discount percentage derived from the current regular and sale prices."""

from decimal import Decimal, InvalidOperation, ROUND_FLOOR


def calculate_discount_percentage(regular_price, sale_price):
    if sale_price is None or sale_price == "":
        return None

    try:
        regular = Decimal(str(regular_price))
        sale = Decimal(str(sale_price))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Indica precios válidos para calcular la rebaja.") from None

    if not regular.is_finite() or regular <= 0:
        raise ValueError("El precio habitual debe ser positivo para aplicar una rebaja.")
    if not sale.is_finite() or sale <= 0 or sale >= regular:
        raise ValueError("El precio rebajado debe ser positivo e inferior al habitual.")

    return int(((regular - sale) * 100 / regular).to_integral_value(rounding=ROUND_FLOOR))
