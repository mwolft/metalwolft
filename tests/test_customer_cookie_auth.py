import os
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import bcrypt
from flask import Flask, jsonify
from flask_jwt_extended import JWTManager, create_access_token, decode_token, jwt_required

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api.cors_policy import apply_cors_policy
from api.credential_security import register_credential_revocation
from api.customer_cookie_auth import configure_customer_cookie_auth
from api.jwt_utils import create_user_access_token
from api.models import CheckoutSessions, Users, db
from api.routes import api


ORIGIN = "https://www.metalwolft.com"


class CustomerCookieAuthTest(unittest.TestCase):
    def setUp(self):
        database_url = os.getenv("TEST_DATABASE_URL", "sqlite:///:memory:")
        if database_url != "sqlite:///:memory:":
            target = urlsplit(database_url)
            if (target.scheme != "postgresql" or target.hostname != "127.0.0.1"
                    or target.port != 55432 or target.username != "mw_test"
                    or target.path != "/mw_cookie_auth_test"):
                raise RuntimeError("Cookie auth tests require the dedicated local PostgreSQL database.")
        self.app = Flask(__name__)
        self.app.config.update(
            TESTING=True, APP_ENV="test", JWT_SECRET_KEY="isolated-cookie-test-key",
            SQLALCHEMY_DATABASE_URI=database_url, SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        configure_customer_cookie_auth(self.app, "test")
        manager = JWTManager(self.app)
        register_credential_revocation(manager)
        db.init_app(self.app)
        self.app.register_blueprint(api, url_prefix="/api")
        self.writes = 0

        @self.app.route("/api/test-write", methods=["POST"])
        @jwt_required()
        def protected_write():
            self.writes += 1
            return jsonify({"saved": True})

        @self.app.route("/admin/test", methods=["POST"])
        def admin_test():
            return jsonify({"admin_auth_independent": True})

        @self.app.after_request
        def cors(response):
            return apply_cors_policy(response, "test")

        with self.app.app_context():
            if database_url.startswith("postgresql:"):
                db.metadata.create_all(bind=db.engine, tables=[Users.__table__])
            else:
                db.create_all()
            self.ana = Users(
                email="ana@example.test", firstname="Ana", is_active=True, is_admin=False,
                password=bcrypt.hashpw(b"synthetic-only", bcrypt.gensalt()).decode(),
            )
            self.bea = Users(email="bea@example.test", firstname="Bea", is_active=True, is_admin=False, password="synthetic")
            db.session.add_all([self.ana, self.bea])
            db.session.flush()
            if not database_url.startswith("postgresql:"):
                db.session.add_all([
                    CheckoutSessions(user_id=self.ana.id, public_checkout_token="checkout-ana-stripe", payment_intent_id="pi_ana_test", payment_provider="stripe", quote_snapshot={}),
                    CheckoutSessions(user_id=self.ana.id, public_checkout_token="checkout-ana-paypal", payment_provider="paypal", quote_snapshot={}),
                ])
            db.session.commit()
            self.ana_id, self.bea_id = self.ana.id, self.bea.id
            self.ana_token = create_user_access_token(self.ana)
            self.bea_token = create_user_access_token(self.bea)
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            if self.app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql:"):
                db.metadata.drop_all(bind=db.engine, tables=[Users.__table__])
            else:
                db.drop_all()

    def exchange(self, token=None, origin=ORIGIN):
        return self.client.post(
            "/api/auth/session/exchange",
            headers={"Origin": origin, "Authorization": f"Bearer {token or self.ana_token}"},
        )

    def test_exchange_cookie_attributes_and_original_expiration(self):
        response = self.exchange()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["user"], {"id": self.ana_id, "firstname": "Ana"})
        self.assertNotIn("access_token", response.json)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        cookie = response.headers.getlist("Set-Cookie")[0]
        for attribute in ("__Host-mw_access=", "HttpOnly", "Secure", "SameSite=Lax", "Path=/", "Max-Age="):
            self.assertIn(attribute, cookie)
        self.assertNotIn("Domain=", cookie)
        encoded = cookie.split(";", 1)[0].split("=", 1)[1]
        with self.app.app_context():
            self.assertLessEqual(decode_token(encoded)["exp"], decode_token(self.ana_token)["exp"])
        session = self.client.get("/api/auth/session", headers={"Origin": ORIGIN})
        self.assertEqual(session.status_code, 200)
        self.assertEqual(session.json["user"]["id"], self.ana_id)
        self.assertTrue(session.json["csrf_token"])
        self.assertEqual(session.headers["Cache-Control"], "no-store")
        profile = self.client.get("/api/me", headers={"Origin": ORIGIN})
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(profile.json["id"], self.ana_id)
        self.assertEqual(profile.headers["Cache-Control"], "no-store")

    def test_expired_or_revoked_token_cannot_be_exchanged(self):
        with self.app.app_context():
            expired = create_access_token(identity=str(self.ana_id), expires_delta=timedelta(seconds=-1))
        self.assertNotEqual(self.exchange(expired).status_code, 200)
        with self.app.app_context():
            user = db.session.get(Users, self.ana_id)
            user.credential_version += 1
            db.session.commit()
        self.assertNotEqual(self.exchange().status_code, 200)

    def test_existing_cookie_is_revoked_and_admin_token_cannot_be_exchanged(self):
        self.assertEqual(self.exchange().status_code, 200)
        with self.app.app_context():
            user = db.session.get(Users, self.ana_id)
            user.credential_version += 1
            admin = Users(email="admin@example.test", is_active=True, is_admin=True, password="synthetic")
            db.session.add(admin)
            db.session.commit()
            admin_token = create_user_access_token(admin)
        self.assertNotEqual(self.client.get("/api/auth/session", headers={"Origin": ORIGIN}).status_code, 200)
        admin_exchange = self.app.test_client().post(
            "/api/auth/session/exchange",
            headers={"Origin": ORIGIN, "Authorization": f"Bearer {admin_token}"},
        )
        self.assertEqual(admin_exchange.status_code, 401)

    def test_legacy_header_token_without_csrf_can_be_exchanged_without_extension(self):
        legacy_app = Flask("legacy-header-jwt")
        legacy_app.config.update(
            JWT_SECRET_KEY=self.app.config["JWT_SECRET_KEY"],
            JWT_TOKEN_LOCATION=["headers"],
            JWT_COOKIE_CSRF_PROTECT=False,
        )
        JWTManager(legacy_app)
        with legacy_app.app_context():
            old_token = create_access_token(identity=str(self.ana_id), additional_claims={"credential_version": 0})
            old_claims = decode_token(old_token)
        self.assertNotIn("csrf", old_claims)
        exchange = self.exchange(old_token)
        self.assertEqual(exchange.status_code, 200)
        self.assertTrue(exchange.json["csrf_token"])
        cookie = exchange.headers.getlist("Set-Cookie")[0].split(";", 1)[0].split("=", 1)[1]
        with self.app.app_context():
            new_claims = decode_token(cookie)
        self.assertLessEqual(new_claims["exp"], old_claims["exp"])

    def test_csrf_and_simultaneous_credentials(self):
        session = self.exchange().json
        csrf = session["csrf_token"]
        self.assertNotEqual(self.client.post("/api/test-write", headers={"Origin": ORIGIN}).status_code, 200)
        self.assertNotEqual(self.client.post("/api/test-write", headers={"Origin": ORIGIN, "X-CSRF-TOKEN": "wrong"}).status_code, 200)
        self.assertNotEqual(self.client.post("/api/test-write", headers={"Origin": ORIGIN, "Authorization": f"Bearer {self.ana_token}"}).status_code, 200)
        self.assertEqual(self.writes, 0)
        valid = self.client.post("/api/test-write", headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf})
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(self.writes, 1)
        both_valid = self.client.post("/api/test-write", headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf, "Authorization": f"Bearer {self.ana_token}"})
        self.assertEqual(both_valid.status_code, 200)
        self.assertEqual(self.writes, 2)
        conflict = self.client.post("/api/test-write", headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf, "Authorization": f"Bearer {self.bea_token}"})
        self.assertEqual(conflict.status_code, 401)
        self.assertEqual(self.writes, 2)
        no_origin = self.client.post("/api/test-write", headers={"X-CSRF-TOKEN": csrf})
        self.assertEqual(no_origin.status_code, 403)
        self.assertEqual(self.writes, 2)

    def test_origin_cors_logout_and_legacy_bearer(self):
        old_client = self.app.test_client()
        legacy = old_client.post("/api/login", json={"email": "ana@example.test", "password": "synthetic-only"})
        self.assertEqual(legacy.status_code, 200)
        self.assertNotIn("access_token", legacy.json)
        self.assertFalse(legacy.headers.getlist("Set-Cookie"))
        self.assertEqual(old_client.get("/api/me", headers={"Authorization": f"Bearer {self.ana_token}"}).status_code, 200)
        cookie_login = self.app.test_client().post("/api/login", json={"email": "ana@example.test", "password": "synthetic-only"}, headers={"Origin": ORIGIN})
        self.assertEqual(cookie_login.status_code, 200)
        self.assertNotIn("access_token", cookie_login.json)
        self.assertTrue(any("__Host-mw_access=" in value for value in cookie_login.headers.getlist("Set-Cookie")))
        self.assertEqual(cookie_login.headers["Cache-Control"], "no-store")

        self.assertEqual(self.exchange(origin="https://evil.example").status_code, 403)
        preflight = self.client.options("/api/auth/session/exchange", headers={
            "Origin": ORIGIN, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,X-CSRF-TOKEN",
        })
        self.assertEqual(preflight.headers.get("Access-Control-Allow-Origin"), ORIGIN)
        self.assertEqual(preflight.headers.get("Access-Control-Allow-Credentials"), "true")
        self.assertIn("X-CSRF-TOKEN", preflight.headers.get("Access-Control-Allow-Headers", ""))
        denied = self.client.options("/api/auth/session/exchange", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertIsNone(denied.headers.get("Access-Control-Allow-Origin"))
        admin_preflight = self.client.options("/api/users", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
        self.assertIsNone(admin_preflight.headers.get("Access-Control-Allow-Credentials"))
        webhook_preflight = self.client.options("/api/paypal/webhook", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
        self.assertIsNone(webhook_preflight.headers.get("Access-Control-Allow-Origin"))

        csrf = self.exchange().json["csrf_token"]
        self.assertEqual(self.client.post("/api/auth/session/logout", headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf}).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/session", headers={"Origin": ORIGIN}).status_code, 401)
        self.assertEqual(self.client.post("/admin/test").status_code, 200)

    def test_customer_signup_sets_cookie_without_json_token(self):
        with patch("api.routes.send_email", return_value=True), patch("api.routes.get_admin_recipients", return_value=[]):
            response = self.client.post(
                "/api/signup",
                json={"email": "new@example.test", "password": "synthetic-only"},
                headers={"Origin": ORIGIN},
            )
        self.assertEqual(response.status_code, 201)
        self.assertNotIn("access_token", response.json)
        self.assertTrue(any("__Host-mw_access=" in value for value in response.headers.getlist("Set-Cookie")))
        self.assertEqual(self.client.get("/api/auth/session", headers={"Origin": ORIGIN}).status_code, 200)

    def test_admin_login_keeps_legacy_json_token_without_customer_cookie(self):
        with self.app.app_context():
            admin = Users(
                email="admin@example.test", is_active=True, is_admin=True,
                password=bcrypt.hashpw(b"synthetic-only", bcrypt.gensalt()).decode(),
            )
            db.session.add(admin)
            db.session.commit()
        response = self.client.post(
            "/api/login", json={"email": "admin@example.test", "password": "synthetic-only"},
            headers={"Origin": ORIGIN},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("access_token", response.json)
        self.assertFalse(any("__Host-mw_access=" in value for value in response.headers.getlist("Set-Cookie")))

    def test_new_payment_routes_reject_bearer_only_without_provider_calls(self):
        routes = (
            "/api/create-payment-intent",
            "/api/paypal/create-order",
            "/api/design-requests/1/stripe/payment-intent",
            "/api/design-requests/1/paypal/create-order",
        )
        with patch("api.routes._paypal_request") as paypal_request:
            for path in routes:
                with self.subTest(path=path):
                    response = self.client.post(
                        path, json={}, headers={"Origin": ORIGIN, "Authorization": f"Bearer {self.ana_token}"}
                    )
                    self.assertEqual(response.status_code, 401)
            paypal_request.assert_not_called()

    def test_new_payment_cookie_requires_csrf_and_origin(self):
        csrf = self.exchange().json["csrf_token"]
        path = "/api/create-payment-intent"
        self.assertEqual(self.client.post(path, json={}, headers={"Origin": ORIGIN}).status_code, 401)
        self.assertEqual(self.client.post(path, json={}, headers={"Origin": ORIGIN, "X-CSRF-TOKEN": "wrong"}).status_code, 401)
        self.assertEqual(self.client.post(path, json={}, headers={"X-CSRF-TOKEN": csrf}).status_code, 403)
        self.assertEqual(self.client.post(path, json={}, headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf}).status_code, 400)
        with patch("api.routes._extract_customer_snapshot", return_value={}), patch(
            "api.routes._build_checkout_quote_from_request", return_value={"lines": []}
        ), patch("api.routes._paypal_request") as provider:
            response = self.client.post(
                "/api/paypal/create-order", json={}, headers={"Origin": ORIGIN, "X-CSRF-TOKEN": csrf}
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json["error"], "Cart is empty")
        provider.assert_not_called()

    def test_bearer_can_recover_previously_initiated_checkout(self):
        if self.app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql:"):
            self.skipTest("Synthetic payment sessions are created in the isolated SQLite fixture.")
        headers = {"Origin": ORIGIN, "Authorization": f"Bearer {self.ana_token}"}
        status = self.client.get("/api/checkout/status?checkout_token=checkout-ana-paypal", headers=headers)
        self.assertEqual(status.json["state"], "processing")
        self.assertEqual(
            self.client.post("/api/orders", json={"payment_intent_id": "pi_missing"}, headers=headers).status_code,
            409,
        )
        with patch("stripe.PaymentIntent.retrieve", return_value={"id": "pi_ana_test", "status": "succeeded"}):
            self.assertEqual(
                self.client.post("/api/orders", json={"payment_intent_id": "pi_ana_test"}, headers=headers).status_code,
                409,
            )
        with self.app.app_context():
            session = CheckoutSessions.query.filter_by(public_checkout_token="checkout-ana-paypal").one()
            session.provider_order_id = "PAYPAL-EXISTING"
            db.session.commit()
        with patch("api.routes._paypal_request", return_value={"id": "PAYPAL-EXISTING", "status": "COMPLETED"}) as provider:
            captured = self.client.post(
                "/api/paypal/capture-order",
                json={"checkout_token": "checkout-ana-paypal", "provider_order_id": "PAYPAL-EXISTING"},
                headers=headers,
            )
        self.assertEqual(captured.status_code, 200)
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(
            self.client.post(
                "/api/paypal/capture-order",
                json={"checkout_token": "checkout-ana-paypal", "provider_order_id": "WRONG"},
                headers=headers,
            ).status_code,
            409,
        )
        other_headers = {"Origin": ORIGIN, "Authorization": f"Bearer {self.bea_token}"}
        self.assertEqual(
            self.client.post("/api/orders", json={"payment_intent_id": "pi_ana_test"}, headers=other_headers).status_code,
            409,
        )
        self.assertEqual(
            self.client.post("/api/paypal/capture-order", json={"checkout_token": "checkout-ana-paypal"}, headers=other_headers).status_code,
            404,
        )

    def test_customer_cookie_cannot_read_other_customer_payment_or_admin_api(self):
        if self.app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql:"):
            self.skipTest("Payment session ownership is exercised against the isolated SQLite schema.")
        ana_client = self.app.test_client()
        bea_client = self.app.test_client()
        ana_client.post("/api/auth/session/exchange", headers={"Origin": ORIGIN, "Authorization": f"Bearer {self.ana_token}"})
        bea_client.post("/api/auth/session/exchange", headers={"Origin": ORIGIN, "Authorization": f"Bearer {self.bea_token}"})
        for query in ("checkout_token=checkout-ana-stripe", "payment_intent_id=pi_ana_test", "checkout_token=checkout-ana-paypal"):
            with self.subTest(query=query):
                own = ana_client.get(f"/api/checkout/status?{query}", headers={"Origin": ORIGIN})
                other = bea_client.get(f"/api/checkout/status?{query}", headers={"Origin": ORIGIN})
                self.assertEqual(own.json["state"], "processing")
                self.assertEqual(other.json["state"], "not_found")
        self.assertEqual(ana_client.get("/api/users", headers={"Origin": ORIGIN}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
