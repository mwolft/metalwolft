import base64
import importlib.util
import re
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SRC_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC_DIR))
HAS_DEPS = all(importlib.util.find_spec(name) for name in (
    "flask", "flask_admin", "flask_sqlalchemy", "sqlalchemy", "slugify"
))

if HAS_DEPS:
    from flask import Flask, request
    from flask_admin import Admin
    import api.admin as admin_module
    from api.admin_csrf import submitted_admin_csrf_token, valid_admin_csrf_token
    from api.models import Cart, Categories, Orders, Products, Users, db


@unittest.skipUnless(HAS_DEPS, "Flask-Admin test dependencies are not installed")
class OrderInvoiceCsrfTest(unittest.TestCase):
    def setUp(self):
        admin_module.ADMIN_USER = "test-admin"
        admin_module.ADMIN_PW = "test-password"
        self.app = Flask(__name__)
        self.app.config.update(
            SECRET_KEY="isolated-csrf-test-key",
            SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(self.app)
        admin = Admin(self.app, url="/admin")
        admin.add_view(admin_module.OrderAdminView(Orders, db.session))
        admin.add_view(admin_module.CartAdminView(Cart, db.session))

        @self.app.before_request
        def protect_admin_writes():
            if request.path.startswith("/admin/") and request.method == "POST":
                if not admin_module._admin_credentials_valid(request.authorization or {}):
                    return "Login required", 401
                if not valid_admin_csrf_token(submitted_admin_csrf_token()):
                    return "Invalid or expired CSRF token", 400

        with self.app.app_context():
            db.create_all()
            order = Orders(locator="TEST0001", total_amount=150, order_status="pendiente")
            db.session.add(order)
            user = Users(email="synthetic@example.test", firstname="Demo")
            category = Categories(nombre="Sintética", slug="synthetic")
            db.session.add_all((user, category))
            db.session.flush()
            product = Products(
                nombre="Reja sintética", descripcion="Solo pruebas", precio=150,
                categoria_id=category.id,
            )
            db.session.add(product)
            db.session.flush()
            cart = Cart(
                usuario_id=user.id, producto_id=product.id, precio_total=150,
                added_at=datetime(2026, 12, 1, 12, 0),
            )
            db.session.add(cart)
            db.session.commit()
            self.order_id = order.id
            self.cart_id = cart.id
        self.client = self.app.test_client()
        auth = base64.b64encode(b"test-admin:test-password").decode("ascii")
        self.headers = {"Authorization": f"Basic {auth}"}

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_browser_detail_form_requires_token_and_rejects_fiscal_payload(self):
        detail = self.client.get(
            f"/admin/orders/details/?id={self.order_id}", headers=self.headers
        )
        self.assertEqual(detail.status_code, 200)
        form = re.search(
            rb'<form[^>]+action="([^"]*issue-invoice[^"]*)"[^>]*>\s*'
            rb'<input type="hidden" name="csrf_token" value="([^"]+)">',
            detail.data,
        )
        self.assertIsNotNone(form)
        url, token = (value.decode() for value in form.groups())
        with patch("api.admin.issue_invoice_for_order", return_value=SimpleNamespace(
            created=True, invoice_number="F2026000001"
        )) as issue, patch(
            "api.admin.select_invoice_confirmation_context_for_invoice",
            return_value=(object(), None),
        ), patch("api.admin.build_invoice_issuer_from_config", return_value=object()):
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 400)
            issue.assert_not_called()
            injected = self.client.post(
                url, data={"csrf_token": token, "amount": "1"}, headers=self.headers
            )
            self.assertEqual(injected.status_code, 302)
            issue.assert_not_called()
            valid = self.client.post(url, data={"csrf_token": token}, headers=self.headers)
            self.assertEqual(valid.status_code, 302)
            issue.assert_called_once()

    def test_all_python_generated_post_forms_include_csrf(self):
        source = (SRC_DIR / "api" / "admin.py").read_text(encoding="utf-8")
        for form in re.finditer(r"'<form method=\"post\".*?'</form>'", source, re.S):
            with self.subTest(form=form.group(0)[:80]):
                self.assertIn('name=\"csrf_token\"', form.group(0))

    def test_cart_reminder_form_requires_token_and_reaches_mock_service(self):
        listing = self.client.get("/admin/cart/", headers=self.headers)
        self.assertEqual(listing.status_code, 200)
        form = re.search(
            rb'<form[^>]+action="([^"]*send-cart-reminder[^"]*)"[^>]*>\s*'
            rb'<input type="hidden" name="csrf_token" value="([^"]+)">',
            listing.data,
        )
        self.assertIsNotNone(form)
        url, token = (value.decode() for value in form.groups())
        with patch("api.admin.send_manual_cart_reminder") as send:
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 400)
            send.assert_not_called()
            self.assertEqual(
                self.client.post(url, data={"csrf_token": token}, headers=self.headers).status_code,
                302,
            )
            send.assert_called_once()


if __name__ == "__main__":
    unittest.main()
