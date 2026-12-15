import ast
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


security = load_module("checkout_payment_security", "src/api/checkout_payment_security.py")
lifecycle = load_module("product_lifecycle", "src/api/product_lifecycle.py")


class PricingGuardTests(unittest.TestCase):
    def test_paypal_requires_amount_and_currency_from_capture(self):
        quote = {"total_amount": 150.25}
        self.assertTrue(security.paypal_capture_matches_quote(
            {"amount_value": 150.25, "currency_code": "EUR"}, quote
        ))
        for value, currency in ((None, "EUR"), (150.25, None), (149.99, "EUR"), (150.25, "USD")):
            self.assertFalse(security.paypal_capture_matches_quote(
                {"amount_value": value, "currency_code": currency}, quote
            ))

    def test_paypal_fetches_missing_capture_fields_only_for_matching_capture(self):
        session = SimpleNamespace(provider_order_id="order-1")
        details = {"provider_capture_id": "capture-1", "amount_value": None, "currency_code": None}
        fetched = {"provider_capture_id": "capture-1", "provider_order_id": "order-1",
                   "provider_status": "COMPLETED", "amount_value": 150.25, "currency_code": "EUR"}
        def fetch(capture_id):
            self.assertEqual(capture_id, "capture-1")
            return fetched

        complete = security.complete_paypal_capture_details(details, session, fetch, lambda value: value)
        self.assertTrue(security.paypal_capture_matches_quote(complete, {"total_amount": 150.25}))
        self.assertIs(security.complete_paypal_capture_details(
            complete, session, lambda _id: self.fail("unexpected provider call"), lambda value: value
        ), complete)
        self.assertFalse(security.paypal_capture_matches_quote(
            security.complete_paypal_capture_details(
                {**details, "provider_capture_id": None}, session,
                lambda _id: self.fail("unexpected provider call"), lambda value: value,
            ), {"total_amount": 150.25}
        ))
        for changed in ({**fetched, "provider_capture_id": "other"},
                        {**fetched, "provider_order_id": "other"},
                        {**fetched, "provider_status": "PENDING"}):
            incomplete = security.complete_paypal_capture_details(details, session,
                                                                     lambda _id: changed, lambda value: value)
            self.assertFalse(security.paypal_capture_matches_quote(incomplete, {"total_amount": 150.25}))

    def test_stripe_requires_exact_received_amount_and_euro(self):
        quote = {"total_amount": 150.25}
        self.assertTrue(security.stripe_payment_matches_quote(
            {"amount_received": 15025, "currency": "eur"}, quote
        ))
        for amount, currency in ((15024, "eur"), (15025, "usd"), (None, "eur")):
            self.assertFalse(security.stripe_payment_matches_quote(
                {"amount_received": amount, "currency": currency}, quote
            ))

    def test_new_sale_requires_both_lifecycle_flags(self):
        for published, available in ((False, True), (True, False), (False, False)):
            with self.assertRaises(lifecycle.ProductNotAvailableForSaleError):
                lifecycle.ensure_product_available_for_sale(SimpleNamespace(
                    published=published, available_for_sale=available
                ))
        product = SimpleNamespace(published=True, available_for_sale=True)
        self.assertIs(lifecycle.ensure_product_available_for_sale(product), product)

    def test_obsolete_discount_is_not_accepted_by_new_quotes(self):
        tree = ast.parse((ROOT / "src/api/checkout_service.py").read_text(encoding="utf-8"))
        codes = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "DISCOUNT_CODES"
                             for target in node.targets))
        self.assertNotIn("SERGIO99", codes)
        self.assertEqual(codes["BIENVENIDO"], 5)


if __name__ == "__main__":
    unittest.main()
