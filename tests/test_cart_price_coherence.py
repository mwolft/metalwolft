import os
import unittest
from datetime import datetime

from flask import Flask
from flask_jwt_extended import JWTManager
from sqlalchemy import text
from sqlalchemy.engine.url import make_url

from api.cart_price_service import cart_price_projection
from api.credential_security import register_credential_revocation
from api.jwt_utils import create_user_access_token
from api.models import Cart, Categories, Products, Subcategories, Users, db
from api.routes import api
from api.utils import ANCHORAGE_INTERIOR_HOLES


class CartPriceCoherenceTest(unittest.TestCase):
    def setUp(self):
        url = os.getenv("MW_DEV006_TEST_DATABASE_URL")
        if url:
            target = make_url(url)
            if (target.host, target.port, target.database, target.username) != (
                "127.0.0.1", 55432, "mw_sec_001_auth", "mwsec"
            ):
                raise RuntimeError("Refusing non-local cart price test database")
        self.postgres = bool(url)
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, JWT_SECRET_KEY="cart-price-test-only",
                               SQLALCHEMY_DATABASE_URI=url or "sqlite:///:memory:",
                               SQLALCHEMY_TRACK_MODIFICATIONS=False)
        jwt = JWTManager(self.app)
        db.init_app(self.app)
        register_credential_revocation(jwt)
        self.app.register_blueprint(api, url_prefix="/api")
        with self.app.app_context():
            if self.postgres:
                actual = db.session.execute(text(
                    "SELECT inet_server_addr()::text, inet_server_port(), current_database(), current_user"
                )).one()
                if (actual[0].split("/")[0], *tuple(actual)[1:]) != ("127.0.0.1", 55432, "mw_sec_001_auth", "mwsec"):
                    raise RuntimeError("Cart price test database destination changed")
                for model in (Users, Categories, Subcategories, Products, Cart):
                    model.__table__.create(db.engine, checkfirst=True)
            else:
                db.create_all()
            user = Users(email="cart@example.test", is_active=True)
            other = Users(email="other@example.test", is_active=True)
            category = Categories(nombre="Rejas", slug="rejas")
            db.session.add_all((user, other, category))
            db.session.flush()
            product = Products(nombre="Reja prueba", slug="reja-prueba", descripcion="Prueba",
                               precio=150, categoria_id=category.id, published=True,
                               available_for_sale=True)
            db.session.add(product)
            db.session.flush()
            item = Cart(usuario_id=user.id, producto_id=product.id, alto=100, ancho=100,
                        anclaje=ANCHORAGE_INTERIOR_HOLES, color="satinado_blanco",
                        screw_option="standard", screw_supplement=0, precio_total=150,
                        quantity=2, added_at=datetime(2026, 1, 1))
            db.session.add(item)
            db.session.commit()
            self.user_id, self.other_id, self.product_id, self.item_id = user.id, other.id, product.id, item.id
            self.token = create_user_access_token(user)
            self.other_token = create_user_access_token(other)
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            if self.postgres:
                for model in (Cart, Products, Subcategories, Categories, Users):
                    model.__table__.drop(db.engine, checkfirst=True)
            else:
                db.drop_all()

    def auth(self, other=False):
        return {"Authorization": f"Bearer {self.other_token if other else self.token}"}

    def test_read_only_projection_and_acknowledgement(self):
        with self.app.app_context():
            db.session.get(Products, self.product_id).precio = 170
            db.session.commit()
        response = self.client.get("/api/cart", headers=self.auth())
        self.assertEqual(response.status_code, 200)
        line = response.json[0]
        self.assertEqual((line["stored_unit_price"], line["current_unit_price"], line["price_difference"]), (150, 170, 20))
        with self.app.app_context():
            self.assertEqual(db.session.get(Cart, self.item_id).precio_total, 150)
        payload = {"lines": [{"id": line["id"], "fingerprint": line["price_fingerprint"]}]}
        confirmed = self.client.post("/api/cart/acknowledge-prices", headers=self.auth(), json=payload)
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json[0]["price_difference"], 0)
        self.assertEqual(self.client.post("/api/cart/acknowledge-prices", headers=self.auth(), json=payload).status_code, 409)

    def test_stale_tariff_and_foreign_cart_are_not_written(self):
        line = self.client.get("/api/cart", headers=self.auth()).json[0]
        payload = {"lines": [{"id": line["id"], "fingerprint": line["price_fingerprint"]}]}
        with self.app.app_context():
            db.session.get(Products, self.product_id).precio = 170
            db.session.commit()
        stale = self.client.post("/api/cart/acknowledge-prices", headers=self.auth(), json=payload)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json["items"][0]["current_unit_price"], 170)
        self.assertEqual(self.client.post("/api/cart/acknowledge-prices", headers=self.auth(other=True), json=payload).status_code, 409)
        with self.app.app_context():
            self.assertEqual(db.session.get(Cart, self.item_id).precio_total, 150)

    def test_decrease_sale_and_unavailable_product(self):
        with self.app.app_context():
            product = db.session.get(Products, self.product_id)
            product.precio_rebajado = 130
            db.session.commit()
        line = self.client.get("/api/cart", headers=self.auth()).json[0]
        self.assertEqual(line["current_unit_price"], 130)
        self.assertEqual(line["price_difference"], -20)
        with self.app.app_context():
            db.session.get(Products, self.product_id).available_for_sale = False
            db.session.commit()
        line = self.client.get("/api/cart", headers=self.auth()).json[0]
        self.assertIsNone(line["current_unit_price"])
        self.assertIsNotNone(line["price_error"])

    def test_multiple_configurations_quantities_and_client_price_tampering(self):
        with self.app.app_context():
            second = Cart(usuario_id=self.user_id, producto_id=self.product_id, alto=100, ancho=120,
                          anclaje=ANCHORAGE_INTERIOR_HOLES, color="satinado_negro",
                          screw_option="standard", screw_supplement=0, precio_total=180,
                          quantity=3, added_at=datetime(2026, 1, 2))
            db.session.add(second)
            db.session.get(Products, self.product_id).precio = 170
            db.session.commit()
            second_id = second.id
        lines = self.client.get("/api/cart", headers=self.auth()).json
        by_id = {line["id"]: line for line in lines}
        self.assertEqual(len(lines), 2)
        self.assertEqual(by_id[self.item_id]["current_unit_price"], 170)
        self.assertEqual(by_id[second_id]["current_unit_price"], 204)
        self.assertEqual(sum(line["current_unit_price"] * line["quantity"] for line in lines), 952)
        payload = {"lines": [{"id": line["id"], "fingerprint": line["price_fingerprint"],
                              "price": 0.01} for line in lines]}
        confirmed = self.client.post("/api/cart/acknowledge-prices", headers=self.auth(), json=payload)
        self.assertEqual(confirmed.status_code, 200)
        with self.app.app_context():
            self.assertEqual(db.session.get(Cart, self.item_id).precio_total, 170)
            self.assertEqual(db.session.get(Cart, second_id).precio_total, 204)

    def test_cart_change_rejects_all_lines_without_partial_write(self):
        with self.app.app_context():
            second = Cart(usuario_id=self.user_id, producto_id=self.product_id, alto=100, ancho=120,
                          anclaje=ANCHORAGE_INTERIOR_HOLES, color="satinado_negro",
                          screw_option="standard", screw_supplement=0, precio_total=180,
                          quantity=3, added_at=datetime(2026, 1, 2))
            db.session.add(second)
            db.session.get(Products, self.product_id).precio = 170
            db.session.commit()
            second_id = second.id
        lines = self.client.get("/api/cart", headers=self.auth()).json
        with self.app.app_context():
            db.session.get(Cart, second_id).quantity = 4
            db.session.commit()
        payload = {"lines": [{"id": line["id"], "fingerprint": line["price_fingerprint"]} for line in lines]}
        self.assertEqual(self.client.post("/api/cart/acknowledge-prices", headers=self.auth(), json=payload).status_code, 409)
        with self.app.app_context():
            self.assertEqual(db.session.get(Cart, self.item_id).precio_total, 150)
            self.assertEqual(db.session.get(Cart, second_id).precio_total, 180)


if __name__ == "__main__":
    unittest.main()
