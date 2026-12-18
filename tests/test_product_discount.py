import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api.models import Categories, Products
from api.product_discount import calculate_discount_percentage


class ProductDiscountTest(unittest.TestCase):
    def test_percentage_uses_integer_floor(self):
        self.assertEqual(calculate_discount_percentage(317, 285.30), 10)
        self.assertEqual(calculate_discount_percentage(317, 285.31), 9)
        self.assertEqual(calculate_discount_percentage(317, 316.99), 0)
        self.assertEqual(calculate_discount_percentage(317, None), None)

    def test_invalid_sale_prices_are_rejected(self):
        for price in (0, -1, 317, 318, float("nan"), float("inf"), "invalid"):
            with self.subTest(price=price), self.assertRaises(ValueError):
                calculate_discount_percentage(317, price)

    def test_api_ignores_stored_percentage(self):
        category = Categories(nombre="Rejas", descripcion="Prueba", slug="rejas")
        product = Products(nombre="Reja", slug="reja", descripcion="Prueba",
                           categoria=category, precio=317, precio_rebajado=285.30,
                           porcentaje_rebaja=99)
        self.assertEqual(product.serialize()["porcentaje_rebaja"], 10)
        product.precio_rebajado = None
        self.assertIsNone(product.serialize()["porcentaje_rebaja"])


if __name__ == "__main__":
    unittest.main()
