"""SEC-003 payment integration against a guarded, local PostgreSQL instance."""

import os
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.engine.url import make_url


URL = os.environ.get("SEC003_TEST_DATABASE_URL", "")


@unittest.skipUnless(URL, "Set SEC003_TEST_DATABASE_URL for isolated integration tests")
class Sec003PostgresIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        target = make_url(URL)
        if (target.drivername, target.host, target.port, target.database, target.username) != (
            "postgresql", "127.0.0.1", 55432, "example", "sec003_owner"
        ):
            raise RuntimeError("Refusing non-local SEC-003 integration database")
        os.environ["APP_ENV"] = "test"
        os.environ["DATABASE_URL"] = URL
        from app import app
        from api.models import db
        cls.app = app
        cls.db = db
        with app.app_context():
            actual = db.session.execute(text(
                "SELECT inet_server_addr()::text, inet_server_port(), current_database()"
            )).one()
            if (actual[0].split("/")[0], actual[1], actual[2]) != (
                "127.0.0.1", 55432, "example"
            ):
                raise RuntimeError("SEC-003 database destination changed")

    def setUp(self):
        from api.models import Categories, CheckoutSessions, Products, Users
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        suffix = uuid.uuid4().hex[:12]
        self.user = Users(email=f"sec003-{suffix}@example.test", is_active=True)
        self.category = Categories(nombre=f"Synthetic {suffix}", slug=f"sec003-{suffix}")
        self.db.session.add_all((self.user, self.category))
        self.db.session.flush()
        self.product = Products(
            slug=f"sec003-product-{suffix}", nombre="Synthetic grille",
            descripcion="Test only", precio=100, categoria_id=self.category.id,
            published=True, available_for_sale=True,
        )
        self.db.session.add(self.product)
        self.db.session.flush()
        self.quote = {
            "lines": [{"product_id": self.product.id, "quantity": 1,
                       "alto": 30, "ancho": 30, "anclaje": "Sin obra: con agujeros interiores",
                       "color": "satinado_blanco", "unit_price": 100.0, "line_total": 100.0}],
            "subtotal": 100.0, "shipping_cost": 21.0,
            "discount_code": None, "discount_percent": 0.0,
            "discount_amount": 0.0, "total_amount": 121.0, "currency": "EUR",
        }
        self.customer = {
            "firstname": "Synthetic", "lastname": "Customer", "email": self.user.email,
            "phone": "600000000", "legal_name": "Synthetic Customer", "tax_id": "00000000T",
            "billing_address": "Test Street 1", "billing_city": "Test City",
            "billing_postal_code": "13001", "shipping_address": "Test Street 1",
            "shipping_city": "Test City", "shipping_postal_code": "13001",
        }
        self.checkout_type = CheckoutSessions
        self.suffix = suffix
        self.db.session.commit()

    def tearDown(self):
        self.db.session.remove()
        self.ctx.pop()

    def session(self, provider):
        checkout = self.checkout_type(
            user_id=self.user.id, payment_provider=provider,
            payment_intent_id=f"pi_{self.suffix}" if provider == "stripe" else None,
            provider_order_id=f"pp_{self.suffix}" if provider == "paypal" else None,
            public_checkout_token=f"checkout_{self.suffix}",
            status="pending_payment", subtotal=100, shipping_cost=21,
            total_amount=121, quote_snapshot=self.quote,
            customer_snapshot=self.customer,
        )
        self.db.session.add(checkout)
        self.db.session.commit()
        return checkout

    def test_stripe_webhook_rejects_mismatch_and_finalizes_once(self):
        from api.models import Orders
        from api import routes
        checkout = self.session("stripe")
        with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": "synthetic-only"}), \
             patch("stripe.Webhook.construct_event") as verify, \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            intent = {"id": checkout.payment_intent_id, "amount_received": 12000,
                      "currency": "eur"}
            verify.return_value = {"type": "payment_intent.succeeded", "data": {"object": intent}}
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 0)
            intent["amount_received"] = 12100
            intent["currency"] = "usd"
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            intent["currency"] = "eur"
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
            self.db.session.expire_all()
            self.assertIsNotNone(checkout.order_id)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)

    def test_paypal_webhook_rejects_mismatch_and_finalizes_once(self):
        from api.models import Orders
        from api import routes
        checkout = self.session("paypal")
        resource = {
            "id": f"capture_{self.suffix}", "status": "COMPLETED",
            "supplementary_data": {"related_ids": {"order_id": checkout.provider_order_id}},
            "amount": {"value": "120.00", "currency_code": "EUR"},
        }
        event = {"event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": resource}
        with patch.object(routes, "_verify_paypal_webhook_signature", return_value=True), \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            resource["amount"]["value"] = "121.00"
            resource["amount"]["currency_code"] = "USD"
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            resource["amount"]["currency_code"] = "EUR"
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.db.session.expire_all()
            self.assertIsNotNone(checkout.order_id)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)

    def test_stripe_alternative_close_and_legacy_payment(self):
        from api import routes
        from api.jwt_utils import create_user_access_token
        from api.models import Orders
        checkout = self.session("stripe")
        token = create_user_access_token(self.user)
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"payment_intent_id": checkout.payment_intent_id}
        intent = {"id": checkout.payment_intent_id, "status": "succeeded",
                  "amount_received": 12000, "currency": "eur"}
        with patch("stripe.PaymentIntent.retrieve", return_value=intent), \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            self.assertEqual(self.client.post("/api/orders", json=payload, headers=headers).status_code, 409)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            intent["amount_received"] = 12100
            intent["currency"] = "usd"
            self.assertEqual(self.client.post("/api/orders", json=payload, headers=headers).status_code, 409)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            intent["currency"] = "eur"
            self.assertEqual(self.client.post("/api/orders", json=payload, headers=headers).status_code, 201)
            self.db.session.expire_all()
            self.assertIsNotNone(checkout.order_id)
            self.assertEqual(self.client.post("/api/orders", json=payload, headers=headers).status_code, 200)
            self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)

    def test_paid_order_invoice_and_legacy_mutations(self):
        from api import routes
        from api.jwt_utils import create_user_access_token
        from api.models import Invoices, OrderDetails, Orders
        from api.invoice_issue_service import issue_invoice_for_order
        checkout = self.session("stripe")
        intent = {"id": checkout.payment_intent_id, "amount_received": 12100,
                  "currency": "eur"}
        with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": "synthetic-only"}), \
             patch("stripe.Webhook.construct_event", return_value={
                 "type": "payment_intent.succeeded", "data": {"object": intent}}), \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
        self.db.session.expire_all()
        order = Orders.query.get(checkout.order_id)
        self.assertIsNotNone(order)
        self.assertEqual(len(order.order_details), 1)
        self.assertIsNotNone(order.confirmed_order_context)
        self.user.is_admin = True
        self.db.session.commit()
        admin_token = create_user_access_token(self.user)
        headers = {"Authorization": f"Bearer {admin_token}"}
        self.assertEqual(self.client.delete(f"/api/orders/{order.id}", headers=headers).status_code, 409)
        detail = order.order_details[0]
        self.assertEqual(self.client.delete(f"/api/orderdetails/{detail.id}", headers=headers).status_code, 409)
        self.assertEqual(self.client.post("/api/orderdetails", json=[{
            "order_id": order.id, "product_id": self.product.id, "quantity": 1,
        }], headers=headers).status_code, 409)
        self.assertEqual(Orders.query.filter_by(id=order.id).count(), 1)
        self.assertEqual(OrderDetails.query.filter_by(order_id=order.id).count(), 1)
        issuer = {"legal_name": "Synthetic MetalWolft", "tax_id": "B00000000",
                  "address": "Test Street 2", "postal_code": "13000",
                  "city": "Test City", "country_code": "ES"}
        first = issue_invoice_for_order(
            db_session=self.db.session, order_id=order.id,
            issuer=issuer,
            actor={"email": "admin@example.test"},
        )
        second = issue_invoice_for_order(
            db_session=self.db.session, order_id=order.id,
            issuer=issuer,
            actor={"email": "admin@example.test"},
        )
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.invoice.id, second.invoice.id)
        self.assertEqual(Invoices.query.filter_by(order_id=order.id).count(), 1)

    def test_paypal_missing_amount_requires_authenticated_lookup(self):
        from api import routes
        checkout = self.session("paypal")
        capture_id = f"capture_{self.suffix}"
        resource = {
            "id": capture_id, "status": "COMPLETED",
            "supplementary_data": {"related_ids": {"order_id": checkout.provider_order_id}},
        }
        event = {"event_type": "PAYMENT.CAPTURE.COMPLETED", "resource": resource}
        verified_capture = {**resource, "amount": {"value": "121.00", "currency_code": "EUR"}}
        with patch.object(routes, "_verify_paypal_webhook_signature", return_value=True), \
             patch.object(routes, "_paypal_request", side_effect=[resource, verified_capture]) as lookup, \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.db.session.expire_all()
            self.assertIsNone(checkout.order_id)
            self.assertEqual(self.client.post("/api/paypal/webhook", json=event).status_code, 200)
            self.db.session.expire_all()
            self.assertIsNotNone(checkout.order_id)
            self.assertEqual(lookup.call_count, 2)

    def test_checkout_snapshot_survives_product_withdrawal_after_payment_start(self):
        from api import routes
        from api.models import Orders
        checkout = self.session("stripe")
        self.product.published = False
        self.product.available_for_sale = False
        self.db.session.commit()
        intent = {"id": checkout.payment_intent_id, "amount_received": 12100,
                  "currency": "eur"}
        with patch.dict(os.environ, {"STRIPE_WEBHOOK_SECRET": "synthetic-only"}), \
             patch("stripe.Webhook.construct_event", return_value={
                 "type": "payment_intent.succeeded", "data": {"object": intent}}), \
             patch.object(routes, "send_order_confirmation_email"), \
             patch.object(routes, "handle_post_order_invoice_workflow"):
            self.assertEqual(self.client.post("/api/webhook", data=b"synthetic").status_code, 200)
        self.db.session.expire_all()
        self.assertIsNotNone(checkout.order_id)
        self.assertEqual(Orders.query.filter_by(user_id=self.user.id).count(), 1)
