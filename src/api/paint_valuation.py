"""Append-only economic ledger for physical paint movements."""

from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select

from api.models import PaintMovement, PaintReference, PaintValuationEntry
from api.paint_inventory import LITER, _decimal, paint_stock_liters, paint_stocks_liters


VALUE = Decimal("0.000001")
ZERO = Decimal("0")
CENT = Decimal("0.01")


def _rounded(value, places=VALUE):
    return value.quantize(places, rounding=ROUND_HALF_UP)


def container_valuation_cost(quantity_liters, capacity_liters, container_price):
    """Return unit and total cost from an ex-deductible-VAT container price."""
    quantity = _decimal(quantity_liters)
    capacity = _decimal(capacity_liters)
    price = _decimal(container_price, places=CENT)
    if quantity <= 0 or capacity <= 0 or price < 0:
        raise ValueError("Invalid paint valuation quantity, capacity or price.")
    total = _rounded(quantity * price / capacity, CENT)
    if price > 0 and total == 0:
        raise ValueError("The calculated total is smaller than one cent.")
    return _rounded(price / capacity), total


def valuation_balance(session, reference_id, *, stock=None):
    """Unknown liters are derived, never silently priced at zero."""
    totals = session.execute(
        select(
            func.coalesce(func.sum(PaintValuationEntry.accredited_liters_delta), 0),
            func.coalesce(func.sum(PaintValuationEntry.estimated_liters_delta), 0),
            func.coalesce(func.sum(PaintValuationEntry.accredited_value_delta), 0),
            func.coalesce(func.sum(PaintValuationEntry.estimated_value_delta), 0),
        ).where(PaintValuationEntry.reference_id == reference_id)
    ).one()
    accredited_liters, estimated_liters, accredited_value, estimated_value = map(Decimal, totals)
    physical = paint_stock_liters(session, reference_id) if stock is None else Decimal(stock)
    unknown_liters = physical - accredited_liters - estimated_liters
    if min(accredited_liters, estimated_liters, unknown_liters, accredited_value, estimated_value) < 0:
        raise ValueError("Inconsistent paint valuation balance.")
    valued_liters = accredited_liters + estimated_liters
    known_value = accredited_value + estimated_value
    return {
        "stock": physical, "accredited_liters": accredited_liters,
        "estimated_liters": estimated_liters, "unknown_liters": unknown_liters,
        "accredited_value": accredited_value, "estimated_value": estimated_value,
        "known_value": known_value,
        "average_cost": _rounded(known_value / valued_liters) if valued_liters else None,
        "complete": unknown_liters == 0,
    }


def valuation_balances(session, stocks):
    """Balances for a stock list without one query per reference."""
    if not stocks:
        return {}
    rows = session.execute(
        select(
            PaintValuationEntry.reference_id,
            func.sum(PaintValuationEntry.accredited_liters_delta),
            func.sum(PaintValuationEntry.estimated_liters_delta),
            func.sum(PaintValuationEntry.accredited_value_delta),
            func.sum(PaintValuationEntry.estimated_value_delta),
        ).where(PaintValuationEntry.reference_id.in_(stocks)).group_by(PaintValuationEntry.reference_id)
    ).all()
    totals = {row[0]: tuple(map(Decimal, row[1:])) for row in rows}
    result = {}
    for reference_id, stock in stocks.items():
        accrued_liters, estimated_liters, accrued_value, estimated_value = totals.get(reference_id, (ZERO,) * 4)
        stock = Decimal(stock)
        unknown = stock - accrued_liters - estimated_liters
        if min(unknown, accrued_liters, estimated_liters, accrued_value, estimated_value) < 0:
            raise ValueError("Inconsistent paint valuation balance.")
        valued_liters = accrued_liters + estimated_liters
        known_value = accrued_value + estimated_value
        result[reference_id] = {
            "stock": stock, "accredited_liters": accrued_liters,
            "estimated_liters": estimated_liters, "unknown_liters": unknown,
            "accredited_value": accrued_value, "estimated_value": estimated_value,
            "known_value": known_value,
            "average_cost": _rounded(known_value / valued_liters) if valued_liters else None,
            "complete": unknown == 0,
        }
    return result


