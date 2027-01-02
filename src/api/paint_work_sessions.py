"""Atomic workshop progress, independent of order status and paint stock balances."""

from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload

from api.invoice_snapshot_builder import FINAL_CHECKOUT_STATUSES
from api.models import (
    CheckoutSessions, ConfirmedOrderContext, OrderDetails, Orders, PaintColorLink, PaintMovement, PaintReference,
    PaintWorkSession, PaintWorkSessionLine, PaintWorkSessionMovement,
)
from api.paint_forecast import paint_category
from api.paint_inventory import record_paint_movement
from api.utils import CONFIGURATOR_COLORS


TREATMENTS = frozenset({"primer", "enamel"})
ACTIVE_ORDER_STATUSES = frozenset({"pendiente", "fabricacion", "pintura"})


def paint_progress_for_details(session, detail_ids):
    ids = tuple(detail_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(PaintWorkSessionLine.order_detail_id, PaintWorkSession.treatment,
               func.sum(PaintWorkSessionLine.units_delta))
        .join(PaintWorkSession, PaintWorkSession.id == PaintWorkSessionLine.session_id)
        .where(PaintWorkSessionLine.order_detail_id.in_(ids))
        .group_by(PaintWorkSessionLine.order_detail_id, PaintWorkSession.treatment)
    )
    return {(detail_id, treatment): int(total) for detail_id, treatment, total in rows}


def pending_paint_work_lines(session):
    orders = session.execute(
        select(Orders).where(
            Orders.order_status.in_(ACTIVE_ORDER_STATUSES),
            or_(
                Orders.confirmed_order_context.has(ConfirmedOrderContext.payment_status == "confirmed"),
                and_(~Orders.confirmed_order_context.has(),
                     Orders.checkout_session.has(CheckoutSessions.status.in_(FINAL_CHECKOUT_STATUSES))),
            ),
            Orders.order_details.any(OrderDetails.line_type == "physical"),
        ).options(selectinload(Orders.order_details).selectinload(OrderDetails.product))
        .order_by(Orders.order_date.asc(), Orders.id.asc())
    ).scalars().all()
    details = [(order, detail) for order in orders for detail in order.order_details if detail.line_type == "physical"]
    progress = paint_progress_for_details(session, (detail.id for _, detail in details))
    return [
        (order, detail, max(0, detail.quantity - progress.get((detail.id, "primer"), 0)),
         max(0, detail.quantity - progress.get((detail.id, "enamel"), 0)))
        for order, detail in details
    ]


def _paid_order(order):
    context = order.confirmed_order_context
    if context is not None:
        return context.payment_status == "confirmed"
    checkout = order.checkout_session
    return checkout is not None and checkout.status in FINAL_CHECKOUT_STATUSES


def _reference_matches(session, reference, treatment, color, *, require_link=True):
    if not reference.is_active:
        return False
    category = paint_category(reference.category)
    if treatment == "primer":
        return category == "imprimacion"
    if category != "esmalte" or not color:
        return False
    if require_link:
        linked = session.scalar(select(PaintColorLink.id).where(
            PaintColorLink.reference_id == reference.id,
            PaintColorLink.commercial_color_code == color,
        ))
        if linked is None:
            return False
    rule = CONFIGURATOR_COLORS.get(color)
    if rule is None:
        return False
    finish = reference.finish.strip().casefold()
    return finish in {str(rule["finish"]).casefold(), str(rule["finish_label"]).casefold()}


