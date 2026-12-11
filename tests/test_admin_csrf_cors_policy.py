import base64
import importlib
import os
import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from flask import Flask, make_response
from wtforms.csrf.session import SessionCSRF


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from api.admin_csrf import issue_admin_csrf_token, valid_admin_csrf_token  # noqa: E402
from api.cors_policy import allowed_browser_origins, apply_cors_policy  # noqa: E402


class AdminCsrfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {
            "APP_ENV": "test", "DATABASE_URL": "sqlite:///:memory:",
            "FLASK_APP_KEY": "isolated-csrf-test-only",
        }):
            cls.app_module = importlib.import_module("app")
        cls.admin = importlib.import_module("api.admin")
        cls.db = importlib.import_module("api.models").db
        cls.categories = importlib.import_module("api.models").Categories

    def setUp(self):
        self.original_credentials = self.admin.ADMIN_USER, self.admin.ADMIN_PW
        self.admin.ADMIN_USER, self.admin.ADMIN_PW = "isolated-admin", "isolated-secret"
        self.app = self.app_module.app
        self.app.config["TESTING"] = True
        self.app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {}
        self.context = self.app.app_context()
        self.context.push()
        self.db.create_all()
        self.client = self.app.test_client()
        self.auth = {
            "Authorization": "Basic " + base64.b64encode(b"isolated-admin:isolated-secret").decode()
        }

    def tearDown(self):
        self.db.session.remove()
        self.db.drop_all()
        self.context.pop()
        self.admin.ADMIN_USER, self.admin.ADMIN_PW = self.original_credentials

    def token(self):
        page = self.client.get("/admin/categories/new/", headers=self.auth)
        self.assertEqual(page.status_code, 200)
        return re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', page.data).group(1).decode()

    def test_create_requires_valid_token_and_basic_auth(self):
        token = self.token()
        data = {"nombre": "Synthetic", "slug": "synthetic", "descripcion": "Only test"}
        self.assertEqual(self.client.post("/admin/categories/new/", data=data).status_code, 401)
        self.assertEqual(self.client.post("/admin/categories/new/", data=data, headers=self.auth).status_code, 400)
        self.assertEqual(self.client.post("/admin/categories/new/", data={**data, "csrf_token": "wrong"}, headers=self.auth).status_code, 400)
        other_client = self.app.test_client()
        self.assertEqual(other_client.post(
            "/admin/categories/new/", data={**data, "csrf_token": "20000101000000##fake"},
            headers=self.auth,
        ).status_code, 400)
        self.assertEqual(self.categories.query.count(), 0)
        saved = self.client.post("/admin/categories/new/", data={**data, "csrf_token": token}, headers=self.auth)
        self.assertEqual(saved.status_code, 302)
        self.assertEqual(self.categories.query.count(), 1)

    def test_expired_token_is_rejected(self):
        with self.app.test_request_context("/admin/"):
            with patch.object(SessionCSRF, "now", return_value=datetime.now() - timedelta(hours=1)):
                expired = issue_admin_csrf_token()
            self.assertFalse(valid_admin_csrf_token(expired))

    def test_custom_admin_write_rejects_missing_token_before_side_effect(self):
        self.token()
        with patch("api.admin.save_regular_prices") as save_prices, patch("api.admin.issue_invoice_for_order") as issue_invoice:
            response = self.client.post("/admin/productprices/", json={"changes": []}, headers=self.auth)
            invoice_response = self.client.post("/admin/orders/issue-invoice/1", headers=self.auth)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(invoice_response.status_code, 400)
        save_prices.assert_not_called()
        issue_invoice.assert_not_called()

    def test_valid_ajax_token_reaches_price_handler(self):
        page = self.client.get("/admin/productprices/", headers=self.auth)
        token = re.search(rb'data-csrf="([^"]+)"', page.data).group(1).decode()
        with patch("api.admin.save_regular_prices", return_value=0) as save_prices, patch(
            "api.admin.revalidate_product_prices_cache", return_value=True
        ):
            response = self.client.post(
                "/admin/productprices/", json={"changes": []},
                headers={**self.auth, "X-CSRF-Token": token},
            )
        self.assertEqual(response.status_code, 200)
        save_prices.assert_called_once()


class CorsPolicyTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.after_request(lambda response: apply_cors_policy(response, "production"))
        self.app.add_url_rule("/api/categories", "catalog", lambda: "ok")
        self.app.add_url_rule("/api/cart", "cart", lambda: "ok", methods=["GET", "POST"])
        self.app.add_url_rule("/api/webhook", "webhook", lambda: "ok", methods=["POST"])
        self.app.add_url_rule("/admin/", "admin", lambda: make_response("ok", 401))
        self.client = self.app.test_client()

    def test_public_read_is_wildcard_without_credentials(self):
        response = self.client.get("/api/categories", headers={"Origin": "https://untrusted.example"})
        self.assertEqual(response.headers.get("Access-Control-Allow-Origin"), "*")
        self.assertNotIn("Access-Control-Allow-Credentials", response.headers)

    def test_authenticated_api_allows_only_named_origin(self):
        allowed = self.client.get("/api/cart", headers={"Origin": "https://www.metalwolft.com"})
        rejected = self.client.get("/api/cart", headers={"Origin": "https://untrusted.example"})
        self.assertEqual(allowed.headers.get("Access-Control-Allow-Origin"), "https://www.metalwolft.com")
        self.assertNotIn("Access-Control-Allow-Origin", rejected.headers)
        self.assertEqual(allowed.headers.get("Access-Control-Allow-Credentials"), "true")
        self.assertNotIn("Access-Control-Allow-Credentials", rejected.headers)

    def test_preflight_admin_and_webhook_have_no_cors(self):
        headers = {"Origin": "https://www.metalwolft.com", "Access-Control-Request-Method": "POST"}
        preflight = self.client.open("/api/cart", method="OPTIONS", headers=headers)
        self.assertIn("Authorization", preflight.headers["Access-Control-Allow-Headers"])
        self.assertNotIn("Access-Control-Allow-Origin", self.client.get("/admin/", headers=headers).headers)
        self.assertNotIn("Access-Control-Allow-Origin", self.client.post("/api/webhook", headers=headers).headers)

    def test_exact_codespace_origin_is_development_only(self):
        with patch.dict(os.environ, {"CODESPACE_NAME": "synthetic-space"}):
            origin = "https://synthetic-space-3002.app.github.dev"
            self.assertIn(origin, allowed_browser_origins("development"))
            self.assertNotIn(origin, allowed_browser_origins("production"))

    def test_legacy_wildcard_headers_are_removed_on_restricted_route(self):
        @self.app.route("/api/legacy")
        def legacy():
            response = make_response("ok")
            response.headers.add("Access-Control-Allow-Origin", "*")
            response.headers.add("Access-Control-Allow-Origin", "*")
            response.headers["Access-Control-Allow-Credentials"] = "true"
            return response

        response = self.client.get("/api/legacy", headers={"Origin": "https://untrusted.example"})
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        self.assertNotIn("Access-Control-Allow-Credentials", response.headers)


if __name__ == "__main__":
    unittest.main()
