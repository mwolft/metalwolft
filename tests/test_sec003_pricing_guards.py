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
