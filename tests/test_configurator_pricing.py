import importlib
import importlib.util
import sys
import types
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def ensure_optional_flask_modules_for_local_tests():
    if importlib.util.find_spec("flask") is None:
        fake_flask = types.ModuleType("flask")
        fake_flask.current_app = SimpleNamespace(
            config={},
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
        )
        fake_flask.jsonify = lambda *args, **kwargs: {"args": args, "kwargs": kwargs}
        fake_flask.url_for = lambda *args, **kwargs: ""
        sys.modules["flask"] = fake_flask

    if importlib.util.find_spec("flask_mail") is None:
        fake_flask_mail = types.ModuleType("flask_mail")

        class FakeMail:
            def send(self, message):
                return None

        class FakeMessage:
            def __init__(self, *args, **kwargs):
                pass

            def attach(self, *args, **kwargs):
                return None

        fake_flask_mail.Mail = FakeMail
        fake_flask_mail.Message = FakeMessage
        sys.modules["flask_mail"] = fake_flask_mail


ensure_optional_flask_modules_for_local_tests()

from api.utils import (
    ANCHORAGE_FRONT_PLATES,
    ANCHORAGE_INTERIOR_HOLES,
    ANCHORAGE_LEGACY_FRONT_HOLES,
    ANCHORAGE_METAL_CLAWS,
    DEFAULT_CONFIGURATOR_SCREW_OPTION,
    LEGACY_ANCHORAGE_RECONFIGURE_MESSAGE,
    SCREW_OPTION_LONG_150,
    SCREW_OPTION_NOT_APPLICABLE,
    build_configured_reja_quote,
    serialize_configurator_configuration,
)
from api.payment_amounts import validate_payment_amount

DEFAULT_COLOR = "satinado_blanco"
PRICE_M2 = 100.0


def quote(
    alto,
    ancho,
    anclaje=ANCHORAGE_INTERIOR_HOLES,
    color=DEFAULT_COLOR,
    screw_option=None,
    precio_m2=PRICE_M2,
):
    return build_configured_reja_quote(
        alto_cm=alto,
        ancho_cm=ancho,
        precio_m2=precio_m2,
        anclaje=anclaje,
        color=color,
        screw_option=screw_option,
    )


class FakeProductQuery:
    def __init__(self, *, exists=True, published=True, available_for_sale=True,
                 price=PRICE_M2, discounted_price=None):
        self.exists = exists
        self.published = published
        self.available_for_sale = available_for_sale
        self.price = price
        self.discounted_price = discounted_price

    def get(self, product_id):
        if not self.exists:
            return None
        return SimpleNamespace(
            id=product_id,
            nombre="Reja test",
            precio=self.price,
            precio_rebajado=self.discounted_price,
            published=self.published,
            available_for_sale=self.available_for_sale,
        )


