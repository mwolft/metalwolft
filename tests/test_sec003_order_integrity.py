import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace


MODULE = Path(__file__).resolve().parents[1] / "src/api/order_integrity.py"
spec = importlib.util.spec_from_file_location("order_integrity", MODULE)
integrity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(integrity)


class OrderIntegrityTests(unittest.TestCase):
    def test_only_existing_logistics_statuses_are_accepted(self):
        for status in integrity.ORDER_LOGISTICS_STATUSES:
            self.assertEqual(integrity.normalize_order_status(status), status)
        for status in ("paid", "cancelado", "entregado-extra", 42):
            with self.assertRaises(ValueError):
                integrity.normalize_order_status(status)

    def test_confirmed_checkout_or_invoice_locks_economic_changes(self):
        order = SimpleNamespace(confirmed_order_context=None, invoice_number=None)
        self.assertFalse(integrity.order_has_locked_economics(
            order, has_checkout_session=False, has_invoice=False
        ))
        for field in ("confirmed_order_context", "invoice_number"):
            setattr(order, field, "present")
            self.assertTrue(integrity.order_has_locked_economics(
                order, has_checkout_session=False, has_invoice=False
            ))
            setattr(order, field, None)
        self.assertTrue(integrity.order_has_locked_economics(
            order, has_checkout_session=True, has_invoice=False
        ))
        self.assertTrue(integrity.order_has_locked_economics(
            order, has_checkout_session=False, has_invoice=True
        ))


if __name__ == "__main__":
    unittest.main()
