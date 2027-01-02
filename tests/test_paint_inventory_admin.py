"""Synthetic Flask-Admin inventory workflow, with no external services."""

import base64
import re
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from flask import Flask, request
from flask_admin import Admin


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api.admin import PaintColorLinkAdminView, PaintConsumptionConfigAdminView, PaintInventoryAdminView, PaintReferenceAdminView  # noqa: E402
from api.admin_csrf import submitted_admin_csrf_token, valid_admin_csrf_token  # noqa: E402
from api.models import db, PaintColorLink, PaintConsumptionConfig, PaintMovement, PaintReference, PaintValuationEntry  # noqa: E402
from api.paint_inventory import paint_stock_liters, record_paint_movement, record_paint_purchase  # noqa: E402
from api.paint_valuation import record_stock_valuation, valuation_balance  # noqa: E402


class PaintInventoryAdminTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__, template_folder="../src/templates", static_folder="../src/static")
        self.app.config.update(SECRET_KEY="synthetic-test-secret", TESTING=True,
                               SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        admin = Admin(self.app, template_mode="bootstrap3")
        admin.add_view(
            PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory", category="Inventario")
        )
        admin.add_view(PaintReferenceAdminView(PaintReference, db.session, name="Pinturas"))
        admin.add_view(PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales"))
        admin.add_view(PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios"))

        @self.app.before_request
        def protect_writes():
            if request.path.startswith("/admin/") and request.method == "POST":
                if not valid_admin_csrf_token(submitted_admin_csrf_token()):
                    return "Invalid or expired CSRF token", 400

        self.credentials = patch.multiple("api.admin", ADMIN_USER="synthetic-admin", ADMIN_PW="synthetic-password")
        self.credentials.start()
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        db.session.add(PaintConsumptionConfig(
            id=1, enamel_liters_per_unit=Decimal("0.600"), primer_liters_per_unit=Decimal("0.600")
        ))
        item = PaintReference(
            brand_range="Synthetic", color_name="Grey", finish="Satin", texture="Smooth",
            paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
            minimum_stock_liters=Decimal("0.250"), is_active=True,
        )
        db.session.add(item)
        db.session.commit()
        self.reference_id = item.id
        basic = base64.b64encode(b"synthetic-admin:synthetic-password").decode()
        self.client = self.app.test_client()
        self.headers = {"Authorization": f"Basic {basic}"}

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()
        self.credentials.stop()

    def form(self, kind):
        path = f"/admin/paintinventory/{self.reference_id}/{kind}/"
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        key = re.search(r'name="request_key" value="([^"]+)"', html).group(1)
        return path, {"csrf_token": token, "request_key": key}

    def post(self, kind, values):
        path, hidden = self.form(kind)
        return self.client.post(path, headers=self.headers, data={**hidden, **values}), hidden

    def test_paint_views_use_spanish_labels_and_actions(self):
        listing = self.client.get('/admin/paintreference/', headers=self.headers)
        creation = self.client.get('/admin/paintreference/new/', headers=self.headers)
        colors = self.client.get('/admin/paintcolorlink/', headers=self.headers)
        self.assertEqual((listing.status_code, creation.status_code, colors.status_code), (200, 200, 200))
        for label in ('Marca y gama', 'Nombre del color', 'Código RAL', 'Acabado', 'Textura',
                      'Tipo de pintura', 'Categoría', 'Formato de compra (L)', 'Stock mínimo (L)',
                      'Proveedor', 'Observaciones', 'Activa'):
            self.assertIn(label, creation.get_data(as_text=True))
        self.assertIn('Color comercial', colors.get_data(as_text=True))
        self.assertEqual(PaintColorLinkAdminView.column_labels['reference'], 'Pintura')
        self.assertIn('Crear', listing.get_data(as_text=True))

    def test_consumption_rates_can_be_edited_with_csrf(self):
        path = '/admin/paintconsumptionconfig/edit/?id=1'
        response = self.client.get(path, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn('Consumo medio de esmalte', html)
        self.assertIn('Consumo medio de imprimación', html)
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        data = {'enamel_liters_per_unit': '0.750', 'primer_liters_per_unit': '0.500',
                'preferred_primer_reference_id': '0'}
        rejected = self.client.post(path, headers=self.headers, data=data)
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(db.session.get(PaintConsumptionConfig, 1).enamel_liters_per_unit, Decimal('0.600'))
        invalid = self.client.post(path, headers=self.headers, data={**data, 'csrf_token': token, 'primer_liters_per_unit': '0'})
        self.assertEqual(invalid.status_code, 200)
        self.assertEqual(db.session.get(PaintConsumptionConfig, 1).primer_liters_per_unit, Decimal('0.600'))
        saved = self.client.post(path, headers=self.headers, data={**data, 'csrf_token': token})
        self.assertEqual(saved.status_code, 302)
        db.session.expire_all()
        config = db.session.get(PaintConsumptionConfig, 1)
        self.assertEqual(config.enamel_liters_per_unit, Decimal('0.750'))
        self.assertEqual(config.primer_liters_per_unit, Decimal('0.500'))
        self.assertFalse(config.automatic_consumption_enabled)

    def test_auto_consumption_configuration_starts_off_and_accepts_primer_reference(self):
        primer = PaintReference(brand_range="Synthetic", color_name="Primer", finish="Base",
                                texture="Smooth", paint_type="Powder", category="imprimacion",
                                purchase_format_liters=Decimal("1.000"),
                                minimum_stock_liters=Decimal("0"), is_active=True)
        db.session.add(primer)
        db.session.commit()
        path = '/admin/paintconsumptionconfig/edit/?id=1'
        html = self.client.get(path, headers=self.headers).get_data(as_text=True)
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        self.assertIn('Consumo automático al pasar a Embalaje', html)
        saved = self.client.post(path, headers=self.headers, data={
            'csrf_token': token, 'enamel_liters_per_unit': '0.600',
            'primer_liters_per_unit': '0.600', 'automatic_consumption_enabled': 'y',
            'preferred_primer_reference_id': str(primer.id),
        })
        self.assertEqual(saved.status_code, 302)
        db.session.expire_all()
        config = db.session.get(PaintConsumptionConfig, 1)
        self.assertTrue(config.automatic_consumption_enabled)
        self.assertEqual(config.preferred_primer_reference_id, primer.id)

    def test_duplicate_prefills_only_reference_fields_until_saved(self):
        original = db.session.get(PaintReference, self.reference_id)
        original.ral_code = 'RAL 7016'
        original.supplier = 'Proveedor sintético'
        original.notes = 'Observación sintética'
        db.session.add(PaintColorLink(reference_id=self.reference_id, commercial_color_code='synthetic'))
        db.session.commit()
        listing = self.client.get('/admin/paintreference/', headers=self.headers)
        self.assertIn(b'glyphicon-duplicate', listing.data)
        self.assertIn(b'Duplicar pintura', listing.data)
        self.assertIn(f'duplicate_id={self.reference_id}'.encode(), listing.data)
        path = f'/admin/paintreference/new/?duplicate_id={self.reference_id}'
        response = self.client.get(path, headers=self.headers)
        html = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        for value in ('Synthetic', 'Grey', 'RAL 7016', 'Satin', 'Smooth', 'Powder',
                      'esmalte', '2.500', '0.250', 'Proveedor sintético', 'Observación sintética'):
            self.assertIn(value, html)
        self.assertEqual(db.session.query(PaintReference).count(), 1)
        self.assertEqual(db.session.query(PaintColorLink).count(), 1)
        self.assertEqual(db.session.query(PaintMovement).count(), 0)
        self.assertEqual(self.client.get('/admin/paintreference/new/?duplicate_id=999999', headers=self.headers).status_code, 404)

        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        saved = self.client.post(path, headers=self.headers, data={
            'csrf_token': token, 'brand_range': 'Synthetic', 'color_name': 'Blue',
            'ral_code': 'RAL 7016', 'finish': 'Satin', 'texture': 'Smooth',
            'paint_type': 'Powder', 'category': 'esmalte',
            'purchase_format_liters': '2.500', 'minimum_stock_liters': '0.250',
            'supplier': 'Proveedor sintético', 'notes': 'Observación sintética',
            'is_active': 'y',
        })
        self.assertEqual(saved.status_code, 302)
        duplicated = db.session.query(PaintReference).filter_by(color_name='Blue').one()
        self.assertNotEqual(duplicated.id, self.reference_id)
        self.assertEqual(paint_stock_liters(db.session, duplicated.id), Decimal('0'))
        self.assertEqual(duplicated.color_links, [])
        self.assertEqual(duplicated.movements, [])

    def test_reference_list_hides_unnecessary_liter_decimals(self):
        listing = self.client.get('/admin/paintreference/', headers=self.headers)
        html = listing.get_data(as_text=True)
        self.assertIn('2.5', html)
        self.assertIn('0.25', html)
        self.assertNotIn('2.500', html)
        self.assertNotIn('0.250', html)

    def test_dashboard_places_paint_after_manufacturing_and_handles_plural(self):
        template = (Path(__file__).resolve().parents[1] / 'src/templates/admin/dashboard.html').read_text(encoding='utf-8')
        self.assertLess(template.index('PENDIENTES DE FABRICAR'), template.index('Pinturas y aprovisionamiento'))
        self.assertLess(template.index('Pinturas y aprovisionamiento'), template.index('Actividad comercial'))
        self.assertIn("'unidad prevista' if paint_production.units == 1 else 'unidades previstas'", template)
        self.assertIn("'color' if paint_production.colors|length == 1 else 'colores'", template)
        self.assertIn("'alerta' if paint_production.alert_count == 1 else 'alertas'", template)
        self.assertNotIn('({{ color.code }})', template)
        self.assertIn('<div class="admin-paint__color">', template)
        self.assertNotIn('<details class="admin-paint__color">', template)
        self.assertIn('color.swatch', template)
        self.assertLess(template.index('Referencias de esmalte'), template.index('<strong>Pedido</strong>'))
        self.assertIn('<details class="admin-paint__orders">', template)
        self.assertIn('<summary class="admin-paint__orders-summary">', template)
        self.assertIn("color.orders|length == 1 else 'pedidos'", template)
        self.assertIn("color.units == 1 else 'rejas'", template)
        self.assertNotIn('<details class="admin-paint__orders" open', template)
        self.assertLess(template.index('Imprimación general'), template.index('{% for color in paint_production.colors %}'))
        self.assertIn('Configurar consumos medios', template)
        self.assertIn('reference.forecast.coverage_percent', template)
        self.assertIn('Compra orientativa:', template)
        self.assertIn('reference.consumption_url', template)
        self.assertIn('color.link_url', template)
        self.assertIn('order.delivery_date.strftime', template)
        self.assertIn("detail.height|replace('.', ',')", template)
        self.assertIn('<details class="panel panel-primary admin-paint__inventory"', template)
        self.assertIn('<summary class="panel-heading">', template)
        self.assertNotIn('<details class="panel panel-primary admin-paint__inventory" open', template)
        self.assertIn('paint_production.stock_alert_count > 0', template)
        self.assertIn('admin-paint__inventory[open] > .panel-heading::after', template)
        self.assertIn('glyphicon glyphicon-tint', template)
        self.assertIn('reference.display_name', template)
        self.assertIn('reference.finish', template)
        self.assertIn('admin-paint__inventory-quantity', template)
        self.assertIn('admin-paint__inventory-status--available', template)
        self.assertIn('admin-paint__inventory-status--low', template)
        self.assertIn('admin-paint__inventory-status--empty', template)
        self.assertIn('reference.history_url', template)
        self.assertIn('paint_production.inventory %}', template)
        self.assertIn('paint_production.stock_alert_count', template)
        self.assertIn('Bajo mínimo', template)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr))', template)

    def test_inventory_panel_contrast_and_compact_mobile_layout(self):
        template = (Path(__file__).resolve().parents[1] / 'src/templates/admin/dashboard.html').read_text(encoding='utf-8')
        self.assertIn('.admin-paint__inventory .panel-heading strong { color: #fff; }', template)
        self.assertIn('.admin-paint__inventory .panel-heading > span { color: #e2e8f0; }', template)
        self.assertIn('.admin-paint__inventory-name a, .admin-paint__inventory-name a:visited { color: #263746; }', template)
        self.assertIn('.admin-paint__inventory-quantity strong { color: #263746;', template)
        self.assertIn('.admin-paint__inventory-name { min-width: 0; overflow-wrap: anywhere; }', template)
        self.assertIn('.admin-paint__inventory-quantity { flex: 0 0 auto; text-align: right; }', template)
        self.assertNotIn('</strong>disponibles</span></li>', template)

    def test_dashboard_liters_hide_only_trailing_zeroes(self):
        from jinja2 import Environment

        template = (Path(__file__).resolve().parents[1] / 'src/templates/admin/dashboard.html').read_text(encoding='utf-8')
        start = template.index('{% macro liters(value)')
        end = template.index('{%- endmacro %}', start) + len('{%- endmacro %}')
        macro = template[start:end]
        render = Environment().from_string(macro + '{{ liters(value) }}')
        for value, expected in [('0.000', '0'), ('2.000', '2'), ('2.500', '2.5'), ('0.125', '0.125')]:
            with self.subTest(value=value):
                self.assertEqual(render.render(value=Decimal(value)), expected)

    def test_auth_csrf_operations_and_history(self):
        self.assertEqual(self.client.get("/admin/paintinventory/").status_code, 401)
        listing = self.client.get("/admin/paintinventory/", headers=self.headers)
        self.assertEqual(listing.status_code, 200)
        self.assertIn(b"0 L", listing.data)
        path, hidden = self.form("initial")
        rejected = self.client.post(path, headers=self.headers, data={"request_key": hidden["request_key"], "quantity_liters": "1.000"})
        self.assertEqual(rejected.status_code, 400)
        invalid = self.client.post(path, headers=self.headers, data={**hidden, "csrf_token": "invalid", "quantity_liters": "1.000"})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(db.session.query(PaintMovement).count(), 0)
        first = self.client.post(path, headers=self.headers, data={**hidden, "quantity_liters": "1.000"})
        self.assertEqual(first.status_code, 302)
        with self.client.session_transaction() as browser_session:
            self.assertTrue(any("Saldo anterior: 0.000 L. Saldo nuevo: 1.000 L." in message for _, message in browser_session.get("_flashes", [])))
        duplicate = self.client.post(path, headers=self.headers, data={**hidden, "quantity_liters": "1.000"})
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(db.session.query(PaintMovement).count(), 1)
        self.assertNotIn(b">Inicial</a>", self.client.get("/admin/paintinventory/", headers=self.headers).data)

        purchase, _ = self.post("purchase", {"bottle_count": "2", "capacity_liters": "0.250", "acquisition_cost": "12.30"})
        self.assertEqual(purchase.status_code, 302)
        self.assertEqual(self.post("consumption", {"quantity_liters": "0.500"})[0].status_code, 302)
        self.assertEqual(self.post("loss", {"quantity_liters": "0.250"})[0].status_code, 302)
        self.assertEqual(self.post("count", {"observed_liters": "0.400"})[0].status_code, 302)
        self.assertEqual(paint_stock_liters(db.session, self.reference_id), Decimal("0.400"))
        self.assertEqual(db.session.query(PaintMovement).count(), 5)
        self.assertEqual(self.post("consumption", {"quantity_liters": "1.000"})[0].status_code, 400)
        self.assertEqual(db.session.query(PaintMovement).count(), 5)
        history = self.client.get(f"/admin/paintinventory/{self.reference_id}/historico/", headers=self.headers)
        self.assertEqual(history.status_code, 200)
        self.assertIn(b"12.30", history.data)
        self.assertIn(b"-0.350", history.data)

    def test_inventory_cards_filters_swatch_and_existing_actions(self):
        db.session.add(PaintColorLink(
            reference_id=self.reference_id, commercial_color_code='satinado_gris',
        ))
        spray = PaintReference(
            brand_range='Synthetic Spray', color_name='Primer RAL', ral_code='7016',
            finish='Mate', texture='Lisa', paint_type='Aerosol', category='imprimación',
            purchase_format_liters=Decimal('0.400'), minimum_stock_liters=Decimal('0.100'),
            is_active=True,
        )
        db.session.add(spray)
        db.session.commit()
        listing = self.client.get('/admin/paintinventory/', headers=self.headers)
        self.assertEqual(listing.status_code, 200)
        html = listing.get_data(as_text=True)
        self.assertEqual(html.count('class="mw-paint-inventory__card"'), 2)
        self.assertIn('background-color: #494949', html)
        self.assertIn('data-category="imprimacion" data-spray="true"', html)
        self.assertIn('data-search="Synthetic Spray Primer RAL 7016 Mate"', html)
        self.assertIn('paint_inventory_list.js', html)
        self.assertNotIn('onclick=', html)
        for label in ('Inicial', 'Compra', 'Consumo', 'Pérdida', 'Recuento', 'Histórico'):
            self.assertIn(f'>{label}</a>', html)

    def test_concurrent_duplicate_key_integrity_error_is_not_a_500(self):
        path, hidden = self.form("purchase")
        first = self.client.post(path, headers=self.headers, data={
            **hidden, "bottle_count": "1", "capacity_liters": "2.500",
        })
        self.assertEqual(first.status_code, 302)
        existing = db.session.query(PaintMovement).one()
        with patch.object(db.session, "scalar", side_effect=[None, existing]), patch(
            "api.admin.record_paint_purchase",
            side_effect=IntegrityError("INSERT", {}, Exception("duplicate request_key")),
        ):
            retry = self.client.post(path, headers=self.headers, data={
                **hidden, "bottle_count": "1", "capacity_liters": "2.500",
            })
        self.assertEqual(retry.status_code, 302)
        self.assertEqual(db.session.query(PaintMovement).count(), 1)
        self.assertEqual(paint_stock_liters(db.session, self.reference_id), Decimal("2.500"))

    def test_purchase_price_and_opening_valuation_admin_flow(self):
        self.assertEqual(self.post("initial", {"quantity_liters": "2.000"})[0].status_code, 302)
        path, hidden = self.form("valoracion")
        without_csrf = self.client.post(path, headers=self.headers, data={
            "mode": "opening", "quantity_liters": "1.000", "total_cost": "6.00",
            "basis": "estimated", "reason": "Synthetic estimate", "request_key": hidden["request_key"],
        })
        self.assertEqual(without_csrf.status_code, 400)
        self.assertEqual(db.session.query(PaintValuationEntry).count(), 1)
        response = self.client.post(path, headers=self.headers, data={
            **hidden, "mode": "opening", "quantity_liters": "1.000", "total_cost": "6.00",
            "basis": "estimated", "reason": "Synthetic estimate",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(valuation_balance(db.session, self.reference_id)["unknown_liters"], Decimal("1.000"))
        purchase, _ = self.post("purchase", {
            "bottle_count": "1", "capacity_liters": "2.000", "acquisition_cost": "12.00",
            "purchase_supplier": "Test supplier", "purchase_invoice_number": "S-42",
        })
        self.assertEqual(purchase.status_code, 302)
        listing = self.client.get('/admin/paintinventory/', headers=self.headers)
        self.assertIn(b'Valor parcial', listing.data)
        self.assertIn(b'6.0000', listing.data)
        history = self.client.get(f"/admin/paintinventory/{self.reference_id}/historico/", headers=self.headers)
        self.assertIn(b'paint-price-chart', history.data)
        self.assertIn(b'Test supplier', history.data)
        self.assertEqual(paint_stock_liters(db.session, self.reference_id), Decimal("4.000"))

    def test_opening_calculator_recomputes_client_total_and_preserves_liters(self):
        self.assertEqual(self.post("initial", {"quantity_liters": "2.000"})[0].status_code, 302)
        path, hidden = self.form("valoracion")
        html = self.client.get(path, headers=self.headers).get_data(as_text=True)
        self.assertIn('name="quantity_liters" min="0.001" max="2.000" step="0.001" value="2"', html)
        self.assertIn('data-paint-calculator', html)
        response = self.client.post(path, headers=self.headers, data={
            **hidden, "mode": "opening", "valuation_input": "container",
            "quantity_liters": "1.500", "capacity_choice": "0.750",
            "container_price": "12.30", "total_cost": "0.01",
            "basis": "accredited", "reason": "Synthetic documented invoice",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(paint_stock_liters(db.session, self.reference_id), Decimal("2.000"))
        balance = valuation_balance(db.session, self.reference_id)
        self.assertEqual((balance["unknown_liters"], balance["known_value"]),
                         (Decimal("0.500"), Decimal("24.600000")))
        duplicate = self.client.post(path, headers=self.headers, data={
            **hidden, "mode": "opening", "valuation_input": "container",
            "quantity_liters": "1.500", "capacity_choice": "0.750", "container_price": "12.30",
            "basis": "accredited", "reason": "Synthetic documented invoice",
        })
        self.assertEqual(duplicate.status_code, 302)
        self.assertEqual(valuation_balance(db.session, self.reference_id)["known_value"], Decimal("24.600000"))

    def test_custom_container_and_direct_total_remain_available(self):
        self.assertEqual(self.post("initial", {"quantity_liters": "2.000"})[0].status_code, 302)
        path, hidden = self.form("valoracion")
        invalid = self.client.post(path, headers=self.headers, data={
            **hidden, "mode": "opening", "valuation_input": "container",
            "quantity_liters": "0.500", "capacity_choice": "9.000", "container_price": "10.00",
            "basis": "estimated", "reason": "Synthetic estimate",
        })
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(valuation_balance(db.session, self.reference_id)["unknown_liters"], Decimal("2.000"))
        custom, _ = self.post("valoracion", {
            "mode": "opening", "valuation_input": "container", "quantity_liters": "0.500",
            "capacity_choice": "other", "custom_capacity_liters": "2.500", "container_price": "10.00",
            "basis": "estimated", "reason": "Synthetic quotation",
        })
        self.assertEqual(custom.status_code, 302)
        direct, _ = self.post("valoracion", {
            "mode": "opening", "valuation_input": "direct", "quantity_liters": "0.500",
            "total_cost": "7.25", "capacity_choice": "other", "custom_capacity_liters": "0",
            "container_price": "999.99", "basis": "accredited", "reason": "Synthetic invoice",
        })
        self.assertEqual(direct.status_code, 302)
        balance = valuation_balance(db.session, self.reference_id)
        self.assertEqual((balance["unknown_liters"], balance["known_value"]),
                         (Decimal("1.000"), Decimal("9.250000")))

    def test_reference_list_shows_bulk_prices_variations_and_unvalued_formats(self):
        def add_reference(name, format_liters):
            item = PaintReference(
                brand_range="Synthetic", color_name=name, finish="Satin", texture="Smooth",
                paint_type="Powder", category="esmalte", purchase_format_liters=Decimal(format_liters),
                minimum_stock_liters=Decimal("0"), is_active=True,
            )
            db.session.add(item)
            db.session.flush()
            return item

        rising = db.session.get(PaintReference, self.reference_id)
        falling = add_reference("Falling", "1.000")
        suspicious = add_reference("Suspicious", "750.000")
        accredited = add_reference("Accredited", "1.000")
        unknown = add_reference("Unknown", "1.000")
        record_paint_purchase(db.session, reference_id=rising.id, bottle_count="1", capacity_liters="2.500",
                              reason="First", acquisition_cost="25.00")
        record_paint_purchase(db.session, reference_id=rising.id, bottle_count="1", capacity_liters="2.500",
                              reason="Second", acquisition_cost="30.00")
        record_paint_purchase(db.session, reference_id=falling.id, bottle_count="1", capacity_liters="1.000",
                              reason="First", acquisition_cost="20.00")
        record_paint_purchase(db.session, reference_id=falling.id, bottle_count="1", capacity_liters="1.000",
                              reason="Second", acquisition_cost="15.00")
        record_paint_movement(db.session, reference_id=suspicious.id, movement_type="initial",
                              quantity_liters="0.750", reason="Initial")
        record_stock_valuation(db.session, reference_id=suspicious.id, quantity_liters="0.750",
                               total_cost="7.50", basis="estimated", reason="Quotation",
                               request_key="suspicious-format-test")
        record_paint_movement(db.session, reference_id=accredited.id, movement_type="initial",
                              quantity_liters="1.000", reason="Initial")
        record_stock_valuation(db.session, reference_id=accredited.id, quantity_liters="1.000",
                               total_cost="8.00", basis="accredited", reason="Invoice",
                               request_key="accredited-format-test")
        db.session.commit()

        statements = []

        def count_economic_queries(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().lower().startswith("select") and (
                "paint_movements" in statement or "paint_valuation_entries" in statement
            ):
                statements.append(statement)

        event.listen(db.engine, "before_cursor_execute", count_economic_queries)
        try:
            response = self.client.get('/admin/paintreference/', headers=self.headers)
        finally:
            event.remove(db.engine, "before_cursor_execute", count_economic_queries)
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(len(statements), 3)
        html = response.get_data(as_text=True)
        for expected in ("Pintura", "Envase", "€/L", "Var.", "30,00 €", "2,5 L",
                         "12,00 €/L", "+20,00 %", "−25,00 %", "Compra:",
                         "Referencia provisional estimada", "Referencia provisional acreditada",
                         "Sin precio conocido", "Revisar unidad"):
            self.assertIn(expected, html)
        self.assertEqual(PaintReferenceAdminView.column_list[:4],
                         ('color_name', 'purchase_price', 'unit_price', 'price_change'))
        self.assertLess(html.index('col-color_name'), html.index('col-purchase_price'))
        self.assertLess(html.index('col-purchase_price'), html.index('col-unit_price'))
        self.assertLess(html.index('col-unit_price'), html.index('col-price_change'))
        self.assertIn('<small>Synthetic</small>', html)
        self.assertIn('Duplicar pintura', html)
        self.assertIn('mw-paint-price__change--up', html)
        self.assertIn('mw-paint-price__change--down', html)
        self.assertIn('aria-label="Sin precio conocido">—</span>', html)
        self.assertIn('aria-label="Referencia provisional estimada">Provisional</small>', html)
        self.assertIn('aria-label="Referencia provisional acreditada">Provisional</small>', html)
        self.assertNotIn('7500,00 € / formato', html)
        self.assertEqual(db.session.get(PaintReference, suspicious.id).purchase_format_liters, Decimal("750.000"))
        self.assertIsNotNone(unknown.id)


if __name__ == "__main__":
    unittest.main()
