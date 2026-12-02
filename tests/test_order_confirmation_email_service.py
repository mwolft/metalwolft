import copy
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from flask import Flask

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from api.order_confirmation_email_service import send_order_confirmation_email


def checkout_quote():
    return {
        "lines": [
            {
                "product_id": 7,
                "product_name": "Reja fija Pittsburgh",
                "quantity": 2,
                "alto": 30,
                "ancho": 30,
                "anclaje": "Sin obra: con agujeros interiores",
                "color": "satinado_blanco",
                "screw_option": "long_150",
                "screw_length_mm": 150,
                "screw_supplement": 8.95,
                "unit_price": 95.0,
                "line_total": 190.0,
            }
        ],
        "subtotal": 190.0,
        "shipping_cost": 0.0,
        "discount_amount": 9.5,
        "total_amount": 180.5,
    }


class OrderConfirmationEmailServiceTest(unittest.TestCase):
    def test_confirmation_includes_frozen_estimate_once(self):
        sent = []
        logger = SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None)
        order = SimpleNamespace(
            locator='AB1234', total_amount=180.5,
            original_delivery_start_at=date(2026, 12, 10),
            original_delivery_end_at=date(2026, 12, 15),
            estimated_delivery_at=date(2026, 12, 14),
        )
        send_order_confirmation_email(
            user=SimpleNamespace(email='cliente@example.test'), order=order,
            checkout_quote=checkout_quote(), customer_firstname='Sergio',
            mail_username='admin@example.test', logger=logger,
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )
        self.assertEqual(len(sent), 1)
        self.assertIn('Entrega estimada: entre el 10/12/2026 y el 15/12/2026', sent[0]['body'])
        self.assertIn('Fecha prevista: 14/12/2026', sent[0]['body'])

    def test_email_uses_multipart_order_contract_without_attachment_or_invoice_text(self):
        sent = []
        logger = SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None)
        user = SimpleNamespace(email="cliente@example.com")
        order = SimpleNamespace(locator="AB1234", total_amount=180.5)

        send_order_confirmation_email(
            user=user,
            order=order,
            checkout_quote=checkout_quote(),
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=logger,
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent[0]["subject"], "Hemos recibido tu pedido AB1234")
        self.assertEqual(sent[0]["recipients"], ["cliente@example.com", "admin@example.com"])
        self.assertNotIn("attachment_path", sent[0])
        self.assertNotIn("Factura", sent[0]["subject"])
        self.assertNotIn("factura", sent[0]["body"].lower())
        self.assertIn("Pedido: AB1234", sent[0]["body"])
        self.assertIn("Estado del pago: confirmado", sent[0]["body"])
        self.assertIn("Reja fija Pittsburgh", sent[0]["body"])
        self.assertIn("Cantidad: 2", sent[0]["body"])
        self.assertIn("Color: Blanco liso · Esmalte sintético", sent[0]["body"])
        self.assertIn("Instalación: Agujeros interiores", sent[0]["body"])
        self.assertIn("Tornillos: 150 mm (+8,95 €)", sent[0]["body"])
        self.assertIn("Envío: GRATIS", sent[0]["body"])
        self.assertIn("TOTAL: 180,50 €", sent[0]["body"])
        self.assertIn("<!doctype html>", sent[0]["html"])
        self.assertIn("Blanco liso · Esmalte sintético", sent[0]["html"])
        self.assertIn("Pago confirmado", sent[0]["html"])

    def test_recipient_and_greeting_prefer_frozen_confirmation_context(self):
        sent = []
        frozen_quote = checkout_quote()
        order = SimpleNamespace(
            locator="AB1234",
            total_amount=180.5,
            user=SimpleNamespace(email="account@example.com", firstname="Cuenta"),
            confirmed_order_context=SimpleNamespace(
                quote_snapshot=frozen_quote,
                customer_snapshot={
                    "email": "frozen@example.com",
                    "firstname": "Congelado",
                },
            ),
        )

        send_order_confirmation_email(
            user=order.user,
            order=order,
            checkout_quote={"lines": []},
            customer_firstname="Formulario",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent[0]["recipients"], ["frozen@example.com", "admin@example.com"])
        self.assertIn("Hola Congelado", sent[0]["body"])
        self.assertIn("Reja fija Pittsburgh", sent[0]["body"])

    def test_recipient_falls_back_to_legacy_checkout_customer_snapshot(self):
        sent = []
        order = SimpleNamespace(
            locator="AB1234",
            total_amount=180.5,
            user=SimpleNamespace(email="account@example.com", firstname="Cuenta"),
            checkout_session=SimpleNamespace(
                quote_snapshot=checkout_quote(),
                customer_snapshot={"email": "legacy@example.com", "firstname": "Legacy"},
            ),
        )

        send_order_confirmation_email(
            user=order.user,
            order=order,
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent[0]["recipients"], ["legacy@example.com", "admin@example.com"])
        self.assertIn("Hola Legacy", sent[0]["body"])

    def test_recipient_uses_order_user_only_when_no_snapshot_exists(self):
        sent = []
        order = SimpleNamespace(
            locator="AB1234",
            total_amount=180.5,
            user=SimpleNamespace(email="historical@example.com", firstname="Historico"),
        )

        send_order_confirmation_email(
            user=order.user,
            order=order,
            checkout_quote=checkout_quote(),
            customer_firstname="Formulario",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent[0]["recipients"], ["historical@example.com", "admin@example.com"])
        self.assertIn("Hola Historico", sent[0]["body"])

    def test_physical_line_labels_height_and_width_without_inverting_them(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0].update({"alto": 109, "ancho": 198})

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        expected_measurements = "Alto: 109 cm · Ancho: 198 cm"
        self.assertIn(expected_measurements, sent[0]["body"])
        self.assertIn(expected_measurements, sent[0]["html"])
        self.assertNotIn("Alto: 198 cm · Ancho: 109 cm", sent[0]["body"])
        self.assertIn("Instalación: Agujeros interiores", sent[0]["body"])
        self.assertIn("Color: Blanco liso · Esmalte sintético", sent[0]["body"])
        self.assertIn("Tornillos: 150 mm (+8,95 €)", sent[0]["body"])
        self.assertIn("Total: 190,00 €", sent[0]["body"])

    def test_design_service_uses_request_copy_and_explicit_height_and_width(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0].update(
            {
                "line_type": "design_service",
                "alto": 30,
                "ancho": 45,
            }
        )

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent[0]["subject"], "Hemos recibido tu solicitud de diseño AB1234")
        expected_receipt = "Hemos recibido correctamente tu solicitud de diseño AB1234."
        expected_measurements = "Alto 30 cm × Ancho 45 cm"
        for body in (sent[0]["body"], sent[0]["html"]):
            self.assertIn(expected_receipt, body)
            self.assertIn(expected_measurements, body)
            self.assertNotIn("Hemos recibido correctamente tu pedido", body)
            self.assertNotIn("Alto 45 cm × Ancho 30 cm", body)

    def test_email_uses_the_frozen_line_image_without_looking_up_a_product(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0]["image_url"] = "https://cdn.example.com/products/pittsburgh.webp"

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertIn('src="https://cdn.example.com/products/pittsburgh.webp"', sent[0]["html"])
        self.assertIn('width="96"', sent[0]["html"])
        self.assertIn("Total", sent[0]["html"])
        self.assertNotIn("Importe de línea", sent[0]["html"])

    def test_email_without_product_image_keeps_the_existing_line_content(self):
        sent = []

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=checkout_quote(),
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertNotIn("<img src=", sent[0]["html"])
        self.assertIn("Reja fija Pittsburgh", sent[0]["html"])
        self.assertIn("Total: 190,00 €", sent[0]["body"])

    def test_email_uses_the_matching_product_image_when_the_quote_has_no_frozen_url(self):
        sent = []
        product = SimpleNamespace(
            id=7,
            imagen="https://cdn.example.com/products/pittsburgh-live.webp",
            images=(),
        )
        query = MagicMock()
        query.options.return_value.filter.return_value.all.return_value = [product]
        fake_products = SimpleNamespace(
            id=SimpleNamespace(in_=lambda values: values),
            images=object(),
            query=query,
        )

        with (
            patch("api.order_confirmation_email_service.has_app_context", return_value=True),
            patch("api.order_confirmation_email_service.selectinload", return_value=None),
            patch("api.order_confirmation_email_service.Products", fake_products),
        ):
            send_order_confirmation_email(
                user=SimpleNamespace(email="cliente@example.com"),
                order=SimpleNamespace(locator="AB1234", total_amount=180.5),
                checkout_quote=checkout_quote(),
                customer_firstname="Sergio",
                mail_username="admin@example.com",
                logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
                send_email_func=lambda **kwargs: sent.append(kwargs) or True,
            )

        self.assertIn('src="https://cdn.example.com/products/pittsburgh-live.webp"', sent[0]["html"])

    def test_missing_line_total_is_not_recalculated_from_unit_price(self):
        sent = []
        errors = []
        logger = SimpleNamespace(
            info=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: errors.append(args),
        )
        quote_without_line_total = copy.deepcopy(checkout_quote())
        del quote_without_line_total["lines"][0]["line_total"]

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote_without_line_total,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=logger,
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertEqual(sent, [])
        logged_text = " ".join(str(value) for args in errors for value in args)
        self.assertIn("TransactionalEmailRenderError", logged_text)
        self.assertNotIn("95.0", logged_text)

    def test_email_uses_only_checkout_snapshot_for_shipping_address(self):
        sent = []
        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=checkout_quote(),
            customer_firstname="Sergio",
            customer_snapshot={
                "firstname": "Ana",
                "lastname": "Cliente",
                "billing_address": "Calle Fiscal 1",
                "billing_postal_code": "13001",
                "billing_city": "Ciudad Real",
                "shipping_address": "Calle Entrega 12",
                "shipping_postal_code": "28013",
                "shipping_city": "Madrid",
                "shipping_province": "Madrid",
                "shipping_country_code": "ES",
            },
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertIn("DIRECCI\u00d3N DE ENV\u00cdO", sent[0]["body"])
        self.assertIn("Calle Entrega 12", sent[0]["body"])
        self.assertIn("28013 Madrid", sent[0]["html"])
        self.assertNotIn("Calle Fiscal 1", sent[0]["body"])

    def test_uses_authoritative_line_total_and_standard_screw_label(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0].update({
            "unit_price": 1.0,
            "line_total": 191.23,
            "screw_option": "standard",
            "screw_length_mm": 100,
            "screw_supplement": 0,
        })

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(
                info=lambda *args, **kwargs: None,
                error=lambda *args, **kwargs: None,
            ),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertIn("Total: 191,23 €", sent[0]["body"])
        self.assertIn("Tornillos: 100 mm incluidos", sent[0]["body"])
        self.assertIn("Color: Blanco liso · Esmalte sintético", sent[0]["body"])
        self.assertNotIn("Total: 2,00 €", sent[0]["body"])

    def test_forge_color_includes_synthetic_enamel_in_text_and_html(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0]["color"] = "forja_gris"

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(
                info=lambda *args, **kwargs: None,
                error=lambda *args, **kwargs: None,
            ),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertIn("Color: Gris acero forja · Esmalte sintético", sent[0]["body"])
        self.assertIn("Gris acero forja · Esmalte sintético", sent[0]["html"])

    def test_claws_email_omits_screws(self):
        sent = []
        quote = checkout_quote()
        quote["lines"][0].update({
            "anclaje": "Con obra: con garras metálicas",
            "screw_option": "not_applicable",
            "screw_length_mm": None,
            "screw_supplement": 0,
            "unit_price": 149.95,
            "line_total": 299.90,
        })

        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=299.90),
            checkout_quote=quote,
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: None),
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        self.assertIn("Instalación: Garras metálicas", sent[0]["body"])
        self.assertIn("Color: Blanco liso · Esmalte sintético", sent[0]["body"])
        self.assertNotIn("Tornillos", sent[0]["body"])

    def test_real_flask_mail_mime_contains_plain_text_and_html(self):
        from api import email_routes

        sent = []
        logger = SimpleNamespace(
            info=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
        )
        send_order_confirmation_email(
            user=SimpleNamespace(email="cliente@example.com"),
            order=SimpleNamespace(locator="AB1234", total_amount=180.5),
            checkout_quote=checkout_quote(),
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=logger,
            send_email_func=lambda **kwargs: sent.append(kwargs) or True,
        )

        app = Flask(__name__)
        app.config.update(
            MAIL_DEFAULT_SENDER="no-reply@metalwolft.com",
            MAIL_SUPPRESS_SEND=True,
        )
        email_routes.mail.init_app(app)
        with app.app_context():
            with patch.object(email_routes.mail, "send") as send:
                self.assertTrue(email_routes.send_email(**sent[0]))
                mime_message = send.call_args.args[0]._message()

        content_types = [part.get_content_type() for part in mime_message.walk()]
        self.assertIn("multipart/alternative", content_types)
        self.assertIn("text/plain", content_types)
        self.assertIn("text/html", content_types)
        self.assertNotIn("application/pdf", content_types)

    def test_email_error_does_not_escape_service_or_log_provider_details(self):
        errors = []
        logger = SimpleNamespace(info=lambda *args, **kwargs: None, error=lambda *args, **kwargs: errors.append(args))
        user = SimpleNamespace(email="cliente@example.com")
        order = SimpleNamespace(locator="AB1234", total_amount=180.5)

        send_order_confirmation_email(
            user=user,
            order=order,
            checkout_quote=checkout_quote(),
            customer_firstname="Sergio",
            mail_username="admin@example.com",
            logger=logger,
            send_email_func=lambda **kwargs: (_ for _ in ()).throw(
                RuntimeError("smtp password secret")
            ),
        )

        self.assertTrue(errors)
        logged_text = " ".join(str(value) for args in errors for value in args)
        self.assertIn("RuntimeError", logged_text)
        self.assertNotIn("smtp password", logged_text)
        self.assertNotIn("secret", logged_text)

    def test_generic_transport_logging_does_not_include_raw_exception(self):
        from api import email_routes

        source = (SRC_DIR / "api/email_routes.py").read_text(encoding="utf-8")
        send_email_source = source[
            source.index("def send_email("):source.index("def get_admin_recipients")
        ]

        self.assertIn("type(exc).__name__", send_email_source)
        self.assertNotIn("str(exc)", send_email_source)
        self.assertNotIn("str(e)", send_email_source)

        app = Flask(__name__)
        app.config.update(
            MAIL_DEFAULT_SENDER="no-reply@metalwolft.com",
            MAIL_SUPPRESS_SEND=True,
        )
        email_routes.mail.init_app(app)
        with app.app_context():
            with patch.object(
                email_routes.mail,
                "send",
                side_effect=RuntimeError("smtp password secret"),
            ), patch.object(app.logger, "error") as log_error:
                self.assertFalse(
                    email_routes.send_email(
                        subject="Pedido",
                        recipients=["cliente@example.com"],
                        body="Texto",
                        html="<p>Texto</p>",
                    )
                )

        logged_text = " ".join(str(value) for value in log_error.call_args.args)
        self.assertIn("RuntimeError", logged_text)
        self.assertNotIn("smtp password", logged_text)
        self.assertNotIn("secret", logged_text)


if __name__ == "__main__":
    unittest.main()
