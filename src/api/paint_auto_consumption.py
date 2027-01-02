"""Opt-in, recoverable paint consumption when an order enters packaging."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from api.models import (
    Orders, PaintAutoConsumptionIssue, PaintColorLink,
    PaintConsumptionConfig, PaintMovement, PaintReference, PaintWorkSessionMovement,
)
from api.paint_inventory import paint_stock_liters
from api.paint_work_sessions import _paid_order, _reference_matches, paint_progress_for_details, record_paint_work_session


def pending_consumption_groups(session, order):
    details = [detail for detail in order.order_details if detail.line_type == "physical"]
    progress = paint_progress_for_details(session, (detail.id for detail in details))
    groups = {}
    for detail in details:
        for treatment in ("primer", "enamel"):
            remaining = max(0, detail.quantity - progress.get((detail.id, treatment), 0))
            if remaining:
                color = str(detail.color or "").strip() if treatment == "enamel" else ""
                groups.setdefault((treatment, color), []).append((detail.id, remaining))
    return groups


def _reference_for_group(session, config, treatment, color, override_id):
    candidates = [reference for reference in session.scalars(select(PaintReference).where(
        PaintReference.is_active.is_(True)
    )) if _reference_matches(session, reference, treatment, color)]
    preferred_id = config.preferred_primer_reference_id if treatment == "primer" else session.scalar(
        select(PaintColorLink.reference_id).where(
            PaintColorLink.commercial_color_code == color, PaintColorLink.is_preferred.is_(True)
        )
    )
    chosen_id = override_id if override_id is not None else preferred_id
    if chosen_id is not None:
        reference = next((candidate for candidate in candidates if candidate.id == int(chosen_id)), None)
        return reference, "" if reference is not None else "La referencia seleccionada no es compatible o está inactiva."
    if len(candidates) == 1:
        return candidates[0], ""
    return None, "No existe una referencia compatible." if not candidates else "Selecciona una referencia entre las alternativas compatibles."


def process_paint_consumption(session, order_id, *, actor, entering_packaging=False,
                              reference_overrides=None, previous_movements=None, ignore_unlinked=False,
                              only_keys=None):
    """Caller commits order state and all session/issue changes together."""
    order = session.scalar(select(Orders).where(Orders.id == order_id).with_for_update()
                           .execution_options(populate_existing=True))
    if order is None:
        raise ValueError("Pedido no encontrado.")
    if entering_packaging and order.order_status == "embalaje":
        return []
    if not entering_packaging and order.order_status != "embalaje":
        raise ValueError("El pedido debe estar en Embalaje.")
    config = session.get(PaintConsumptionConfig, 1)
    if entering_packaging and (config is None or not config.automatic_consumption_enabled):
        return []
    groups = pending_consumption_groups(session, order)
    existing = {(issue.treatment, issue.color_code): issue for issue in session.scalars(
        select(PaintAutoConsumptionIssue).where(PaintAutoConsumptionIssue.order_id == order_id).with_for_update()
    )}
    issues = []
    for key, lines in groups.items():
        if only_keys is not None and key not in only_keys:
            continue
        treatment, color = key
        rate = (config.primer_liters_per_unit if treatment == "primer" else config.enamel_liters_per_unit) if config else Decimal("0.600")
        liters = (Decimal(sum(units for _, units in lines)) * rate).quantize(Decimal("0.001"))
        override_id = (reference_overrides or {}).get(key)
        previous_ids = (previous_movements or {}).get(key, ())
        if previous_ids:
            reference, error = None, ""
        else:
            reference, error = _reference_for_group(session, config, treatment, color, override_id) if config else (None, "Configura el consumo medio.")
        if not _paid_order(order):
            error = "El pedido no consta como pagado."
        elif reference is not None and not ignore_unlinked and session.scalar(select(PaintMovement.id).outerjoin(
            PaintWorkSessionMovement, PaintWorkSessionMovement.movement_id == PaintMovement.id
        ).where(PaintMovement.reference_id == reference.id, PaintMovement.movement_type == "consumption",
                PaintWorkSessionMovement.id.is_(None)).limit(1)) is not None:
            error = "Existen consumos anteriores sin vincular; revísalos antes de descontar de nuevo."
        elif reference is not None and paint_stock_liters(session, reference.id) < liters:
            error = "Existencias insuficientes para el consumo estimado."
        if not error:
            try:
                with session.begin_nested():
                    record_paint_work_session(
                        session, treatment=treatment, lines=lines,
                        new_consumption=[] if previous_ids else [(reference.id, liters)],
                        previous_movement_ids=previous_ids,
                        actor=actor, note=(f"Vinculación de consumo anterior del pedido {order.locator or order.id}"
                                          if previous_ids else
                                          f"Consumo estimado del pedido {order.locator or order.id}"
                                          + ("; consumos anteriores revisados como ajenos" if ignore_unlinked else "")),
                        request_key=uuid4().hex, source="manual" if previous_ids or not entering_packaging else "automatic",
                        liters_basis="actual" if previous_ids else "estimated",
                        allow_packaging=not entering_packaging,
                    )
            except (ValueError, IntegrityError) as exc:
                error = str(exc)[:255] if isinstance(exc, ValueError) else "No se pudo registrar el consumo; comprueba el stock."
        issue = existing.get(key)
        if error:
            if issue is None:
                issue = PaintAutoConsumptionIssue(order_id=order_id, treatment=treatment, color_code=color, reason=error)
                session.add(issue)
            else:
                issue.reason = error
                issue.resolved_at = None
            issues.append(issue)
        elif issue is not None:
            issue.resolved_at = datetime.now(timezone.utc)
    for key, issue in existing.items():
        if key not in groups and issue.resolved_at is None and (only_keys is None or key in only_keys):
            issue.resolved_at = datetime.now(timezone.utc)
    session.flush()
    return issues
