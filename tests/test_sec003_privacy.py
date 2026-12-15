import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "checkout_payment_security", ROOT / "src/api/checkout_payment_security.py"
)
security = importlib.util.module_from_spec(spec)
spec.loader.exec_module(security)


class CheckoutPrivacyTests(unittest.TestCase):
    def test_stripe_metadata_has_only_backend_controlled_fields(self):
        quote = {
            "total_amount": 150.25, "shipping_cost": 21.0,
            "discount_code": None, "discount_percent": 0.0,
            "customer_email": "private@example.test",
        }
        metadata = security.build_stripe_checkout_metadata(7, quote)
        self.assertEqual(metadata, {
            "user_id": "7", "checkout_total": "150.25", "checkout_shipping": "21.00",
            "discount_code": "", "discount_percent": "0.00",
        })

    def test_checkout_route_does_not_log_request_body(self):
        source = (ROOT / "src/api/routes.py").read_text(encoding="utf-8")
        self.assertNotIn("Datos recibidos para crear la orden: {data}", source)
        self.assertNotIn('data.get("metadata")', source)


if __name__ == "__main__":
    unittest.main()
