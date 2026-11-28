import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from api.delivery_estimate_service import (  # noqa: E402
    OPENING_TYPE_FIXED,
    OPENING_TYPE_HINGED,
    build_delivery_estimate,
    calculate_delivery_adjustments,
    calculate_delivery_adjustment_days,
    DeliveryCalendarUnavailable,
    madrid_today,
)


class DeliveryEstimateContextTest(unittest.TestCase):
    config = SimpleNamespace(delivery_days=15, range_days=7, is_active=True)
    today = date(2026, 8, 9)
    calendar = {"holidays": set(), "calendar_years": {2026}}

    def cart_line(self, quantity, opening_type=OPENING_TYPE_FIXED):
        return SimpleNamespace(
            quantity=quantity,
            product=SimpleNamespace(opening_type=opening_type),
        )

    def test_quantity_adjustments_apply_only_once(self):
        cases = (
            (1, 0),
            (3, 0),
            (4, 2),
            (5, 2),
            (6, 5),
        )

        for quantity, expected_adjustment in cases:
            with self.subTest(quantity=quantity):
                self.assertEqual(
                    calculate_delivery_adjustment_days([self.cart_line(quantity)]),
                    expected_adjustment,
                )

    def test_hinged_and_quantity_adjustments_accumulate(self):
        self.assertEqual(
            calculate_delivery_adjustment_days([
                self.cart_line(1, OPENING_TYPE_HINGED),
            ]),
            3,
        )
        self.assertEqual(
            calculate_delivery_adjustment_days([
                self.cart_line(3),
                self.cart_line(1, OPENING_TYPE_HINGED),
            ]),
            5,
        )
        self.assertEqual(
            calculate_delivery_adjustment_days([
                self.cart_line(5),
                self.cart_line(1, OPENING_TYPE_HINGED),
            ]),
            8,
        )

    def test_adjustments_include_only_the_authoritative_reasons_applied(self):
        adjustments = calculate_delivery_adjustments([
            self.cart_line(5),
            self.cart_line(1, OPENING_TYPE_HINGED),
        ])

        self.assertEqual(
            adjustments,
            [
                {
                    "code": "hinged_product",
                    "days": 3,
                    "message": "+3 días por incluir una reja abatible.",
                },
                {
                    "code": "quantity_six_or_more",
                    "days": 5,
                    "message": "+5 días por cantidad del pedido.",
                },
            ],
        )

    def test_legacy_availability_flag_does_not_classify_the_cart_line(self):
        fixed_product_available_as_hinged = SimpleNamespace(
            opening_type=OPENING_TYPE_FIXED,
            has_abatible=True,
        )
        cart_line = SimpleNamespace(quantity=1, product=fixed_product_available_as_hinged)

        self.assertEqual(calculate_delivery_adjustment_days([cart_line]), 0)

    def test_contextual_range_moves_both_dates_by_the_same_amount(self):
        global_estimate, _ = build_delivery_estimate(self.config, today=self.today, **self.calendar)
        contextual_estimate = build_delivery_estimate(
            self.config,
            cart_items=[
                self.cart_line(5),
                self.cart_line(1, OPENING_TYPE_HINGED),
            ],
            today=self.today,
            **self.calendar,
        )[0]

        self.assertEqual(global_estimate["start_date"], "2026-08-24")
        self.assertEqual(global_estimate["end_date"], "2026-08-31")
        self.assertNotIn("adjustments", global_estimate)
        self.assertEqual(contextual_estimate["start_date"], "2026-09-01")
        self.assertEqual(contextual_estimate["end_date"], "2026-09-08")

    def test_all_quantity_thresholds_and_configurable_supplements(self):
        config = SimpleNamespace(quantity_four_to_five_days=4, quantity_six_or_more_days=8,
                                 hinged_product_days=6)
        for quantity, expected in ((1, 0), (3, 0), (4, 4), (5, 4), (6, 8), (10, 8)):
            with self.subTest(quantity=quantity):
                self.assertEqual(calculate_delivery_adjustment_days([self.cart_line(quantity)], config), expected)
                self.assertEqual(calculate_delivery_adjustment_days(
                    [self.cart_line(quantity, OPENING_TYPE_HINGED)], config), expected + 6)

    def test_last_delivery_day_avoids_weekend_and_holiday(self):
        config = SimpleNamespace(delivery_days=0, range_days=2, is_active=True)
        estimate, day = build_delivery_estimate(config, today=date(2026, 12, 24),
                                                holidays={date(2026, 12, 25)}, calendar_years={2026})
        self.assertEqual(estimate["end_date"], "2026-12-26")
        self.assertEqual(day, date(2026, 12, 24))

    def test_no_valid_day_extends_range_until_next_workday(self):
        config = SimpleNamespace(delivery_days=0, range_days=2, is_active=True)
        estimate, day = build_delivery_estimate(config, today=date(2026, 12, 25),
                                                holidays={date(2026, 12, 25)}, calendar_years={2026})
        self.assertEqual(estimate["end_date"], "2026-12-28")
        self.assertEqual(day, date(2026, 12, 28))

    def test_consecutive_holidays_over_new_year_require_confirmed_year(self):
        config = SimpleNamespace(delivery_days=0, range_days=0, is_active=True)
        with self.assertRaises(DeliveryCalendarUnavailable):
            build_delivery_estimate(config, today=date(2026, 12, 31),
                                    holidays={date(2026, 12, 31)}, calendar_years={2026})
        estimate, day = build_delivery_estimate(config, today=date(2026, 12, 31),
                                                holidays={date(2026, 12, 31), date(2027, 1, 1)},
                                                calendar_years={2026, 2027})
        self.assertEqual(estimate["end_date"], "2027-01-04")
        self.assertEqual(day, date(2027, 1, 4))

    def test_madrid_date_changes_at_local_midnight(self):
        from unittest.mock import patch

        with patch("api.delivery_estimate_service.datetime") as clock:
            clock.now.return_value = datetime(2026, 3, 28, 23, 30, tzinfo=timezone.utc).astimezone(
                ZoneInfo("Europe/Madrid"))
            self.assertEqual(madrid_today(), date(2026, 3, 29))
            clock.now.assert_called_once_with(ZoneInfo("Europe/Madrid"))


if __name__ == "__main__":
    unittest.main()
