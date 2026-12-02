"""Freeze the commercial delivery promise before payment confirmation."""

from datetime import date
from sqlalchemy.orm import joinedload

from api.delivery_estimate_service import active_delivery_config, estimate_with_calendar
from api.models import Cart, OrderDeliveryDateChange


class CheckoutDeliveryUnavailable(ValueError):
    pass


def prepare_checkout_delivery(session, user_id, quote):
    if quote.get('checkout_kind') == 'design_service':
        return None
    try:
        config = active_delivery_config(session)
    except ValueError as exc:
        raise CheckoutDeliveryUnavailable('La configuración de entrega necesita revisión. Conservamos tu carrito.') from exc
    if config is None:
        raise CheckoutDeliveryUnavailable('La previsión de entrega no está disponible. Conservamos tu carrito; inténtalo de nuevo más tarde.')
    items = session.query(Cart).options(joinedload(Cart.product)).filter_by(usuario_id=user_id).all()
    if not items or sum(max(int(item.quantity or 0), 0) for item in items) != sum(
        int(line.get('quantity') or 0) for line in quote['lines']
    ):
        raise CheckoutDeliveryUnavailable('El carrito ha cambiado. Revísalo y vuelve a intentar el pago.')
    estimate, assigned = estimate_with_calendar(session, config, items, include_adjustments=True)
    return {**estimate, 'automatic_delivery_at': assigned.isoformat()}


def checkout_delivery_dates(snapshot):
    if not snapshot:
        return None
    try:
        start = date.fromisoformat(snapshot['start_date'])
        end = date.fromisoformat(snapshot['end_date'])
        assigned = date.fromisoformat(snapshot['automatic_delivery_at'])
    except (KeyError, TypeError, ValueError) as exc:
        raise CheckoutDeliveryUnavailable('La previsión guardada para este pago no es válida.') from exc
    if not start <= assigned <= end:
        raise CheckoutDeliveryUnavailable('La previsión guardada para este pago no es coherente.')
    return start, end, assigned


def record_delivery_date_change(session, order, previous_date, *, source, actor=None, reason=None):
    if previous_date == order.estimated_delivery_at:
        return False
    session.add(OrderDeliveryDateChange(
        order=order, previous_date=previous_date, new_date=order.estimated_delivery_at,
        source=source, actor=actor, reason=(reason or None),
    ))
    return True
