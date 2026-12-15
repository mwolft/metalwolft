MODIFIABLE_STRIPE_CHECKOUT_STATUSES = {"pending_payment", "payment_failed"}


def build_stripe_checkout_metadata(user_id, quote):
    return {
        "user_id": str(user_id),
        "checkout_total": f"{quote['total_amount']:.2f}",
        "checkout_shipping": f"{quote['shipping_cost']:.2f}",
        "discount_code": quote.get("discount_code") or "",
        "discount_percent": f"{quote['discount_percent']:.2f}",
    }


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


def paypal_capture_matches_quote(details, quote_snapshot):
    from decimal import Decimal, InvalidOperation

    try:
        paid = Decimal(str(details["amount_value"]))
        expected = Decimal(str(quote_snapshot["total_amount"]))
        return (
            paid.is_finite()
            and expected.is_finite()
            and paid == expected
            and details.get("currency_code") == "EUR"
        )
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return False


def complete_paypal_capture_details(resource_details, checkout_session, fetch_capture, extract_details):
    if resource_details.get("amount_value") is not None and resource_details.get("currency_code"):
        return resource_details

    capture_id = resource_details.get("provider_capture_id")
    if not capture_id:
        return resource_details

    fetched = extract_details(fetch_capture(capture_id))
    if fetched["provider_capture_id"] != capture_id or str(fetched["provider_status"]).upper() != "COMPLETED":
        return resource_details
    if fetched["provider_order_id"] and fetched["provider_order_id"] != checkout_session.provider_order_id:
        return resource_details

    return {
        **resource_details,
        "amount_value": resource_details.get("amount_value") if resource_details.get("amount_value") is not None else fetched["amount_value"],
        "currency_code": resource_details.get("currency_code") or fetched["currency_code"],
    }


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
