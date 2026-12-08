import base64
import re
import sys
import unittest
from unittest.mock import patch
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from flask import Flask

from api import admin as admin_module
from api.models import (Categories, ConfirmedOrderContext, DeliveryEstimateConfig,
                        DeliveryHolidayCalendar, OrderDetails, Orders, Products, WorkOrder, db)
from api.delivery_estimate_service import madrid_today


class DashboardReliabilityTest(unittest.TestCase):
    def setUp(self):
        self.original_credentials = (admin_module.ADMIN_USER, admin_module.ADMIN_PW)
        admin_module.ADMIN_USER = "admin-test"
        admin_module.ADMIN_PW = "secret-test"
        self.app = Flask(__name__, template_folder=str(ROOT / "src" / "templates"),
                         static_folder=str(ROOT / "src" / "static"))
        self.app.config.update(TESTING=True, SECRET_KEY="test",
                               SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                               SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        admin_module.setup_admin(self.app)
        with self.app.app_context():
            db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        admin_module.ADMIN_USER, admin_module.ADMIN_PW = self.original_credentials
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def auth(self, username="admin-test", password="secret-test"):
        encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
        return {"Authorization": f"Basic {encoded}"}

    def test_setup_admin_preserves_configured_session_key(self):
        self.assertEqual(self.app.secret_key, "test")

    def test_basic_auth_requires_configured_credentials(self):
        self.assertEqual(self.client.get("/admin/").status_code, 401)
        self.assertEqual(self.client.get("/admin/", headers=self.auth(password="wrong")).status_code, 401)
        self.assertEqual(self.client.get("/admin/", headers=self.auth()).status_code, 200)
        for username, password in ((None, None), ("admin-test", None), (None, "secret-test"), ("", "secret-test")):
            with self.subTest(username=username, password_present=bool(password)):
                admin_module.ADMIN_USER, admin_module.ADMIN_PW = username, password
                self.assertEqual(self.client.get("/admin/").status_code, 401)
                self.assertEqual(self.client.get("/admin/orders/").status_code, 401)

    def test_delivery_quick_controls_preview_and_save_only_on_post(self):
        today = madrid_today()
        with self.app.app_context():
            config = DeliveryEstimateConfig(delivery_days=18, range_days=4, is_active=True)
            db.session.add(config)
            db.session.add_all([
                DeliveryHolidayCalendar(year=year, boe_url='https://www.boe.es/', is_complete=True)
                for year in range(today.year, today.year + 3)
            ])
            db.session.commit()

        self.assertEqual(self.client.get('/admin/delivery-estimate/preview').status_code, 401)
        dashboard = self.client.get('/admin/', headers=self.auth())
        self.assertEqual(dashboard.status_code, 200)
        html = dashboard.get_data(as_text=True)
        self.assertLess(html.index('Previsión comercial de entrega'), html.index('PENDIENTES DE FABRICAR'))
        self.assertIn('data-base="18"', html)
        self.assertIn('data-range="4"', html)

        preview = self.client.get('/admin/delivery-estimate/preview?delivery_days=20&range_days=3',
                                  headers=self.auth())
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(len(preview.get_json()['months']), 2)
        self.assertEqual(preview.get_json()['estimate']['start_date'],
                         (today + timedelta(days=20)).isoformat())
        with self.app.app_context():
            config = DeliveryEstimateConfig.query.one()
            self.assertEqual((config.delivery_days, config.range_days), (18, 4))

        with self.client.session_transaction() as browser_session:
            csrf_token = browser_session['delivery_dashboard_csrf']
        form = {'delivery_days': '20', 'range_days': '3',
                'original_delivery_days': '18', 'original_range_days': '4'}
        self.assertEqual(self.client.post('/admin/delivery-estimate/save', data=form,
                                          headers=self.auth()).status_code, 400)
        rejected = self.client.post('/admin/delivery-estimate/save', data={**form, 'csrf_token': csrf_token,
                                    'delivery_days': '-1'}, headers=self.auth())
        self.assertEqual(rejected.status_code, 400)
        with patch('api.admin.revalidate_delivery_estimate_cache', return_value=True) as notify:
            saved = self.client.post('/admin/delivery-estimate/save', data={**form, 'csrf_token': csrf_token},
                                     headers=self.auth())
            notify.assert_called_once()
        self.assertEqual(saved.status_code, 200)
        self.assertTrue(saved.get_json()['saved'])
        self.assertTrue(saved.get_json()['cache_revalidated'])
        stale = self.client.post('/admin/delivery-estimate/save', data={**form, 'csrf_token': csrf_token},
                                 headers=self.auth())
        self.assertEqual(stale.status_code, 409)
        with self.app.app_context():
            config = DeliveryEstimateConfig.query.one()
            self.assertEqual((config.delivery_days, config.range_days), (20, 3))

    def test_delivery_preview_requires_confirmed_calendar(self):
        with self.app.app_context():
            db.session.add(DeliveryEstimateConfig(delivery_days=15, range_days=4, is_active=True))
            db.session.commit()
        response = self.client.get('/admin/', headers=self.auth())
        self.assertEqual(response.status_code, 200)
        self.assertIn('Falta confirmar el calendario BOE', response.get_data(as_text=True))

    def test_delivery_commitments_count_paid_physical_units_by_date(self):
        today = date(2026, 12, 1)
        with self.app.app_context():
            config = DeliveryEstimateConfig(delivery_days=15, range_days=4, is_active=True)
            db.session.add(config)
            db.session.add_all([
                DeliveryHolidayCalendar(year=year, boe_url='https://www.boe.es/', is_complete=True)
                for year in (2026, 2027)
            ])
            category = Categories(nombre='Demo', descripcion='Demo', slug='demo-delivery')
            products = [Products(nombre=name, descripcion='Demo', slug=f'demo-{index}',
                                 precio=1, categoria=category)
                        for index, name in enumerate(('Modelo A', 'Modelo B'))]
            db.session.add_all(products)
            db.session.flush()

            def order(number, status, delivery_day, lines, *, paid=True, manufactured=False):
                item = Orders(locator=f'DC{number:04d}', total_amount=1,
                              order_status=status, estimated_delivery_at=delivery_day)
                db.session.add(item)
                db.session.flush()
                for product_index, quantity, line_type in lines:
                    db.session.add(OrderDetails(order_id=item.id, product_id=products[product_index].id,
                                                quantity=quantity, precio_total=1, line_type=line_type))
                if paid:
                    db.session.add(ConfirmedOrderContext(
                        order_id=item.id, source='admin_external', quote_snapshot={},
                        customer_snapshot={}, payment_method='external_other',
                        payment_status='confirmed', payment_amount=Decimal('1.00')))
                if manufactured:
                    db.session.add(WorkOrder(order_id=item.id, schema_version=1, snapshot={},
                                             created_by='test', manufactured_at=datetime(2026, 12, 10)))

            target = date(2026, 12, 16)
            order(1, 'pendiente', target, [(0, 3, 'physical'), (1, 1, 'physical'),
                                         (0, 7, 'design_service')])
            order(2, 'fabricacion', target, [(1, 2, 'physical')])
            order(3, 'enviado', target, [(0, 1, 'physical')])
            order(4, 'embalaje', target, [(1, 2, 'physical')], manufactured=True)
            order(5, 'entregado', target, [(0, 8, 'physical')])
            order(6, 'cancelado', target, [(0, 8, 'physical')])
            order(7, 'pintura', target, [(0, 8, 'design_service')])
            order(8, 'pintura', target, [(0, 8, 'physical')], paid=False)
            order(9, 'pintura', None, [(0, 8, 'physical')])
            order(10, 'pintura', date(2027, 1, 2), [(0, 4, 'physical')])
            db.session.commit()

            preview = admin_module._delivery_dashboard_preview(db.session, config, 15, 4, today=today)
            changed = admin_module._delivery_dashboard_preview(db.session, config, 20, 6, today=today)
            moved = admin_module._delivery_dashboard_preview(db.session, config, 15, 4,
                                                               month_offset=1, today=today)

            def cell(result, iso):
                return next(day for month in result['months'] for week in month['weeks']
                            for day in week if day and day['iso'] == iso)

            self.assertEqual(cell(preview, target.isoformat())['commitment'], {'units': 9, 'orders': 4})
            self.assertEqual(cell(changed, target.isoformat())['commitment'], {'units': 9, 'orders': 4})
            self.assertEqual(cell(preview, '2027-01-02')['commitment'], {'units': 4, 'orders': 1})
            self.assertEqual(cell(moved, '2027-01-02')['commitment'], {'units': 4, 'orders': 1})
            self.assertIsNone(cell(preview, '2026-12-17')['commitment'])

    def test_complete_configuration_edit_revalidates_only_after_valid_save(self):
        with self.app.app_context():
            config = DeliveryEstimateConfig(delivery_days=18, range_days=4, is_active=True)
            db.session.add(config)
            db.session.commit()
            config_id = config.id
        edit_url = f'/admin/deliveryestimateconfig/edit/?id={config_id}'
        page = self.client.get(edit_url, headers=self.auth())
        self.assertEqual(page.status_code, 200)
        token = re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', page.data).group(1).decode()
        form = {'delivery_days': '19', 'range_days': '4',
                'quantity_four_to_five_days': '2', 'quantity_six_or_more_days': '5',
                'hinged_product_days': '3', 'is_active': 'y'}
        with patch('api.admin.revalidate_delivery_estimate_cache', return_value=True) as notify:
            rejected = self.client.post(edit_url, data=form, headers=self.auth())
            self.assertEqual(rejected.status_code, 200)
            notify.assert_not_called()
            saved = self.client.post(edit_url, data={**form, 'csrf_token': token}, headers=self.auth())
            self.assertIn(saved.status_code, (302, 303))
            notify.assert_called_once()
        with self.app.app_context():
            self.assertEqual(DeliveryEstimateConfig.query.one().delivery_days, 19)

    def test_unicode_credentials_compare_without_error(self):
        admin_module.ADMIN_USER = "administrador"
        admin_module.ADMIN_PW = "clave-segura-ñ"
        self.assertTrue(admin_module._admin_credentials_valid(
            {"username": "administrador", "password": "clave-segura-ñ"}))
        self.assertFalse(admin_module._admin_credentials_valid(
            {"username": "administrador", "password": "otra-clave"}))

    def test_invalid_year_uses_default_and_dashboard_renders(self):
        for year in ("bad", "10000", "-1", ""):
            with self.subTest(year=year):
                response = self.client.get(f"/admin/?year={year}", headers=self.auth())
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                self.assertIn("Importe registrado", html)
                self.assertIn("No representa cobros ni facturación fiscal", html)
                self.assertIn("PENDIENTES DE FABRICAR", html)
                self.assertNotIn("Facturación vs Punto Muerto", html)

    def test_month_windows_clamp_days_and_cross_year(self):
        current_start, current_end, previous_start, previous_end = admin_module._dashboard_month_windows(
            datetime(2026, 3, 31, 15, 20))
        self.assertEqual((current_start, current_end), (datetime(2026, 3, 1), datetime(2026, 3, 31, 15, 20)))
        self.assertEqual((previous_start, previous_end), (datetime(2026, 2, 1), datetime(2026, 2, 28, 15, 20)))
        _, _, previous_start, previous_end = admin_module._dashboard_month_windows(datetime(2026, 1, 31, 10))
        self.assertEqual((previous_start, previous_end), (datetime(2025, 12, 1), datetime(2025, 12, 31, 10)))
        _, _, _, previous_end = admin_module._dashboard_month_windows(datetime(2024, 3, 31, 10))
        self.assertEqual(previous_end, datetime(2024, 2, 29, 10))

    def test_madrid_time_respects_winter_summer_and_aware_input(self):
        self.assertEqual(admin_module._format_madrid_time(datetime(2026, 1, 10, 12)), "10/01 13:00")
        self.assertEqual(admin_module._format_madrid_time(datetime(2026, 7, 10, 12)), "10/07 14:00")

    def test_commercial_kpis_default_to_history_and_filter_without_changing_queue(self):
        today = datetime.now(timezone.utc).replace(tzinfo=None)
        with self.app.app_context():
            db.session.add_all([
                Orders(locator="DASH000001", order_date=today, total_amount=100, order_status="pendiente"),
                Orders(locator="DASH000002", order_date=today, total_amount=200, order_status="cancelado"),
                Orders(locator="DASH000003", order_date=datetime(2025, 1, 1), total_amount=900),
            ])
            db.session.commit()
        response = self.client.get("/admin/", headers=self.auth())
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("1200.00 €", html)
        self.assertIn("400.00 €", html)
        self.assertIn('class="mw-analytics__value">3</strong>', html)
        self.assertIn('<option value="all" selected>Histórico completo</option>', html)
        day = datetime.now(ZoneInfo("Europe/Madrid")).date().isoformat()
        filtered = self.client.get(f"/admin/?period=custom&date_from={day}&date_to={day}",
                                   headers=self.auth())
        self.assertEqual(filtered.status_code, 200)
        filtered_html = filtered.get_data(as_text=True)
        self.assertIn("300.00 €", filtered_html)
        self.assertIn("150.00 €", filtered_html)
        self.assertIn('class="mw-analytics__value">2</strong>', filtered_html)
        queue_start = '<div class="panel panel-primary admin-production-queue"'
        queue_end = '<section class="mw-analytics'
        self.assertEqual(html.split(queue_start, 1)[1].split(queue_end, 1)[0],
                         filtered_html.split(queue_start, 1)[1].split(queue_end, 1)[0])
        invalid = self.client.get("/admin/?period=custom&date_from=2026-03-20&date_to=2026-03-01",
                                  headers=self.auth())
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("PENDIENTES DE FABRICAR", invalid.get_data(as_text=True))
        combined = self.client.get(
            f"/admin/?year=2025&period=custom&date_from={day}&date_to={day}", headers=self.auth())
        combined_html = combined.get_data(as_text=True)
        self.assertEqual(combined.status_code, 200)
        self.assertIn('name="year" value="2025"', combined_html)
        self.assertIn('name="period" value="custom"', combined_html)
        self.assertIn('id="salesChart-2025"', combined_html)
        self.assertIn('id="sales-metrics"', combined_html)
        self.assertIn('id="sales-mode"', combined_html)
        self.assertIn('id="sales-real-charts"', combined_html)
        self.assertIn('data-summaries=', combined_html)
        self.assertIn('id="sales-compare"', combined_html)
        self.assertNotIn('data-ads-values=', combined_html)
        self.assertIn('<option value="2025" selected>2025</option>', combined_html)
        self.assertIn("300.00 €", combined_html)
        self.assertIn('href="/admin/manualorderdraft/"', html)
        self.assertIn('href="/admin/libro-aeat"', html)
        self.assertIn('href="/admin/supplierinvoice/upload-and-process/"', html)
        self.assertIn('href="/admin/manualinvoicedraft/new/"', html)
        self.assertIn('class="admin-dashboard__quick-heading">Ventas</h5>', html)
        self.assertIn('class="admin-dashboard__quick-heading">Facturación y contabilidad</h5>', html)
        for title in ("Pedidos manuales", "Libro AEAT", "Factura recibida", "Factura manual"):
            self.assertIn(f'class="admin-dashboard__link-title">{title}</span>', html)
        self.assertEqual(html.count('class="admin-dashboard__card admin-dashboard__link"'), 4)
        self.assertNotIn("Libro AEAT conjunto", html)
        self.assertNotIn("Nueva factura recibida", html)
        self.assertLess(html.index("PENDIENTES DE FABRICAR"), html.index("Actividad comercial"))
        self.assertLess(html.index("Actividad comercial"), html.index("Accesos rápidos"))
        self.assertLess(html.index("Actividad reciente"), html.index("Información general"))
        self.assertNotIn("Punto Muerto", html)


if __name__ == "__main__":
    unittest.main()
