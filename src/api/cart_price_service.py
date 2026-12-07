"""Read-only current cart prices and explicit, optimistic acknowledgement."""

import hashlib
import json
from decimal import Decimal

from api.checkout_service import build_product_configuration_quote


def _money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _fingerprint(item, product):
    state = (
        item.id, item.producto_id, item.alto, item.ancho, item.anclaje,
        item.color, item.screw_option, item.quantity, str(_money(item.precio_total)),
        str(getattr(product, "precio", None)), str(getattr(product, "precio_rebajado", None)),
        getattr(product, "available_for_sale", None),
    )
    return hashlib.sha256(json.dumps(state, default=str).encode()).hexdigest()


def cart_price_projection(items):
    result = []
    for item in items:
        row = item.serialize()
        product = item.product
        row["stored_unit_price"] = float(_money(item.precio_total))
        row["price_fingerprint"] = _fingerprint(item, product)
        row["current_unit_price"] = None
        row["price_difference"] = None
        row["price_error"] = None
        try:
            quote = build_product_configuration_quote(
                product, item.alto, item.ancho, item.anclaje, item.color,
                item.screw_option, item.quantity,
            )
            current = _money(quote["unit_price"])
            row["current_unit_price"] = float(current)
            row["price_difference"] = float(current - _money(item.precio_total))
        except (ValueError, TypeError, OverflowError) as exc:
            row["price_error"] = str(exc) or "No se puede cotizar esta configuración."
        result.append(row)
    return result


def acknowledge_cart_prices(session, cart_model, user_id, expected):
    if not isinstance(expected, list) or not expected:
        raise ValueError("La confirmación de precios no es válida.")
    observed = {}
    for entry in expected:
        if not isinstance(entry, dict) or type(entry.get("id")) is not int or not isinstance(entry.get("fingerprint"), str):
            raise ValueError("La confirmación de precios no es válida.")
        if entry["id"] in observed:
            raise ValueError("Hay líneas duplicadas en la confirmación.")
        observed[entry["id"]] = entry["fingerprint"]

    items = (session.query(cart_model).filter_by(usuario_id=user_id)
             .order_by(cart_model.id).with_for_update().all())
    if set(observed) != {item.id for item in items}:
        return False, cart_price_projection(items)

    # Lock catalog rows in a stable order, including rows updated by the price manager.
    product_model = cart_model.product.property.mapper.class_
    product_ids = sorted({item.producto_id for item in items})
    products = (session.query(product_model).filter(product_model.id.in_(product_ids))
                .order_by(product_model.id).with_for_update().all())
    by_id = {product.id: product for product in products}
    quotes = {}
    for item in items:
        product = by_id.get(item.producto_id)
        if product is None or observed[item.id] != _fingerprint(item, product):
            return False, cart_price_projection(items)
        try:
            quotes[item.id] = build_product_configuration_quote(
                product, item.alto, item.ancho, item.anclaje, item.color,
                item.screw_option, item.quantity,
            )
        except (ValueError, TypeError, OverflowError):
            return False, cart_price_projection(items)

    for item in items:
        item.precio_total = quotes[item.id]["unit_price"]
    session.commit()
    return True, cart_price_projection(items)