def record_paint_work_session(session, *, treatment, lines, new_consumption=(),
                              previous_movement_ids=(), actor, note, request_key,
                              corrected_session_id=None, source="manual", liters_basis="actual",
                              allow_packaging=False):
    """Caller commits; order-line locks serialize progress and inventory locks serialize stock."""
    if treatment not in TREATMENTS or not 16 <= len(request_key or "") <= 64:
        raise ValueError("Invalid treatment or operation key.")
    if source not in {"manual", "automatic"} or liters_basis not in {"actual", "estimated"}:
        raise ValueError("Invalid paint consumption classification.")
    if not isinstance(actor, str) or not actor.strip() or not isinstance(note, str) or not note.strip():
        raise ValueError("Operator and reason are required.")
    if len(actor) > 100 or len(note) > 255:
        raise ValueError("Operator or reason is too long.")
    existing = session.scalar(select(PaintWorkSession).where(PaintWorkSession.request_key == request_key))
    if existing is not None:
        return existing
    line_ids = [int(detail_id) for detail_id, _ in lines]
    if not line_ids or len(set(line_ids)) != len(line_ids):
        raise ValueError("Select distinct order lines.")
    if len(set(previous_movement_ids)) != len(previous_movement_ids):
        raise ValueError("A stock movement cannot be selected twice.")
    if corrected_session_id is None and not new_consumption and not previous_movement_ids:
        raise ValueError("Select new or previously recorded paint consumption.")
    new_reference_ids = [int(reference_id) for reference_id, _ in new_consumption]
    if len(set(new_reference_ids)) != len(new_reference_ids):
        raise ValueError("A paint reference can only appear once per session.")
    if corrected_session_id is not None:
        corrected = session.get(PaintWorkSession, corrected_session_id)
        if corrected is None or corrected.kind != "work" or corrected.treatment != treatment:
            raise ValueError("Invalid session to correct.")
        original_units = {line.order_detail_id: line.units_delta for line in corrected.lines}
        original_ids = set(original_units)
        if not set(line_ids).issubset(original_ids):
            raise ValueError("Corrections must refer to the original order lines.")

    details = session.execute(
        select(OrderDetails).where(OrderDetails.id.in_(line_ids))
        .order_by(OrderDetails.id).with_for_update()
    ).scalars().all()
    if len(details) != len(line_ids):
        raise ValueError("Order line not found.")
    by_id = {detail.id: detail for detail in details}
    colors = set()
    progress = paint_progress_for_details(session, line_ids)
    for detail_id, raw_units in lines:
        detail = by_id[int(detail_id)]
        units = int(raw_units)
        if str(units) != str(raw_units).strip() or units == 0:
            raise ValueError("Units must be a nonzero whole number.")
        if corrected_session_id is None and units < 0:
            raise ValueError("Only corrections can reduce completed units.")
        if corrected_session_id is not None:
            prior_corrections = session.scalar(
                select(func.coalesce(func.sum(PaintWorkSessionLine.units_delta), 0))
                .join(PaintWorkSession, PaintWorkSession.id == PaintWorkSessionLine.session_id)
                .where(PaintWorkSession.corrected_session_id == corrected_session_id,
                       PaintWorkSessionLine.order_detail_id == detail.id)
            )
            if units >= 0 or -units > original_units[detail.id] + int(prior_corrections):
                raise ValueError("Correction exceeds the uncorrected work.")
        if detail.line_type != "physical" or (
            corrected_session_id is None and
            (detail.order.order_status not in (ACTIVE_ORDER_STATUSES | ({"embalaje"} if allow_packaging else set()))
             or not _paid_order(detail.order))
        ):
            raise ValueError("Only paid physical work in production can be recorded.")
        completed = progress.get((detail.id, treatment), 0)
        if not 0 <= completed + units <= detail.quantity:
            raise ValueError("Completed units exceed the order line or fall below zero.")
        colors.add(str(detail.color or "").strip())
    if treatment == "enamel" and (len(colors) != 1 or not next(iter(colors))):
        raise ValueError("An enamel session must use one commercial color.")
    color = next(iter(colors)) if treatment == "enamel" else None

    previous = session.execute(
        select(PaintMovement).where(PaintMovement.id.in_(previous_movement_ids))
        .order_by(PaintMovement.id).with_for_update()
    ).scalars().all() if previous_movement_ids else []
    if len(previous) != len(previous_movement_ids):
        raise ValueError("Previous stock movement not found.")
    if previous and corrected_session_id is not None:
        raise ValueError("Corrections cannot attach previous consumption.")
    requested_refs = {int(reference_id) for reference_id, _ in new_consumption}
    requested_refs.update(movement.reference_id for movement in previous)
    for reference_id in sorted(requested_refs):
        reference = session.get(PaintReference, reference_id)
        if reference is None or not _reference_matches(session, reference, treatment, color):
            raise ValueError("Paint reference is incompatible with the treatment or finish.")
    for movement in previous:
        if movement.movement_type != "consumption" or session.scalar(
            select(PaintWorkSessionMovement.id).where(PaintWorkSessionMovement.movement_id == movement.id)
        ) is not None:
            raise ValueError("Previous consumption is already linked or is not a consumption.")

    work = PaintWorkSession(treatment=treatment, kind="correction" if corrected_session_id else "work",
                            request_key=request_key, actor=actor.strip(), note=note.strip(),
                            corrected_session_id=corrected_session_id,
                            source=source, liters_basis=liters_basis)
    session.add(work)
    session.flush()
    for detail_id, units in lines:
        session.add(PaintWorkSessionLine(session_id=work.id, order_detail_id=int(detail_id), units_delta=int(units)))
    for movement in previous:
        session.add(PaintWorkSessionMovement(session_id=work.id, movement_id=movement.id))
    for reference_id, quantity in sorted(new_consumption, key=lambda entry: int(entry[0])):
        amount = Decimal(str(quantity))
        if corrected_session_id is None and amount <= 0:
            raise ValueError("Consumption must be positive.")
        if amount == 0:
            raise ValueError("A zero-liter movement is not allowed.")
        movement = record_paint_movement(
            session, reference_id=int(reference_id),
            movement_type="adjustment" if corrected_session_id else "consumption",
            quantity_liters=amount if corrected_session_id else -amount,
            reason=f"Sesión de pintura {work.id}: {note.strip()}"[:255],
        )
        session.add(PaintWorkSessionMovement(session_id=work.id, movement_id=movement.id))
    session.flush()
    return work
