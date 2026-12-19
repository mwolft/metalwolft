"""Transactional paint-stock operations; no stock total is persisted."""

from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select

from api.models import PaintMovement, PaintReference


LITER = Decimal("0.001")
POSITIVE_TYPES = frozenset({"initial", "purchase"})
NEGATIVE_TYPES = frozenset({"consumption", "loss"})


def _decimal(value, *, places=LITER):
    if isinstance(value, (float, bool)):
        raise ValueError("Use a decimal string for paint quantities and costs.")
    try:
        result = Decimal(value)
        if not result.is_finite() or result != result.quantize(places):
            raise ValueError("Invalid decimal precision.")
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid decimal value.") from None
    if abs(result) >= Decimal(10) ** (12 - abs(places.as_tuple().exponent)):
        raise ValueError("Decimal value exceeds the database column.")
    return result


def paint_stock_liters(session, reference_id):
    total = session.scalar(
        select(func.coalesce(func.sum(PaintMovement.quantity_liters), 0))
        .where(PaintMovement.reference_id == reference_id)
    )
    return Decimal(total).quantize(LITER)


def record_paint_movement(session, *, reference_id, movement_type, quantity_liters, reason, acquisition_cost=None):
    """Lock the reference row before reading the balance; caller commits the transaction."""
    quantity = _decimal(quantity_liters)
    if quantity == 0 or (
        movement_type in POSITIVE_TYPES and quantity < 0
    ) or (
        movement_type in NEGATIVE_TYPES and quantity > 0
    ) or movement_type not in POSITIVE_TYPES | NEGATIVE_TYPES | {"adjustment"}:
        raise ValueError("Invalid paint movement direction or type.")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("A reason is required.")
    cost = None if acquisition_cost is None else _decimal(acquisition_cost, places=Decimal("0.01"))
    if cost is not None and cost < 0:
        raise ValueError("Acquisition cost cannot be negative.")

    # PostgreSQL serializes all writers for this reference through this row lock.
    reference = session.scalar(
        select(PaintReference).where(PaintReference.id == reference_id).with_for_update()
    )
    if reference is None:
        raise ValueError("Paint reference not found.")
    if paint_stock_liters(session, reference_id) + quantity < 0:
        raise ValueError("Paint stock cannot become negative.")

    movement = PaintMovement(
        reference_id=reference_id,
        movement_type=movement_type,
        quantity_liters=quantity,
        reason=reason.strip(),
        acquisition_cost=cost,
    )
    session.add(movement)
    session.flush()
    return movement
