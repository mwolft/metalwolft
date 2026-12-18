"""Atomic updates to the existing regular product price."""

import math
from decimal import Decimal, InvalidOperation

from sqlalchemy import select

from api.models import Products
from api.product_discount import calculate_discount_percentage


class ProductPriceError(ValueError):
    pass


class ProductPriceConflict(ProductPriceError):
    pass


def _money(value, *, cents):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ProductPriceError("Indica un precio válido en euros.") from None
    try:
        finite_float = math.isfinite(float(amount))
    except (ValueError, OverflowError):
        finite_float = False
    if not amount.is_finite() or not finite_float or (cents and amount <= 0):
        raise ProductPriceError("El precio nuevo debe ser un importe positivo y finito.")
    if cents and amount * 100 != (amount * 100).to_integral_value():
        raise ProductPriceError("Utiliza como máximo dos decimales.")
    return amount


def save_regular_prices(session, changes):
    """Validate the whole batch before writing; caller rolls back on any error."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= 1000:
        raise ProductPriceError("Selecciona entre 1 y 1000 tarifas para guardar.")
    parsed = {}
    for change in changes:
        if not isinstance(change, dict):
            raise ProductPriceError("La solicitud de precios no es válida.")
        try:
            product_id = int(change.get("id"))
        except (TypeError, ValueError):
            raise ProductPriceError("El identificador de producto no es válido.") from None
        if product_id <= 0 or product_id in parsed:
            raise ProductPriceError("Hay productos duplicados o no válidos.")
        parsed[product_id] = (
            _money(change.get("original"), cents=False),
            _money(change.get("price"), cents=True),
        )

    products = session.execute(
        select(Products).where(Products.id.in_(parsed)).order_by(Products.id).with_for_update()
    ).scalars().all()
    if len(products) != len(parsed):
        raise ProductPriceError("Algún producto ya no existe. Recarga la tabla.")
    percentages = {}
    for product in products:
        original, price = parsed[product.id]
        if Decimal(str(product.precio)) != original:
            raise ProductPriceConflict("Una tarifa cambió en otra sesión. Recarga la tabla antes de guardar.")
        if product.precio_rebajado and price <= Decimal(str(product.precio_rebajado)):
            raise ProductPriceError(
                "El precio habitual debe superar el precio rebajado activo. Revisa ese producto en la vista completa."
            )
        try:
            percentages[product.id] = calculate_discount_percentage(price, product.precio_rebajado)
        except ValueError as exc:
            raise ProductPriceError(str(exc)) from None
    for product in products:
        product.precio = float(parsed[product.id][1])
        product.porcentaje_rebaja = percentages[product.id]
    session.commit()
    return len(products)
