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


def paint_stocks_liters(session, reference_ids):
    """Read balances for a dashboard in one grouped query."""
    ids = tuple(reference_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(PaintMovement.reference_id, func.sum(PaintMovement.quantity_liters))
        .where(PaintMovement.reference_id.in_(ids))
        .group_by(PaintMovement.reference_id)
    )
    return {reference_id: Decimal(total).quantize(LITER) for reference_id, total in rows}


def record_paint_movement(session, *, reference_id, movement_type, quantity_liters, reason, acquisition_cost=None, request_key=None, purchase_supplier=None, purchase_invoice_number=None):
    """Lock the reference row before reading the balance; caller commits the transaction."""
    quantity = _decimal(quantity_liters)
    if quantity == 0 or (
        movement_type in POSITIVE_TYPES and quantity < 0
    ) or (
        movement_type in NEGATIVE_TYPES and quantity > 0
    ) or movement_type not in POSITIVE_TYPES | NEGATIVE_TYPES | {"adjustment"}:
        raise ValueError("Invalid paint movement direction or type.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise ValueError("A valid reason of at most 255 characters is required.")
    cost = None if acquisition_cost is None else _decimal(acquisition_cost, places=Decimal("0.01"))
    if cost is not None and cost < 0:
        raise ValueError("Acquisition cost cannot be negative.")
    if request_key is not None and (not isinstance(request_key, str) or not 16 <= len(request_key) <= 64):
        raise ValueError("Invalid operation key.")
    if cost is not None and movement_type != "purchase":
        raise ValueError("Only purchases can carry an acquisition cost.")
    if movement_type != "purchase" and (purchase_supplier or purchase_invoice_number):
        raise ValueError("Purchase details require a purchase movement.")
    for value, maximum in ((purchase_supplier, 160), (purchase_invoice_number, 100)):
        if value is not None and (not isinstance(value, str) or len(value.strip()) > maximum):
            raise ValueError("Invalid purchase detail.")

    # PostgreSQL serializes all writers for this reference through this row lock.
    reference = session.scalar(
        select(PaintReference).where(PaintReference.id == reference_id).with_for_update()
    )
    if reference is None:
        raise ValueError("Paint reference not found.")
    previous_stock = paint_stock_liters(session, reference_id)
    if movement_type == "initial" and session.scalar(
        select(func.count(PaintMovement.id)).where(PaintMovement.reference_id == reference_id)
    ):
        raise ValueError("Initial inventory can only be recorded before other movements.")
    if previous_stock + quantity < 0:
        raise ValueError("Paint stock cannot become negative.")

    movement = PaintMovement(
        reference_id=reference_id,
        movement_type=movement_type,
        quantity_liters=quantity,
        reason=reason.strip(),
        acquisition_cost=cost,
        purchase_supplier=purchase_supplier.strip() or None if purchase_supplier else None,
        purchase_invoice_number=purchase_invoice_number.strip() or None if purchase_invoice_number else None,
        request_key=request_key,
    )
    session.add(movement)
    session.flush()
    from api.paint_valuation import record_movement_valuation

    record_movement_valuation(session, movement, previous_stock)
    movement.previous_stock_liters = previous_stock
    movement.resulting_stock_liters = previous_stock + quantity
    return movement


def record_paint_purchase(session, *, reference_id, bottle_count, capacity_liters, reason, acquisition_cost=None, request_key=None, purchase_supplier=None, purchase_invoice_number=None):
    try:
        count = int(bottle_count)
    except (TypeError, ValueError):
        raise ValueError("Invalid bottle count.") from None
    if str(count) != str(bottle_count).strip() or count <= 0:
        raise ValueError("Bottle count must be a positive whole number.")
    capacity = _decimal(capacity_liters)
    if capacity <= 0:
        raise ValueError("Bottle capacity must be positive.")
    return record_paint_movement(
        session, reference_id=reference_id, movement_type="purchase",
        quantity_liters=capacity * count, reason=reason,
        acquisition_cost=acquisition_cost, request_key=request_key,
        purchase_supplier=purchase_supplier, purchase_invoice_number=purchase_invoice_number,
    )


def record_paint_count(session, *, reference_id, observed_liters, reason, request_key=None):
    observed = _decimal(observed_liters)
    if observed < 0:
        raise ValueError("Observed stock cannot be negative.")
    # Lock before computing the difference; never trust a balance shown in the form.
    reference = session.scalar(select(PaintReference).where(PaintReference.id == reference_id).with_for_update())
    if reference is None:
        raise ValueError("Paint reference not found.")
    difference = observed - paint_stock_liters(session, reference_id)
    if difference == 0:
        return None
    return record_paint_movement(
        session, reference_id=reference_id, movement_type="adjustment",
        quantity_liters=difference, reason=reason, request_key=request_key,
    )
