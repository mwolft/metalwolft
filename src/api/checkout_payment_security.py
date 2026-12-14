MODIFIABLE_STRIPE_CHECKOUT_STATUSES = {"pending_payment", "payment_failed"}


def stripe_payment_matches_quote(intent, quote_snapshot):
    from decimal import Decimal, InvalidOperation

    try:
        expected = Decimal(str(quote_snapshot["total_amount"])) * 100
        received = intent.get("amount_received")
        if not expected.is_finite() or expected != expected.to_integral_value():
            return False
        if isinstance(received, bool) or not isinstance(received, int):
            return False
        return (
            received == int(expected)
            and str(intent.get("currency") or "").lower() == "eur"
        )
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return False


def is_modifiable_stripe_checkout_session(checkout_session, payment_intent_id):
    if not checkout_session or not payment_intent_id:
        return False
    if checkout_session.payment_provider != "stripe":
        return False
    if checkout_session.payment_intent_id != payment_intent_id:
        return False
    if checkout_session.order_id:
        return False
    return checkout_session.status in MODIFIABLE_STRIPE_CHECKOUT_STATUSES
