"""Exercise cookie checkout ownership on a guarded local PostgreSQL database."""

import os
import unittest
import uuid

from sqlalchemy import text
from sqlalchemy.engine.url import make_url


URL = os.environ.get("MW_COOKIE_CHECKOUT_TEST_DATABASE_URL", "")
ORIGIN = "https://www.metalwolft.com"


@unittest.skipUnless(URL, "Set MW_COOKIE_CHECKOUT_TEST_DATABASE_URL for local integration")
class CookieCheckoutPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = make_url(URL)
        if (target.drivername, target.host, target.port, target.database, target.username) != (
            "postgresql", "127.0.0.1", 55432, "example", "sec003_owner"
        ):
            raise RuntimeError("Refusing non-local cookie checkout database")
        os.environ["APP_ENV"] = "test"
        os.environ["DATABASE_URL"] = URL
        from app import app
        from api.models import db
        cls.app = app
        cls.db = db
        with app.app_context():
            destination = db.session.execute(text(
                "SELECT inet_server_addr()::text, inet_server_port(), current_database()"
            )).one()
            if (destination[0].split("/")[0], destination[1], destination[2]) != (
                "127.0.0.1", 55432, "example"
            ):
                raise RuntimeError("Cookie checkout database destination changed")

    def setUp(self):
        from api.jwt_utils import create_user_access_token
        from api.models import Categories, CheckoutSessions, Products, Users
        self.ctx = self.app.app_context()
        self.ctx.push()
        suffix = uuid.uuid4().hex[:12]
        self.ana = Users(email=f"ana-{suffix}@example.test", firstname="Ana", is_active=True)
        self.bea = Users(email=f"bea-{suffix}@example.test", firstname="Bea", is_active=True)
        self.db.session.add_all((self.ana, self.bea))
        self.db.session.flush()
        self.category = Categories(nombre=f"Synthetic {suffix}", slug=f"cookie-{suffix}")
        self.db.session.add(self.category)
        self.db.session.flush()
        self.product = Products(
            slug=f"cookie-product-{suffix}", nombre="Synthetic grille",
            descripcion="Test only", precio=100, categoria_id=self.category.id,
            published=True, available_for_sale=True,
        )
        self.db.session.add(self.product)
        self.tokens = {}
        for provider in ("stripe", "paypal"):
            checkout = CheckoutSessions(
                user_id=self.ana.id, payment_provider=provider,
                public_checkout_token=f"cookie-{provider}-{suffix}",
                payment_intent_id=f"pi_cookie_{suffix}" if provider == "stripe" else None,
                provider_order_id=f"pp_cookie_{suffix}" if provider == "paypal" else None,
                status="pending_payment", total_amount=100, quote_snapshot={},
            )
            self.db.session.add(checkout)
            self.tokens[provider] = checkout.public_checkout_token
        self.db.session.commit()
        self.ana_token = create_user_access_token(self.ana)
        self.bea_token = create_user_access_token(self.bea)
        self.ana_client = self.app.test_client()
        self.bea_client = self.app.test_client()

    def tearDown(self):
        from api.models import Categories, CheckoutSessions, Products, Users
        CheckoutSessions.query.filter_by(user_id=self.ana.id).delete()
        Products.query.filter_by(id=self.product.id).delete()
        Categories.query.filter_by(id=self.category.id).delete()
        Users.query.filter(Users.id.in_((self.ana.id, self.bea.id))).delete(synchronize_session=False)
        self.db.session.commit()
        self.db.session.remove()
        self.ctx.pop()

    def test_cookie_exchange_checkout_ownership_csrf_and_logout(self):
        ana = self.ana_client.post("/api/auth/session/exchange", headers={
            "Origin": ORIGIN, "Authorization": f"Bearer {self.ana_token}",
        })
        bea = self.bea_client.post("/api/auth/session/exchange", headers={
            "Origin": ORIGIN, "Authorization": f"Bearer {self.bea_token}",
        })
        self.assertEqual((ana.status_code, bea.status_code), (200, 200))
        self.assertIn("HttpOnly", ana.headers.get("Set-Cookie", ""))
        self.assertIn("Secure", ana.headers.get("Set-Cookie", ""))
        self.assertEqual(self.ana_client.get("/api/cart", headers={"Origin": ORIGIN}).status_code, 200)
        for provider, token in self.tokens.items():
            with self.subTest(provider=provider):
                query = f"/api/checkout/status?checkout_token={token}"
                self.assertEqual(self.ana_client.get(query, headers={"Origin": ORIGIN}).json["state"], "processing")
                self.assertEqual(self.bea_client.get(query, headers={"Origin": ORIGIN}).json["state"], "not_found")
        self.assertNotEqual(self.ana_client.post("/api/cart/clear", headers={"Origin": ORIGIN}).status_code, 200)
        csrf = ana.json["csrf_token"]
        self.assertEqual(self.ana_client.post("/api/cart/clear", headers={
            "Origin": ORIGIN, "X-CSRF-TOKEN": csrf,
        }).status_code, 200)
        quote = self.ana_client.post("/api/checkout/quote", headers={
            "Origin": ORIGIN, "X-CSRF-TOKEN": csrf,
        }, json={"products": [{
            "product_id": self.product.id, "quantity": 1,
            "alto": 30, "ancho": 30, "anclaje": "Sin obra: con agujeros interiores",
            "color": "satinado_blanco",
        }]})
        self.assertEqual(quote.status_code, 200)
        self.assertEqual(quote.json["lines"][0]["product_id"], self.product.id)
        self.assertEqual(self.ana_client.post("/api/auth/session/logout", headers={
            "Origin": ORIGIN, "X-CSRF-TOKEN": csrf,
        }).status_code, 200)
        self.assertEqual(self.ana_client.get("/api/auth/session", headers={"Origin": ORIGIN}).status_code, 401)
        self.assertEqual(self.bea_client.get("/api/auth/session", headers={"Origin": ORIGIN}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
