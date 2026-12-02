import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from api.order_delivery_estimate_service import (  # noqa: E402
    CheckoutDeliveryUnavailable, checkout_delivery_dates, prepare_checkout_delivery,
    record_delivery_date_change,
)
from api.models import Orders  # noqa: E402


class DeliverySnapshotTest(unittest.TestCase):
    def test_dates_are_validated_without_recalculation(self):
        self.assertEqual(checkout_delivery_dates({
            'start_date': '2026-12-10', 'end_date': '2026-12-15',
            'automatic_delivery_at': '2026-12-14',
        }), (date(2026, 12, 10), date(2026, 12, 15), date(2026, 12, 14)))
        with self.assertRaises(CheckoutDeliveryUnavailable):
            checkout_delivery_dates({
                'start_date': '2026-12-10', 'end_date': '2026-12-15',
                'automatic_delivery_at': '2026-12-16',
            })

    def test_preparation_uses_real_estimate_engine_and_cart_quantities(self):
        cart = [SimpleNamespace(quantity=2), SimpleNamespace(quantity=2)]
        session = SimpleNamespace(query=lambda _: SimpleNamespace(
            options=lambda *args: SimpleNamespace(filter_by=lambda **__: SimpleNamespace(all=lambda: cart))
        ))
        quote = {'lines': [{'quantity': 2}, {'quantity': 2}]}
        with patch('api.order_delivery_estimate_service.active_delivery_config', return_value=object()), \
             patch('api.order_delivery_estimate_service.estimate_with_calendar', return_value=(
                 {'start_date': '2026-12-10', 'end_date': '2026-12-15', 'is_active': True},
                 date(2026, 12, 14),
             )) as engine:
            snapshot = prepare_checkout_delivery(session, 7, quote)
        self.assertEqual(snapshot['automatic_delivery_at'], '2026-12-14')
        self.assertEqual(engine.call_args.args[2], cart)
        self.assertIsNone(prepare_checkout_delivery(session, 7, {'checkout_kind': 'design_service'}))

    def test_change_history_only_records_actual_date_change(self):
        changes = []
        session = SimpleNamespace(add=changes.append)
        order = Orders(total_amount=0, locator='TT0001', estimated_delivery_at=date(2026, 12, 14))
        self.assertFalse(record_delivery_date_change(session, order, date(2026, 12, 14), source='admin_api'))
        self.assertTrue(record_delivery_date_change(session, order, None, source='admin_api'))
        self.assertEqual(len(changes), 1)
        self.assertIsNone(changes[0].previous_date)
        self.assertEqual(changes[0].new_date, date(2026, 12, 14))

    def test_missing_configuration_blocks_new_attempt_without_fabricating_a_date(self):
        session = SimpleNamespace(query=lambda _: SimpleNamespace(
            options=lambda *args: SimpleNamespace(filter_by=lambda **__: SimpleNamespace(all=lambda: [SimpleNamespace(quantity=1)]))
        ))
        with patch('api.order_delivery_estimate_service.active_delivery_config', return_value=None):
            with self.assertRaises(CheckoutDeliveryUnavailable):
                prepare_checkout_delivery(session, 7, {'lines': [{'quantity': 1}]})

    def test_cart_quantity_change_requires_new_checkout_snapshot(self):
        session = SimpleNamespace(query=lambda _: SimpleNamespace(
            options=lambda *args: SimpleNamespace(filter_by=lambda **__: SimpleNamespace(all=lambda: [SimpleNamespace(quantity=2)]))
        ))
        with patch('api.order_delivery_estimate_service.active_delivery_config', return_value=object()):
            with self.assertRaises(CheckoutDeliveryUnavailable):
                prepare_checkout_delivery(session, 7, {'lines': [{'quantity': 1}]})


if __name__ == '__main__':
    unittest.main()
