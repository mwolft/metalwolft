"""Synthetic checks for read-only paint estimates."""

import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api.paint_forecast import forecast_paint, paint_category  # noqa: E402


class PaintForecastTest(unittest.TestCase):
    def test_deficit_and_package_rounding(self):
        result = forecast_paint(4, Decimal("0.600"), Decimal("1.000"), Decimal("2.500"))
        self.assertEqual(result["needed"], Decimal("2.400"))
        self.assertEqual(result["deficit"], Decimal("1.400"))
        self.assertEqual(result["bottles"], 1)
        self.assertEqual(result["coverage_percent"], 41)
        self.assertEqual(forecast_paint(4, Decimal("0.600"), Decimal("3.000"), Decimal("2.500"))["bottles"], 0)
        self.assertEqual(forecast_paint(10, Decimal("0.600"), Decimal("0"), Decimal("2.500"))["bottles"], 3)

    def test_exact_package_and_zero_units(self):
        self.assertEqual(forecast_paint(5, Decimal("0.600"), Decimal("0.500"), Decimal("2.500"))["bottles"], 1)
        self.assertEqual(forecast_paint(0, Decimal("0.600"), Decimal("0"), Decimal("2.500"))["deficit"], Decimal("0.000"))

    def test_categories_and_invalid_inputs(self):
        self.assertEqual(paint_category(" Imprimación "), "imprimacion")
        self.assertEqual(paint_category("imprimacion"), "imprimacion")
        self.assertEqual(paint_category("Esmalte"), "esmalte")
        for values in ((1, "0", "0", "1"), (1, "0.600", "0", "0"), (-1, "0.600", "0", "1")):
            with self.subTest(values=values), self.assertRaises(ValueError):
                forecast_paint(*values)
