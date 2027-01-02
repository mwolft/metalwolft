import unittest
import sys
import base64
import re
import os
import threading
from unittest.mock import patch
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from flask import Flask
from flask_admin import Admin
from flask_jwt_extended import JWTManager, create_access_token
from sqlalchemy.orm import sessionmaker

import api.admin as admin_module
from api.routes import api

from api.models import (
    Categories, CheckoutSessions, OrderDetails, Orders, PaintColorLink,
    PaintMovement, PaintReference, PaintWorkSession, PaintWorkSessionMovement,
    PaintAutoConsumptionIssue, PaintConsumptionConfig, PaintValuationEntry,
    Products, Users, db,
)
from api.paint_inventory import paint_stock_liters
from api.paint_work_sessions import paint_progress_for_details, pending_paint_work_lines, record_paint_work_session
from api.paint_auto_consumption import process_paint_consumption


class PaintWorkSessionTest(unittest.TestCase):
    def setUp(self):
        test_url = os.environ.get("PAINT_TEST_DATABASE_URL")
        if test_url:
            parsed = urlsplit(test_url)
            if (parsed.scheme not in {"postgresql", "postgresql+psycopg2"}
                    or parsed.hostname not in {"127.0.0.1", "localhost"}
                    or parsed.port != 55433 or parsed.path != "/paint_work_service_test"):
                raise RuntimeError("Paint tests require the isolated local PostgreSQL database.")
        self.app = Flask(__name__, template_folder=str(SRC_DIR / "templates"),
                         static_folder=str(SRC_DIR / "static"))
        self.app.config.update(SQLALCHEMY_DATABASE_URI=test_url or "sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False,
                               SECRET_KEY="synthetic-paint-session-secret", JWT_SECRET_KEY="synthetic-paint-jwt-key")
        JWTManager(self.app)
        self.app.register_blueprint(api, url_prefix="/api")
        admin_module.ADMIN_USER = "paint-test-admin"
        admin_module.ADMIN_PW = "paint-test-password"
        admin = Admin(self.app, url="/admin")
        admin.add_view(admin_module.PaintInventoryAdminView(name="Stock", endpoint="paintinventory"))
        admin.add_view(admin_module.PaintWorkSessionAdminView(name="Sesiones", endpoint="paintwork"))
        admin.add_view(admin_module.PaintAutoIssueAdminView(name="Consumos pendientes", endpoint="paintissues"))
        admin.add_view(admin_module.OrderAdminView(Orders, db.session, name="Pedidos", endpoint="orders"))
        admin.add_view(admin_module.PaintColorLinkAdminView(PaintColorLink, db.session,
                                                             name="Colores", endpoint="paintcolorlink"))
        self.client = self.app.test_client()
        db.init_app(self.app)
        self.context = self.app.app_context()
        self.context.push()
        if test_url:
            table_names = "categories checkout_sessions confirmed_order_contexts design_requests manual_order_drafts order_details orders paint_auto_consumption_issues paint_color_links paint_consumption_config paint_movements paint_references paint_work_session_lines paint_work_session_movements paint_work_sessions paint_valuation_entries products subcategories users".split()
            self.tables = [db.metadata.tables[name] for name in table_names]
            db.metadata.create_all(bind=db.engine, tables=self.tables)
        else:
            self.tables = None
            db.create_all()
        category = Categories(nombre="Rejas", descripcion="Sintético", slug="rejas")
        db.session.add(category)
        db.session.flush()
        product = Products(nombre="Reja", descripcion="Sintética", precio=100, categoria_id=category.id, slug="reja")
        user = Users(email="taller@example.test", password="hash")
        db.session.add_all([product, user])
        db.session.flush()
        self.details = []
        for number in (1, 2):
            order = Orders(user_id=user.id, total_amount=200, locator=f"TEST-{number}",
                           order_date=datetime(2026, 1, number), order_status="pintura")
            db.session.add(order)
            db.session.flush()
            detail = OrderDetails(order_id=order.id, product_id=product.id, quantity=2,
                                  line_type="physical", color="satinado_blanco", precio_total=200)
            db.session.add(detail)
            db.session.add(CheckoutSessions(user_id=user.id, order_id=order.id,
                public_checkout_token=f"paint-test-{number}", status="paid", quote_snapshot={"lines": []}))
            self.details.append(detail)
        self.primer = PaintReference(brand_range="Test", color_name="Base", finish="Base",
            texture="Lisa", paint_type="Polvo", category="imprimacion",
            purchase_format_liters=Decimal("5.000"), minimum_stock_liters=Decimal("1.000"), is_active=True)
        self.enamel = PaintReference(brand_range="Test", color_name="Blanco", finish="Satinado liso",
            texture="Lisa", paint_type="Polvo", category="esmalte",
            purchase_format_liters=Decimal("5.000"), minimum_stock_liters=Decimal("1.000"), is_active=True)
        db.session.add_all([self.primer, self.enamel])
        db.session.flush()
        db.session.add(PaintColorLink(reference_id=self.enamel.id, commercial_color_code="satinado_blanco"))
        db.session.add_all([
            PaintMovement(reference_id=self.primer.id, movement_type="initial", quantity_liters=Decimal("5.000"), reason="Inicial"),
            PaintMovement(reference_id=self.enamel.id, movement_type="initial", quantity_liters=Decimal("5.000"), reason="Inicial"),
        ])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        if self.tables is None:
            db.drop_all()
        else:
            db.metadata.drop_all(bind=db.engine, tables=self.tables)
        self.context.pop()

    def record(self, key, *, treatment="primer", lines=None, new=(), previous=(), correction=None):
        return record_paint_work_session(db.session, treatment=treatment,
            lines=lines or [(self.details[0].id, "1")], new_consumption=new,
            previous_movement_ids=previous, corrected_session_id=correction,
            actor="Taller", note="Trabajo real", request_key=key)

    def test_auto_consumption_is_opt_in_and_idempotent(self):
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=False))
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True), [])
        self.assertFalse(db.session.query(PaintWorkSession).count())
        config = db.session.get(PaintConsumptionConfig, 1)
        config.automatic_consumption_enabled = True
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True), [])
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller"), [])
        self.assertEqual(db.session.query(PaintWorkSession).count(), 2)
        self.assertEqual(paint_progress_for_details(db.session, [self.details[0].id]),
                         {(self.details[0].id, "primer"): 2, (self.details[0].id, "enamel"): 2})
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("3.800"))
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("3.800"))
        self.assertEqual(db.session.query(PaintValuationEntry).filter(
            PaintValuationEntry.movement_id.is_not(None)).count(), 2)
        for work in db.session.query(PaintWorkSession):
            self.assertEqual((work.source, work.liters_basis), ("automatic", "estimated"))

    def test_auto_consumption_failure_is_persisted_without_stock_movement(self):
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.add(PaintReference(brand_range="Test", color_name="Alternate", finish="Base",
            texture="Lisa", paint_type="Polvo", category="imprimacion",
            purchase_format_liters=Decimal("1.000"), minimum_stock_liters=Decimal("0"), is_active=True))
        db.session.commit()
        issues = process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True)
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].treatment, "primer")
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("5.000"))
        self.assertEqual(db.session.query(PaintWorkSession).count(), 1)
        config = db.session.get(PaintConsumptionConfig, 1)
        config.preferred_primer_reference_id = self.primer.id
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller"), [])
        db.session.commit()
        self.assertIsNotNone(db.session.get(PaintAutoConsumptionIssue, issues[0].id).resolved_at)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("3.800"))

    def test_auto_consumption_uses_only_units_not_completed_manually(self):
        order = self.details[0].order
        self.record("partial-primer-before-packaging", new=[(self.primer.id, "0.400")])
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True), [])
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("4.000"))
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("3.800"))
        self.assertEqual(db.session.query(PaintWorkSession).count(), 3)

    def test_auto_consumption_short_stock_can_be_retried_from_admin(self):
        headers = {"Authorization": "Basic " + base64.b64encode(b"paint-test-admin:paint-test-password").decode()}
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.query(PaintMovement).filter_by(reference_id=self.primer.id).delete()
        db.session.commit()
        issues = process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True)
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].treatment, "primer")
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("0.000"))
        listing = self.client.get('/admin/paintissues/', headers=headers)
        self.assertEqual(listing.status_code, 200)
        self.assertIn('TEST-1', listing.get_data(as_text=True))
        import re
        token = re.search(r'name="csrf_token" value="([^"]+)"', listing.get_data(as_text=True)).group(1)
        rejected = self.client.post(f'/admin/paintissues/record/{order.id}', headers=headers)
        self.assertEqual(rejected.status_code, 400)
        db.session.add(PaintMovement(reference_id=self.primer.id, movement_type="purchase",
                                     quantity_liters=Decimal("2.000"), reason="Compra"))
        db.session.commit()
        completed = self.client.post(f'/admin/paintissues/record/{order.id}', headers=headers,
                                     data={'csrf_token': token})
        self.assertEqual(completed.status_code, 302)
        db.session.expire_all()
        self.assertIsNotNone(db.session.get(PaintAutoConsumptionIssue, issues[0].id).resolved_at)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("0.800"))

    def test_existing_unlinked_consumption_requires_explicit_link(self):
        headers = {"Authorization": "Basic " + base64.b64encode(b"paint-test-admin:paint-test-password").decode()}
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        movement = PaintMovement(reference_id=self.primer.id, movement_type="consumption",
                                 quantity_liters=Decimal("-1.000"), reason="Trabajo anterior")
        db.session.add(movement)
        db.session.commit()
        issues = process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True)
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(len(issues), 1)
        self.assertIn("sin vincular", issues[0].reason)
        before = paint_stock_liters(db.session, self.primer.id)
        listing = self.client.get('/admin/paintissues/', headers=headers)
        self.assertEqual(listing.status_code, 200)
        import re
        token = re.search(r'name="csrf_token" value="([^"]+)"', listing.get_data(as_text=True)).group(1)
        linked = self.client.post(f'/admin/paintissues/record/{order.id}', headers=headers, data={
            'csrf_token': token, 'issue_id': str(issues[0].id),
            f'previous_{issues[0].id}': str(movement.id),
        })
        self.assertEqual(linked.status_code, 302)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), before)
        self.assertEqual(paint_progress_for_details(db.session, [self.details[0].id])[(self.details[0].id, 'primer')], 2)
        self.assertEqual(db.session.query(PaintWorkSessionMovement).filter_by(movement_id=movement.id).count(), 1)

    def test_multiple_enamels_require_preference_or_explicit_selection(self):
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        alternate = PaintReference(brand_range="Test", color_name="Alternate", finish="Satinado liso",
            texture="Lisa", paint_type="Polvo", category="esmalte",
            purchase_format_liters=Decimal("1.000"), minimum_stock_liters=Decimal("0"), is_active=True)
        db.session.add(alternate)
        db.session.flush()
        db.session.add(PaintColorLink(reference_id=alternate.id, commercial_color_code="satinado_blanco"))
        db.session.commit()
        issues = process_paint_consumption(db.session, order.id, actor="Taller", entering_packaging=True)
        order.order_status = "embalaje"
        db.session.commit()
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].treatment, "enamel")
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("5.000"))
        link = db.session.query(PaintColorLink).filter_by(reference_id=self.enamel.id).one()
        link.is_preferred = True
        db.session.commit()
        self.assertEqual(process_paint_consumption(db.session, order.id, actor="Taller"), [])
        db.session.commit()
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("3.800"))

    def test_preferred_enamel_link_can_be_created_in_admin(self):
        headers = {"Authorization": "Basic " + base64.b64encode(b"paint-test-admin:paint-test-password").decode()}
        page = self.client.get('/admin/paintcolorlink/new/', headers=headers)
        self.assertEqual(page.status_code, 200)
        import re
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.get_data(as_text=True)).group(1)
        existing = db.session.query(PaintColorLink).filter_by(reference_id=self.enamel.id).one()
        db.session.delete(existing)
        db.session.commit()
        response = self.client.post('/admin/paintcolorlink/new/', headers=headers, data={
            'csrf_token': token, 'reference': str(self.enamel.id),
            'commercial_color_code': 'satinado_blanco', 'is_preferred': 'y',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(db.session.query(PaintColorLink).filter_by(reference_id=self.enamel.id).one().is_preferred)

    def test_order_admin_packaging_records_estimated_consumption(self):
        headers = {"Authorization": "Basic " + base64.b64encode(b"paint-test-admin:paint-test-password").decode()}
        order = self.details[0].order
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.commit()
        page = self.client.get(f'/admin/orders/edit/?id={order.id}', headers=headers)
        self.assertEqual(page.status_code, 200)
        import re
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.get_data(as_text=True)).group(1)
        with patch('api.admin.send_order_update_email', return_value=False):
            saved = self.client.post(f'/admin/orders/edit/?id={order.id}', headers=headers,
                                     data={'csrf_token': token, 'order_status': 'embalaje'})
        self.assertEqual(saved.status_code, 302)
        db.session.expire_all()
        self.assertEqual(db.session.get(Orders, order.id).order_status, 'embalaje')
        self.assertEqual(db.session.query(PaintWorkSession).count(), 2)

    def test_existing_packaging_order_requires_explicit_action(self):
        headers = {"Authorization": "Basic " + base64.b64encode(b"paint-test-admin:paint-test-password").decode()}
        order = self.details[0].order
        order.order_status = 'embalaje'
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=False))
        db.session.commit()
        self.assertEqual(db.session.query(PaintWorkSession).count(), 0)
        detail = self.client.get(f'/admin/orders/details/?id={order.id}', headers=headers)
        self.assertEqual(detail.status_code, 200)
        self.assertIn(b'Registrar consumo pendiente', detail.data)
        import re
        token = re.search(r'name="csrf_token" value="([^"]+)"', detail.get_data(as_text=True)).group(1)
        response = self.client.post(f'/admin/paintissues/record/{order.id}', headers=headers,
                                    data={'csrf_token': token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.session.query(PaintWorkSession).count(), 2)

    def test_api_packaging_records_estimated_consumption(self):
        order = self.details[0].order
        order.user.is_admin = True
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.commit()
        token = create_access_token(identity=str(order.user_id))
        with patch('api.routes._send_order_update_email_post_commit'):
            response = self.client.put(f'/api/orders/{order.id}', headers={"Authorization": f"Bearer {token}"},
                                       json={"order_status": "embalaje"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(db.session.query(PaintWorkSession).count(), 2)
        self.assertEqual(db.session.get(Orders, order.id).order_status, 'embalaje')

    def test_multi_order_partial_progress_and_actual_stock(self):
        work = self.record("multi-order-session-001", lines=[(detail.id, "1") for detail in self.details],
                           new=[(self.primer.id, "0.700")])
        db.session.commit()
        progress = paint_progress_for_details(db.session, (detail.id for detail in self.details))
        self.assertEqual([progress[(detail.id, "primer")] for detail in self.details], [1, 1])
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("4.300"))
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("5.000"))
        self.assertEqual(len(work.movement_links), 1)

    def test_prior_consumption_is_linked_without_second_stock_change(self):
        prior = PaintMovement(reference_id=self.primer.id, movement_type="consumption",
                              quantity_liters=Decimal("-0.500"), reason="Registrado antes")
        db.session.add(prior)
        db.session.commit()
        stock = paint_stock_liters(db.session, self.primer.id)
        self.record("prior-consumption-001", previous=[prior.id])
        db.session.commit()
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), stock)
        with self.assertRaises(ValueError):
            self.record("prior-consumption-002", previous=[prior.id])
        db.session.rollback()

    def test_repeat_key_does_not_repeat_progress_or_stock(self):
        first = self.record("repeat-work-session-001", new=[(self.primer.id, "0.600")])
        db.session.commit()
        second = self.record("repeat-work-session-001", new=[(self.primer.id, "0.600")])
        self.assertEqual(first.id, second.id)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("4.400"))
        self.assertEqual(paint_progress_for_details(db.session, [self.details[0].id])[(self.details[0].id, "primer")], 1)

    def test_multiple_references_share_session_without_allocating_liters_to_lines(self):
        other = PaintReference(brand_range="Test", color_name="Otra base", finish="Base",
            texture="Lisa", paint_type="Polvo", category="imprimacion",
            purchase_format_liters=Decimal("5.000"), minimum_stock_liters=Decimal("0.000"), is_active=True)
        db.session.add(other)
        db.session.flush()
        db.session.add(PaintMovement(reference_id=other.id, movement_type="initial",
                                     quantity_liters=Decimal("2.000"), reason="Inicial"))
        db.session.commit()
        work = self.record("multi-reference-session", lines=[(detail.id, "1") for detail in self.details],
                           new=[(self.primer.id, "0.200"), (other.id, "0.300")])
        db.session.commit()
        self.assertEqual(len(work.lines), 2)
        self.assertEqual(len(work.movement_links), 2)
        self.assertEqual(paint_stock_liters(db.session, other.id), Decimal("1.700"))

    def test_correction_restores_progress_without_automatic_stock_change(self):
        first = self.record("corrected-work-session-001", new=[(self.primer.id, "0.600")])
        db.session.commit()
        self.record("correction-session-001", lines=[(self.details[0].id, "-1")], correction=first.id)
        db.session.commit()
        self.assertEqual(paint_progress_for_details(db.session, [self.details[0].id])[(self.details[0].id, "primer")], 0)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("4.400"))

    def test_correction_cannot_undo_more_than_original_session(self):
        first = self.record("corrected-work-session-002", new=[(self.primer.id, "0.600")])
        db.session.commit()
        self.record("correction-session-002", lines=[(self.details[0].id, "-1")], correction=first.id)
        db.session.commit()
        with self.assertRaises(ValueError):
            self.record("correction-session-003", lines=[(self.details[0].id, "-1")], correction=first.id)
        db.session.rollback()
        self.assertEqual(PaintWorkSession.query.count(), 2)

    def test_forecast_pending_units_are_independent_by_treatment(self):
        self.record("primer-forecast-session", new=[(self.primer.id, "0.400")])
        db.session.commit()
        pending = {detail.id: (primer, enamel) for _, detail, primer, enamel in pending_paint_work_lines(db.session)}
        self.assertEqual(pending[self.details[0].id], (1, 2))
        self.assertEqual(pending[self.details[1].id], (2, 2))
        self.record("enamel-forecast-session", treatment="enamel", new=[(self.enamel.id, "0.300")])
        db.session.commit()
        pending = {detail.id: (primer, enamel) for _, detail, primer, enamel in pending_paint_work_lines(db.session)}
        self.assertEqual(pending[self.details[0].id], (1, 1))

    def test_completed_primer_remains_visible_when_switching_to_enamel(self):
        first, second = self.details
        second.order_id = first.order_id
        second.quantity = 4
        second.color = "satinado_negro"
        db.session.commit()
        self.record("primer-all-six-units", lines=[(first.id, "2"), (second.id, "4")],
                    new=[(self.primer.id, "1.200")])
        db.session.commit()

        pending = {detail.id: (primer, enamel) for _, detail, primer, enamel in pending_paint_work_lines(db.session)}
        self.assertEqual(pending[first.id], (0, 2))
        self.assertEqual(pending[second.id], (0, 4))

        basic = base64.b64encode(b"paint-test-admin:paint-test-password").decode("ascii")
        headers = {"Authorization": f"Basic {basic}"}
        page = self.client.get("/admin/paintwork/?treatment=enamel", headers=headers)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'/static/admin/paint_work_sessions.js', page.data)
        self.assertNotIn(b'onchange="this.form.submit()"', page.data)
        self.assertNotIn(b'onclick=', page.data)
        self.assertIn(f'name="units_{first.id}"'.encode(), page.data)
        self.assertIn(f'name="units_{second.id}"'.encode(), page.data)
        self.assertIn(b'Selecciona un color comercial', page.data)
        self.assertEqual(page.data.count(b'TEST-1'), 1)
        self.assertIn(b'6 rejas', page.data)
        self.assertIn(b'Blanco satinado', page.data)
        self.assertIn(b'Negro satinado', page.data)
        self.assertEqual(page.data.count(b'glyphicon-ok'), 2)
        self.assertIn(b'inputmode="numeric"', page.data)
        selected = self.client.get('/admin/paintwork/?treatment=enamel&color=satinado_negro', headers=headers)
        self.assertEqual(selected.status_code, 200)
        self.assertNotIn(f'name="units_{first.id}"'.encode(), selected.data)
        self.assertIn(f'name="units_{second.id}"'.encode(), selected.data)

    def test_enamel_requires_compatible_color_and_finish(self):
        self.record("enamel-session-001", treatment="enamel", new=[(self.enamel.id, "0.300")])
        db.session.commit()
        self.assertEqual(paint_progress_for_details(db.session, [self.details[0].id])[(self.details[0].id, "enamel")], 1)
        with self.assertRaises(ValueError):
            self.record("wrong-reference-001", treatment="enamel", lines=[(self.details[1].id, "1")],
                        new=[(self.primer.id, "0.300")])
        db.session.rollback()

    def test_overcompletion_rolls_back_without_stock_movement(self):
        with self.assertRaises(ValueError):
            self.record("overcompleted-001", lines=[(self.details[0].id, "3")], new=[(self.primer.id, "0.300")])
        db.session.rollback()
        self.assertEqual(PaintWorkSession.query.count(), 0)
        self.assertEqual(PaintWorkSessionMovement.query.count(), 0)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("5.000"))

    def test_admin_form_and_csrf_rejection(self):
        basic = base64.b64encode(b"paint-test-admin:paint-test-password").decode("ascii")
        headers = {"Authorization": f"Basic {basic}"}
        page = self.client.get("/admin/paintwork/", headers=headers)
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Imprimaci", page.data)
        self.assertIn(f'name="units_{self.details[0].id}"'.encode(), page.data)
        self.assertIn(b'inputmode="decimal"', page.data)
        self.assertEqual(page.data.count(b'TEST-1'), 1)
        self.assertEqual(page.data.count(b'TEST-2'), 1)
        key = re.search(rb'name="request_key" value="([^"]+)"', page.data).group(1).decode()
        payload = {"treatment": "primer", "request_key": key, "note": "Trabajo de prueba",
                   f"units_{self.details[0].id}": "1", f"liters_{self.primer.id}": "0.600"}
        rejected = self.client.post("/admin/paintwork/", headers=headers, data=payload)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(PaintWorkSession.query.count(), 0)
        payload["csrf_token"] = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        accepted = self.client.post("/admin/paintwork/", headers=headers, data=payload)
        self.assertEqual(accepted.status_code, 302)
        self.assertEqual(PaintWorkSession.query.count(), 1)

    def test_unknown_historical_color_remains_visible(self):
        self.details[0].color = 'historic_black'
        db.session.commit()
        basic = base64.b64encode(b"paint-test-admin:paint-test-password").decode("ascii")
        page = self.client.get('/admin/paintwork/', headers={"Authorization": f"Basic {basic}"})
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'historic_black', page.data)

    def test_concurrent_progress_cannot_exceed_line_quantity(self):
        if db.engine.dialect.name != "postgresql":
            self.skipTest("PostgreSQL-only row-lock test")
        detail_id = self.details[0].id
        reference_id = self.primer.id
        Session = sessionmaker(bind=db.engine)
        barrier = threading.Barrier(2)
        outcomes = []

        def attempt(number):
            scoped = Session()
            try:
                barrier.wait(timeout=10)
                record_paint_work_session(scoped, treatment="primer", lines=[(detail_id, "2")],
                    new_consumption=[(reference_id, "0.500")], previous_movement_ids=(),
                    actor="Taller", note="Concurrente", request_key=f"parallel-work-session-{number}")
                scoped.commit()
                outcomes.append("accepted")
            except ValueError:
                scoped.rollback()
                outcomes.append("rejected")
            finally:
                scoped.close()

        threads = [threading.Thread(target=attempt, args=(number,)) for number in (1, 2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertCountEqual(outcomes, ["accepted", "rejected"])
        self.assertEqual(paint_progress_for_details(db.session, [detail_id])[(detail_id, "primer")], 2)
        self.assertEqual(paint_stock_liters(db.session, reference_id), Decimal("4.500"))

    def test_concurrent_packaging_does_not_duplicate_consumption(self):
        if db.engine.dialect.name != "postgresql":
            self.skipTest("PostgreSQL-only row-lock test")
        db.session.add(PaintConsumptionConfig(id=1, automatic_consumption_enabled=True))
        db.session.commit()
        order_id = self.details[0].order_id
        Session = sessionmaker(bind=db.engine)
        barrier = threading.Barrier(2)
        outcomes = []

        def attempt():
            scoped = Session()
            try:
                barrier.wait(timeout=10)
                process_paint_consumption(scoped, order_id, actor="Taller", entering_packaging=True)
                scoped.get(Orders, order_id).order_status = "embalaje"
                scoped.commit()
                outcomes.append("ok")
            except Exception as exc:
                scoped.rollback()
                outcomes.append(type(exc).__name__)
            finally:
                scoped.close()

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(outcomes, ["ok", "ok"])
        self.assertEqual(db.session.query(PaintWorkSession).count(), 2)
        self.assertEqual(paint_stock_liters(db.session, self.primer.id), Decimal("3.800"))
        self.assertEqual(paint_stock_liters(db.session, self.enamel.id), Decimal("3.800"))


if __name__ == "__main__":
    unittest.main()