def record_movement_valuation(session, movement, previous_stock):
    """Called once after inserting a physical movement, under its reference lock."""
    previous = valuation_balance(session, movement.reference_id, stock=previous_stock)
    quantity = Decimal(movement.quantity_liters)
    accredited_qty = estimated_qty = accredited_value = estimated_value = ZERO
    if quantity > 0 and movement.movement_type == "purchase" and movement.acquisition_cost is not None:
        accredited_qty = quantity
        accredited_value = Decimal(movement.acquisition_cost)
    elif quantity < 0:
        outgoing = -quantity
        if outgoing == previous_stock:
            accredited_qty = previous["accredited_liters"]
            estimated_qty = previous["estimated_liters"]
        else:
            accredited_qty = min(previous["accredited_liters"], _rounded(
                outgoing * previous["accredited_liters"] / previous_stock, LITER
            ))
            estimated_qty = min(previous["estimated_liters"], _rounded(
                outgoing * previous["estimated_liters"] / previous_stock, LITER
            ))
            if accredited_qty + estimated_qty > outgoing:
                estimated_qty = outgoing - accredited_qty
        for label, taken in (("accredited", accredited_qty), ("estimated", estimated_qty)):
            pool_liters = previous[f"{label}_liters"]
            pool_value = previous[f"{label}_value"]
            removed = pool_value if taken == pool_liters else _rounded(pool_value * taken / pool_liters) if taken else ZERO
            if label == "accredited":
                accredited_value = removed
            else:
                estimated_value = removed
        accredited_qty, estimated_qty = -accredited_qty, -estimated_qty
        accredited_value, estimated_value = -accredited_value, -estimated_value
    entry = PaintValuationEntry(
        reference_id=movement.reference_id, movement_id=movement.id, kind="movement",
        accredited_liters_delta=accredited_qty, estimated_liters_delta=estimated_qty,
        accredited_value_delta=accredited_value, estimated_value_delta=estimated_value,
        reason=movement.reason,
    )
    session.add(entry)
    session.flush()
    return entry