def load_checkout_service_with_fake_models():
    fake_models = types.ModuleType("api.models")

    class FakeProducts:
        query = FakeProductQuery()

    fake_models.Products = FakeProducts
    original_models = sys.modules.get("api.models")
    sys.modules["api.models"] = fake_models

    try:
        checkout_module_path = SRC_DIR / "api" / "checkout_service.py"
        module_name = "checkout_service_under_test"
        spec = importlib.util.spec_from_file_location(module_name, checkout_module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if original_models is not None:
            sys.modules["api.models"] = original_models
        else:
            sys.modules.pop("api.models", None)


class ConfiguratorPricingTest(unittest.TestCase):
    def test_serialized_configuration_uses_the_authoritative_rules(self):
        configuration = serialize_configurator_configuration(7)

        self.assertEqual(configuration["schema_version"], 2)
        self.assertEqual(configuration["product_id"], 7)
        self.assertEqual(
            configuration["dimensions"],
            {
                "alto": {"min_cm": 30.0, "max_cm": 250.0},
                "ancho": {"min_cm": 30.0, "max_cm": 250.0},
                "max_sum_cm": 400.0,
            },
        )
        self.assertEqual(
            [option["supplement"] for option in configuration["anchorages"]],
            [0.0, 24.95, 49.95],
        )
        self.assertEqual(
            [option["enabled"] for option in configuration["anchorages"]],
            [True, True, True],
        )
        self.assertEqual(
            [option["screw_required"] for option in configuration["anchorages"]],
            [True, True, False],
        )
        self.assertEqual(configuration["screw_options"][ANCHORAGE_METAL_CLAWS], [])
        self.assertEqual(len(configuration["colors"]), 10)
        self.assertEqual(
            {option["finish"] for option in configuration["colors"]},
            {"liso", "forja"},
        )
        self.assertEqual(
            configuration["colors"][0]["label"],
            "Blanco liso",
        )
        self.assertTrue(
            all(option["description"] for option in configuration["anchorages"])
        )
        self.assertEqual(
            configuration["defaults"]["screw_option"],
            DEFAULT_CONFIGURATOR_SCREW_OPTION,
        )
        self.assertEqual(
            [
                option["length_mm"]
                for option in configuration["screw_options"][ANCHORAGE_INTERIOR_HOLES]
            ],
            [80, 150],
        )
        self.assertEqual(
            [
                option["length_mm"]
                for option in configuration["screw_options"][ANCHORAGE_FRONT_PLATES]
            ],
            [70, 150],
        )
        self.assertEqual(quote(30, 250)["base_unit_price"], PRICE_M2)
        with self.assertRaisesRegex(ValueError, "Dimensiones"):
            quote(151, 250)

    def test_authoritative_product_quote_returns_commercial_breakdown(self):
        checkout_service = load_checkout_service_with_fake_models()
        product = SimpleNamespace(
            id=7,
            precio=PRICE_M2,
            precio_rebajado=None,
            published=True,
            available_for_sale=True,
        )

        result = checkout_service.build_product_configuration_quote(
            product=product,
            alto=30,
            ancho=30,
            anclaje=ANCHORAGE_FRONT_PLATES,
            color=DEFAULT_COLOR,
            quantity=2,
        )

        self.assertEqual(
            result,
            {
                "product_id": 7,
                "quantity": 2,
                "alto": 30.0,
                "ancho": 30.0,
                "anclaje": ANCHORAGE_FRONT_PLATES,
                "color": DEFAULT_COLOR,
                "screw_option": DEFAULT_CONFIGURATOR_SCREW_OPTION,
                "screw_length_mm": 70,
                "currency": "EUR",
                "base_unit_price": 100.0,
                "anchorage_supplement": 24.95,
                "screw_supplement": 0.0,
                "unit_price": 124.95,
                "subtotal": 249.9,
            },
        )

    def test_authoritative_product_quote_is_idempotent(self):
        checkout_service = load_checkout_service_with_fake_models()
        product = SimpleNamespace(
            id=7,
            precio=PRICE_M2,
            precio_rebajado=None,
            published=True,
            available_for_sale=True,
        )
        configuration = {
            "product": product,
            "alto": 100,
            "ancho": 100,
            "anclaje": ANCHORAGE_INTERIOR_HOLES,
            "color": DEFAULT_COLOR,
        }

        first = checkout_service.build_product_configuration_quote(**configuration)
        second = checkout_service.build_product_configuration_quote(**configuration)

        self.assertEqual(first, second)

    def test_sub_square_metre_uses_one_square_metre_at_product_price(self):
        self.assertEqual(quote(30, 30)["unit_price"], PRICE_M2)

    def test_30x30_plates_adds_supplement_after_product_minimum(self):
        result = quote(30, 30, ANCHORAGE_FRONT_PLATES)

        self.assertEqual(result["base_unit_price"], PRICE_M2)
        self.assertEqual(result["anchorage_supplement"], 24.95)
        self.assertEqual(result["unit_price"], 124.95)

    def test_product_rate_is_the_minimum_and_area_price_starts_above_one_square_metre(self):
        self.assertEqual(quote(60, 60, precio_m2=139)["base_unit_price"], 139.0)
        self.assertEqual(quote(100, 50, precio_m2=139)["base_unit_price"], 139.0)
        self.assertEqual(quote(100, 100, precio_m2=139)["base_unit_price"], 139.0)
        self.assertEqual(quote(100, 150, precio_m2=139)["base_unit_price"], 208.5)
        self.assertEqual(quote(60, 60, precio_m2=160)["base_unit_price"], 160.0)
        self.assertEqual(quote(100, 150, precio_m2=160)["base_unit_price"], 240.0)

    def test_100x100_interior_uses_area_price(self):
        self.assertEqual(quote(100, 100)["unit_price"], 100.0)

    def test_100x100_plates_adds_supplement_once(self):
        self.assertEqual(quote(100, 100, ANCHORAGE_FRONT_PLATES)["unit_price"], 124.95)

    def test_interior_standard_uses_80_mm_without_supplement(self):
        result = quote(100, 100, screw_option=DEFAULT_CONFIGURATOR_SCREW_OPTION)

        self.assertEqual(result["screw_option"], DEFAULT_CONFIGURATOR_SCREW_OPTION)
        self.assertEqual(result["screw_length_mm"], 80)
        self.assertEqual(result["screw_supplement"], 0.0)
        self.assertEqual(result["unit_price"], 100.0)

    def test_interior_long_screws_add_authoritative_supplement(self):
        result = quote(100, 100, screw_option=SCREW_OPTION_LONG_150)

        self.assertEqual(result["screw_length_mm"], 150)
        self.assertEqual(result["screw_supplement"], 8.95)
        self.assertEqual(result["unit_price"], 108.95)

    def test_plates_standard_uses_70_mm_without_supplement(self):
        result = quote(100, 100, ANCHORAGE_FRONT_PLATES)

        self.assertEqual(result["screw_length_mm"], 70)
        self.assertEqual(result["screw_supplement"], 0.0)

    def test_plates_long_screws_add_authoritative_supplement(self):
        result = quote(
            100,
            100,
            ANCHORAGE_FRONT_PLATES,
            screw_option=SCREW_OPTION_LONG_150,
        )

        self.assertEqual(result["screw_length_mm"], 150)
        self.assertEqual(result["screw_supplement"], 8.95)
        self.assertEqual(result["unit_price"], 133.9)

    def test_legacy_payload_without_screw_option_defaults_to_standard(self):
        result = quote(100, 100, ANCHORAGE_INTERIOR_HOLES)

        self.assertEqual(result["screw_option"], DEFAULT_CONFIGURATOR_SCREW_OPTION)
        self.assertEqual(result["screw_length_mm"], 80)

    def test_unknown_or_non_string_screw_option_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "torniller"):
            quote(100, 100, screw_option="invented")
        with self.assertRaisesRegex(ValueError, "torniller"):
            quote(100, 100, screw_option=150)

    def test_metal_claws_are_priced_without_screws(self):
        result = quote(100, 100, ANCHORAGE_METAL_CLAWS)

        self.assertEqual(result["anchorage_supplement"], 49.95)
        self.assertEqual(result["screw_option"], SCREW_OPTION_NOT_APPLICABLE)
        self.assertIsNone(result["screw_length_mm"])
        self.assertEqual(result["screw_supplement"], 0.0)
        self.assertEqual(result["unit_price"], 149.95)

    def test_metal_claws_reject_screw_options(self):
        with self.assertRaisesRegex(ValueError, "no admite"):
            quote(100, 100, ANCHORAGE_METAL_CLAWS, screw_option=SCREW_OPTION_LONG_150)

    def test_unknown_anchorage_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "instalaci"):
            quote(100, 100, "Anclaje inventado")

    def test_legacy_front_holes_are_rejected_with_reconfigure_message(self):
        with self.assertRaisesRegex(ValueError, "Vuelve a configurar"):
            quote(100, 100, ANCHORAGE_LEGACY_FRONT_HOLES)

    def test_unknown_color_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "color"):
            quote(100, 100, color="ral_inventado")

    def test_sum_400_is_valid(self):
        self.assertEqual(quote(150, 250)["unit_price"], 375.0)

    def test_sum_401_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Dimensiones"):
            quote(151, 250)

    def test_checkout_ignores_manipulated_frontend_unit_price(self):
        checkout_service = load_checkout_service_with_fake_models()
        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 2,
                        "alto": 30,
                        "ancho": 30,
                        "anclaje": ANCHORAGE_FRONT_PLATES,
                        "color": DEFAULT_COLOR,
                        "precio_total": 0.01,
                    }
                ]
            )

        line = checkout_quote["lines"][0]
        self.assertEqual(line["unit_price"], 124.95)
        self.assertEqual(line["line_total"], 249.9)
        self.assertEqual(line["frontend_unit_price"], 0.01)
        self.assertEqual(line["price_difference"], -124.94)
        self.assertEqual(checkout_quote["subtotal"], 249.9)

    def test_30x30_interior_cart_quote_matches_checkout_unit_price(self):
        checkout_service = load_checkout_service_with_fake_models()
        cart_quote = quote(30, 30, ANCHORAGE_INTERIOR_HOLES)

        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 1,
                        "alto": 30,
                        "ancho": 30,
                        "anclaje": ANCHORAGE_INTERIOR_HOLES,
                        "color": DEFAULT_COLOR,
                        "precio_total": 0.01,
                    }
                ]
            )

        self.assertEqual(cart_quote["unit_price"], 100.0)
        self.assertEqual(checkout_quote["lines"][0]["unit_price"], 100.0)
        self.assertEqual(checkout_quote["lines"][0]["line_total"], 100.0)

    def test_30x30_plates_cart_quote_matches_checkout_unit_price(self):
        checkout_service = load_checkout_service_with_fake_models()
        cart_quote = quote(30, 30, ANCHORAGE_FRONT_PLATES)

        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 1,
                        "alto": 30,
                        "ancho": 30,
                        "anclaje": ANCHORAGE_FRONT_PLATES,
                        "color": DEFAULT_COLOR,
                        "precio_total": 0.01,
                    }
                ]
            )

        self.assertEqual(cart_quote["unit_price"], 124.95)
        self.assertEqual(checkout_quote["lines"][0]["unit_price"], 124.95)
        self.assertEqual(checkout_quote["lines"][0]["line_total"], 124.95)

    def test_quantity_two_plates_keeps_unit_price_and_multiplies_line_total(self):
        checkout_service = load_checkout_service_with_fake_models()

        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 2,
                        "alto": 30,
                        "ancho": 30,
                        "anclaje": ANCHORAGE_FRONT_PLATES,
                        "color": DEFAULT_COLOR,
                        "precio_total": 0.01,
                    }
                ]
            )

        self.assertEqual(checkout_quote["lines"][0]["unit_price"], 124.95)
        self.assertEqual(checkout_quote["lines"][0]["line_total"], 249.9)

    def test_checkout_uses_same_configured_price_as_cart_quote(self):
        checkout_service = load_checkout_service_with_fake_models()
        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 1,
                        "alto": 100,
                        "ancho": 100,
                        "anclaje": ANCHORAGE_FRONT_PLATES,
                        "color": DEFAULT_COLOR,
                        "precio_total": 100.0,
                    }
                ]
            )

        expected = quote(100, 100, ANCHORAGE_FRONT_PLATES)["unit_price"]
        self.assertEqual(checkout_quote["lines"][0]["unit_price"], expected)

    def test_free_shipping_threshold_boundaries(self):
        checkout_service = load_checkout_service_with_fake_models()
        for subtotal, expected_shipping in (
            (149, 21), (150, 21), (169, 21), (169.99, 21),
            (170, 0), (170.01, 0),
        ):
            with self.subTest(subtotal=subtotal):
                with patch.object(checkout_service.Products, "query", FakeProductQuery(price=subtotal)):
                    result = checkout_service.build_checkout_quote(raw_products=[{
                        "product_id": 1,
                        "quantity": 1,
                        "alto": 100,
                        "ancho": 100,
                        "anclaje": ANCHORAGE_INTERIOR_HOLES,
                        "color": DEFAULT_COLOR,
                    }])
                self.assertEqual(result["subtotal"], subtotal)
                self.assertEqual(result["shipping_cost"], expected_shipping)
                self.assertEqual(result["total_amount"], subtotal + expected_shipping)

    def test_quantity_supplements_sale_price_and_discount_use_backend_shipping(self):
        checkout_service = load_checkout_service_with_fake_models()
        item = {
            "product_id": 1,
            "quantity": 2,
            "alto": 100,
            "ancho": 100,
            "anclaje": ANCHORAGE_INTERIOR_HOLES,
            "color": DEFAULT_COLOR,
        }
        with patch.object(checkout_service.Products, "query", FakeProductQuery(price=85)):
            result = checkout_service.build_checkout_quote(raw_products=[item], discount_code="WOLFT15")
        self.assertEqual(result["subtotal"], 170)
        self.assertEqual(result["shipping_cost"], 0)
        self.assertEqual(result["total_amount"], 144.5)
        self.assertEqual(result["lines"][0]["line_total"], 170)

        with patch.object(checkout_service.Products, "query", FakeProductQuery(price=180, discounted_price=160)):
            result = checkout_service.build_checkout_quote(raw_products=[{**item, "quantity": 1}])
        self.assertEqual(result["subtotal"], 160)
        self.assertEqual(result["shipping_cost"], 21)

        with patch.object(checkout_service.Products, "query", FakeProductQuery(price=145.05)):
            result = checkout_service.build_checkout_quote(raw_products=[{
                **item, "quantity": 1, "anclaje": ANCHORAGE_FRONT_PLATES,
            }])
        self.assertEqual(result["subtotal"], 170)
        self.assertEqual(result["shipping_cost"], 0)

    def test_special_shipping_overrides_free_shipping(self):
        checkout_service = load_checkout_service_with_fake_models()
        for height, width, expected_shipping in ((180, 100, 59), (230, 100, 99)):
            with self.subTest(height=height):
                with patch.object(checkout_service.Products, "query", FakeProductQuery(price=170)):
                    result = checkout_service.build_checkout_quote(raw_products=[{
                        "product_id": 1,
                        "quantity": 2,
                        "alto": height,
                        "ancho": width,
                        "anclaje": ANCHORAGE_INTERIOR_HOLES,
                        "color": DEFAULT_COLOR,
                    }])
                self.assertGreaterEqual(result["subtotal"], 170)
                self.assertEqual(result["shipping_cost"], expected_shipping)

    def test_long_screw_total_is_shared_by_stripe_and_paypal(self):
        checkout_service = load_checkout_service_with_fake_models()
        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            checkout_quote = checkout_service.build_checkout_quote(
                raw_products=[
                    {
                        "product_id": 1,
                        "quantity": 1,
                        "alto": 30,
                        "ancho": 30,
                        "anclaje": ANCHORAGE_INTERIOR_HOLES,
                        "color": DEFAULT_COLOR,
                        "screw_option": SCREW_OPTION_LONG_150,
                    }
                ]
            )

        self.assertEqual(checkout_quote["subtotal"], 108.95)
        self.assertEqual(checkout_quote["total_amount"], 129.95)
        self.assertEqual(
            validate_payment_amount("stripe", checkout_quote["total_amount"]),
            Decimal("129.95"),
        )
        self.assertEqual(
            validate_payment_amount("paypal", checkout_quote["total_amount"]),
            Decimal("129.95"),
        )

    def test_checkout_rejects_legacy_front_holes_with_clear_message(self):
        checkout_service = load_checkout_service_with_fake_models()
        with patch.object(checkout_service.Products, "query", FakeProductQuery(), create=True):
            with self.assertRaisesRegex(ValueError, "Vuelve a configurar"):
                checkout_service.build_checkout_quote(
                    raw_products=[
                        {
                            "product_id": 1,
                            "quantity": 1,
                            "alto": 100,
                            "ancho": 100,
                            "anclaje": ANCHORAGE_LEGACY_FRONT_HOLES,
                            "color": DEFAULT_COLOR,
                            "precio_total": 100.0,
                        }
                    ]
                )

        self.assertIn("Vuelve a configurar", LEGACY_ANCHORAGE_RECONFIGURE_MESSAGE)

    def test_checkout_quote_accepts_available_product(self):
        checkout_service = load_checkout_service_with_fake_models()

        result = checkout_service.build_checkout_quote(
            raw_products=[
                {
                    "product_id": 1,
                    "quantity": 1,
                    "alto": 30,
                    "ancho": 30,
                    "anclaje": ANCHORAGE_INTERIOR_HOLES,
                    "color": DEFAULT_COLOR,
                }
            ]
        )

        self.assertEqual(result["lines"][0]["product_id"], 1)

    def test_checkout_quote_rejects_unavailable_product(self):
        checkout_service = load_checkout_service_with_fake_models()
        unavailable_query = FakeProductQuery(available_for_sale=False)

        with patch.object(
            checkout_service.Products,
            "query",
            unavailable_query,
            create=True,
        ):
            with patch.object(
                checkout_service,
                "build_configured_reja_quote",
            ) as pricing:
                with self.assertRaisesRegex(ValueError, "no esta disponible"):
                    checkout_service.build_checkout_quote(
                        raw_products=[
                            {
                                "product_id": 1,
                                "quantity": 1,
                                "alto": 30,
                                "ancho": 30,
                                "anclaje": ANCHORAGE_INTERIOR_HOLES,
                                "color": DEFAULT_COLOR,
                                "available_for_sale": True,
                            }
                        ]
                    )
                pricing.assert_not_called()

    def test_checkout_quote_rejects_unpublished_product(self):
        checkout_service = load_checkout_service_with_fake_models()
        with patch.object(checkout_service.Products, "query", FakeProductQuery(published=False), create=True):
            with self.assertRaisesRegex(ValueError, "no esta disponible"):
                checkout_service.build_checkout_quote(raw_products=[{
                    "product_id": 1,
                    "alto": 30,
                    "ancho": 30,
                    "anclaje": ANCHORAGE_INTERIOR_HOLES,
                    "color": DEFAULT_COLOR,
                }])

    def test_checkout_quote_rejects_missing_product(self):
        checkout_service = load_checkout_service_with_fake_models()
        missing_query = FakeProductQuery(exists=False)

        with patch.object(
            checkout_service.Products,
            "query",
            missing_query,
            create=True,
        ):
            with self.assertRaisesRegex(ValueError, "no encontrado"):
                checkout_service.build_checkout_quote(
                    raw_products=[
                        {
                            "product_id": 999,
                            "quantity": 1,
                            "alto": 30,
                            "ancho": 30,
                            "anclaje": ANCHORAGE_INTERIOR_HOLES,
                            "color": DEFAULT_COLOR,
                        }
                    ]
                )


if __name__ == "__main__":
    unittest.main()
