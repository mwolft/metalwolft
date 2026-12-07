import ast
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from flask import Flask, jsonify
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy import text
from sqlalchemy.engine.url import make_url

from api.auth_decorators import admin_required
from api.credential_security import register_credential_revocation
from api.jwt_utils import create_user_access_token
from api.models import Orders, Users, db
from api.routes import api


class AdminJwtAuthorizationTest(unittest.TestCase):
    def setUp(self):
        test_database_url = os.getenv("MW_SEC_TEST_DATABASE_URL")
        self.using_postgres = bool(test_database_url)
        if test_database_url:
            target = make_url(test_database_url)
            if (target.drivername not in {"postgresql", "postgresql+psycopg2"}
                    or target.host != "127.0.0.1" or target.port != 55432
                    or target.database != "mw_sec_001_auth" or target.username != "mwsec"):
                raise RuntimeError("Refusing non-isolated authorization test database")
        self.app = Flask(__name__)
        self.app.config.update(
            TESTING=True,
            JWT_SECRET_KEY="admin-authorization-test-only",
            SQLALCHEMY_DATABASE_URI=test_database_url or "sqlite:///:memory:",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        jwt = JWTManager(self.app)
        db.init_app(self.app)
        register_credential_revocation(jwt)
        self.app.register_blueprint(api, url_prefix="/api")

        @self.app.get("/test/admin-decorator")
        @admin_required
        def guarded():
            return jsonify({"allowed": True})

        with self.app.app_context():
            if test_database_url:
                destination = db.session.execute(text(
                    "SELECT inet_server_addr()::text, inet_server_port(), current_database(), current_user"
                )).one()
                host, port, database, username = destination
                if (host.split("/")[0], port, database, username) != (
                    "127.0.0.1", 55432, "mw_sec_001_auth", "mwsec"
                ):
                    raise RuntimeError("Authorization test database destination changed")
            if self.using_postgres:
                Users.__table__.create(bind=db.engine, checkfirst=True)
            else:
                db.create_all()
            customer = Users(email="customer@example.test", is_active=True, is_admin=False)
            admin = Users(email="admin@example.test", is_active=True, is_admin=True)
            db.session.add_all((customer, admin))
            db.session.flush()
            if not self.using_postgres:
                own_order = Orders(
                    user_id=customer.id, locator="SEC-OWN", total_amount=100,
                    order_status="pendiente", order_date=datetime(2026, 1, 1),
                )
                other_order = Orders(
                    user_id=admin.id, locator="SEC-OTHER", total_amount=100,
                    order_status="pendiente", order_date=datetime(2026, 1, 1),
                )
                db.session.add_all((own_order, other_order))
            db.session.commit()
            self.customer_id = customer.id
            self.admin_id = admin.id
            if not self.using_postgres:
                self.own_order_id = own_order.id
                self.other_order_id = other_order.id
            self.customer_token = create_user_access_token(customer)
            self.admin_token = create_user_access_token(admin)
            self.expired_token = create_user_access_token(admin, expires_delta=timedelta(seconds=-1))
            self.stale_admin_claim = create_access_token(
                identity=str(customer.id),
                additional_claims={"is_admin": True, "credential_version": 0},
            )
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            if self.using_postgres:
                Users.__table__.drop(bind=db.engine)
            else:
                db.drop_all()

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def admin_read_path(self):
        return "/test/admin-decorator" if self.using_postgres else "/api/users"

    def test_anonymous_customer_admin_and_admin_decorator(self):
        for path in ("/api/users", "/test/admin-decorator"):
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get(path, headers=self.auth(self.customer_token)).status_code, 403)
            if not self.using_postgres or path == "/test/admin-decorator":
                self.assertEqual(self.client.get(path, headers=self.auth(self.admin_token)).status_code, 200)
        self.assertEqual(
            self.client.post("/api/users", json={}, headers=self.auth(self.customer_token)).status_code,
            403,
        )
        self.assertEqual(
            self.client.post("/api/users", json={}, headers=self.auth(self.admin_token)).status_code,
            400,
        )

    def test_role_changes_take_effect_without_reissuing_token(self):
        path = self.admin_read_path()
        self.assertEqual(self.client.get(path, headers=self.auth(self.admin_token)).status_code, 200)
        with self.app.app_context():
            admin = db.session.get(Users, self.admin_id)
            admin.is_admin = False
            db.session.commit()
        self.assertEqual(self.client.get(path, headers=self.auth(self.admin_token)).status_code, 403)
        if not self.using_postgres:
            self.assertEqual(self.client.get("/api/orders", headers=self.auth(self.admin_token)).status_code, 200)
            self.assertEqual(self.client.get(f"/api/orders/{self.own_order_id}", headers=self.auth(self.admin_token)).status_code, 404)
            self.assertEqual(self.client.get(f"/api/orders/{self.other_order_id}", headers=self.auth(self.admin_token)).status_code, 200)
        with self.app.app_context():
            customer = db.session.get(Users, self.customer_id)
            customer.is_admin = True
            db.session.commit()
        self.assertEqual(self.client.get(path, headers=self.auth(self.customer_token)).status_code, 200)

    def test_stale_claim_and_resource_ownership(self):
        self.assertEqual(self.client.get("/api/users", headers=self.auth(self.stale_admin_claim)).status_code, 403)
        self.assertEqual(self.client.put(
            f"/api/users/{self.customer_id}", json={"firstname": "Own"},
            headers=self.auth(self.customer_token),
        ).status_code, 200)
        self.assertEqual(self.client.put(
            f"/api/users/{self.admin_id}", json={"firstname": "Foreign"},
            headers=self.auth(self.customer_token),
        ).status_code, 403)
        if not self.using_postgres:
            self.assertEqual(self.client.get(f"/api/orders/{self.own_order_id}", headers=self.auth(self.customer_token)).status_code, 200)
            self.assertEqual(self.client.get(f"/api/orders/{self.other_order_id}", headers=self.auth(self.customer_token)).status_code, 404)
            self.assertEqual(self.client.get(f"/api/orders/{self.other_order_id}", headers=self.auth(self.stale_admin_claim)).status_code, 404)

    def test_existing_legacy_jwt_uses_current_database_role(self):
        with self.app.app_context():
            legacy_token = create_access_token(
                identity=str(self.admin_id), additional_claims={"is_admin": False}
            )
        self.assertEqual(self.client.get(self.admin_read_path(), headers=self.auth(legacy_token)).status_code, 200)

    def test_context_reuses_user_loaded_during_token_validation(self):
        original_get = db.session.get
        with patch.object(db.session, "get", wraps=original_get) as get_user:
            response = self.client.get(self.admin_read_path(), headers=self.auth(self.admin_token))
        self.assertEqual(response.status_code, 200)
        user_lookups = [call for call in get_user.call_args_list if call.args[:2] == (Users, self.admin_id)]
        self.assertEqual(len(user_lookups), 1)

    def test_disabled_expired_and_tampered_tokens(self):
        self.assertEqual(self.client.get("/api/users", headers=self.auth(self.expired_token)).status_code, 401)
        self.assertIn(self.client.get("/api/users", headers=self.auth(self.admin_token + "x")).status_code, {401, 422})
        with self.app.app_context():
            admin = db.session.get(Users, self.admin_id)
            admin.is_active = False
            db.session.commit()
        self.assertEqual(self.client.get("/api/users", headers=self.auth(self.admin_token)).status_code, 401)

    def test_admin_route_inventory_requires_jwt(self):
        source = (Path(__file__).resolve().parents[1] / "src/api/routes.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        admin_routes = []
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            routes = [d for d in node.decorator_list if isinstance(d, ast.Call) and
                      isinstance(d.func, ast.Attribute) and d.func.attr == "route"]
            for route in routes:
                if route.args and isinstance(route.args[0], ast.Constant) and route.args[0].value.startswith("/admin/"):
                    admin_routes.append(route.args[0].value)
                    self.assertTrue(any(
                        isinstance(d, ast.Call) and getattr(d.func, "id", None) in {"jwt_required", "admin_required"}
                        for d in node.decorator_list
                    ), route.args[0].value)
        self.assertGreaterEqual(len(admin_routes), 5)


if __name__ == "__main__":
    unittest.main()