def record_stock_valuation(session, *, reference_id, quantity_liters, total_cost, basis, reason, request_key):
    """Value previously unpriced physical stock; never create physical liters."""
    quantity = _decimal(quantity_liters)
    amount = _decimal(total_cost, places=Decimal("0.01"))
    if quantity <= 0 or amount < 0 or basis not in {"accredited", "estimated"}:
        raise ValueError("Invalid opening valuation.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise ValueError("A valuation reason is required.")
    if not isinstance(request_key, str) or not 16 <= len(request_key) <= 64:
        raise ValueError("Invalid operation key.")
    if session.scalar(select(PaintValuationEntry.id).where(PaintValuationEntry.request_key == request_key)):
        raise ValueError("Valuation already registered.")
    if session.scalar(select(PaintReference.id).where(PaintReference.id == reference_id).with_for_update()) is None:
        raise ValueError("Paint reference not found.")
    if quantity > valuation_balance(session, reference_id)["unknown_liters"]:
        raise ValueError("Valuation exceeds unpriced stock.")
    entry = PaintValuationEntry(
        reference_id=reference_id, kind="opening", reason=reason.strip(), request_key=request_key,
        accredited_liters_delta=quantity if basis == "accredited" else ZERO,
        estimated_liters_delta=quantity if basis == "estimated" else ZERO,
        accredited_value_delta=amount if basis == "accredited" else ZERO,
        estimated_value_delta=amount if basis == "estimated" else ZERO,
    )
    session.add(entry)
    session.flush()
    return entry


def record_value_correction(session, *, reference_id, value_delta, basis, reason, request_key):
    """Traceable monetary correction, with no change to physical or valued liters."""
    delta = _decimal(value_delta, places=Decimal("0.01"))
    if not delta or basis not in {"accredited", "estimated"}:
        raise ValueError("Invalid value correction.")
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise ValueError("A correction reason is required.")
    if not isinstance(request_key, str) or not 16 <= len(request_key) <= 64:
        raise ValueError("Invalid operation key.")
    if session.scalar(select(PaintValuationEntry.id).where(PaintValuationEntry.request_key == request_key)):
        raise ValueError("Correction already registered.")
    if session.scalar(select(PaintReference.id).where(PaintReference.id == reference_id).with_for_update()) is None:
        raise ValueError("Paint reference not found.")
    balance = valuation_balance(session, reference_id)
    if not balance[f"{basis}_liters"] or balance[f"{basis}_value"] + delta < 0:
        raise ValueError("Correction would invalidate the valued stock.")
    entry = PaintValuationEntry(
        reference_id=reference_id, kind="correction", reason=reason.strip(), request_key=request_key,
        accredited_liters_delta=ZERO, estimated_liters_delta=ZERO,
        accredited_value_delta=delta if basis == "accredited" else ZERO,
        estimated_value_delta=delta if basis == "estimated" else ZERO,
    )
    session.add(entry)
    session.flush()
    return entry


def accredit_estimate(session, *, reference_id, quantity_liters, reason, request_key):
    """Reclassify documented estimated stock without adding liters or value."""
    quantity = _decimal(quantity_liters)
    if quantity <= 0 or not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 255:
        raise ValueError("Invalid accreditation.")
    if not isinstance(request_key, str) or not 16 <= len(request_key) <= 64:
        raise ValueError("Invalid operation key.")
    if session.scalar(select(PaintValuationEntry.id).where(PaintValuationEntry.request_key == request_key)):
        raise ValueError("Accreditation already registered.")
    if session.scalar(select(PaintReference.id).where(PaintReference.id == reference_id).with_for_update()) is None:
        raise ValueError("Paint reference not found.")
    balance = valuation_balance(session, reference_id)
    if quantity > balance["estimated_liters"]:
        raise ValueError("Accreditation exceeds estimated stock.")
    amount = balance["estimated_value"] if quantity == balance["estimated_liters"] else _rounded(
        balance["estimated_value"] * quantity / balance["estimated_liters"]
    )
    entry = PaintValuationEntry(
        reference_id=reference_id, kind="reclassify", reason=reason.strip(), request_key=request_key,
        accredited_liters_delta=quantity, estimated_liters_delta=-quantity,
        accredited_value_delta=amount, estimated_value_delta=-amount,
    )
    session.add(entry)
    session.flush()
    return entry


def purchase_prices(session, reference_id):
    """Historical prices are evidence, not an automatic valuation of old stock."""
    purchases = session.execute(
        select(PaintMovement).where(
            PaintMovement.reference_id == reference_id,
            PaintMovement.movement_type == "purchase",
            PaintMovement.acquisition_cost.is_not(None),
        ).order_by(PaintMovement.occurred_at, PaintMovement.id)
    ).scalars()
    return [
        (movement, _rounded(Decimal(movement.acquisition_cost) / Decimal(movement.quantity_liters)))
        for movement in purchases
    ]


def reference_price_summaries(session, reference_ids):
    """Fetch two priced purchases and valuation fallback per listed reference in bulk."""
    ids = tuple(reference_ids)
    if not ids:
        return {}
    ranked = select(
        PaintMovement.reference_id.label("reference_id"),
        PaintMovement.acquisition_cost.label("cost"),
        PaintMovement.quantity_liters.label("liters"),
        PaintMovement.occurred_at.label("occurred_at"),
        func.row_number().over(
            partition_by=PaintMovement.reference_id,
            order_by=(PaintMovement.occurred_at.desc(), PaintMovement.id.desc()),
        ).label("position"),
    ).where(
        PaintMovement.reference_id.in_(ids),
        PaintMovement.movement_type == "purchase",
        PaintMovement.acquisition_cost.is_not(None),
    ).subquery()
    purchases = {}
    for row in session.execute(select(ranked).where(ranked.c.position <= 2)):
        purchases.setdefault(row.reference_id, {})[row.position] = (
            _rounded(Decimal(row.cost) / Decimal(row.liters)), row.occurred_at,
        )
    stocks = paint_stocks_liters(session, ids)
    balances = valuation_balances(session, {reference_id: stocks.get(reference_id, ZERO) for reference_id in ids})
    summaries = {}
    for reference_id in ids:
        prices = purchases.get(reference_id, {})
        latest = prices.get(1)
        previous = prices.get(2)
        change = None
        if latest and previous and previous[0] != 0:
            change = (latest[0] / previous[0] - 1) * 100
        summaries[reference_id] = {
            "unit_price": latest[0] if latest else balances[reference_id]["average_cost"],
            "last_purchase_at": latest[1] if latest else None,
            "change_percent": change,
            "source": "purchase" if latest else "valuation" if balances[reference_id]["average_cost"] is not None else "unknown",
            "balance": balances[reference_id],
        }
    return summaries
