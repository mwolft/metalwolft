ORDER_LOGISTICS_STATUSES = frozenset({
    "pendiente", "fabricacion", "pintura", "embalaje", "enviado", "entregado",
})


def normalize_order_status(value):
    if not isinstance(value, str):
        raise ValueError("Estado del pedido no válido.")
    status = value.strip() or "pendiente"
    if status not in ORDER_LOGISTICS_STATUSES:
        raise ValueError("Estado del pedido no válido.")
    return status


def order_has_locked_economics(order, *, has_checkout_session, has_invoice):
    return bool(
        order.confirmed_order_context
        or order.invoice_number
        or has_checkout_session
        or has_invoice
    )
