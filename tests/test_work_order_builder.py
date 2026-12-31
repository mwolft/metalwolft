import base64
import importlib.util
import json
import re
import sys
import unittest
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from unittest.mock import patch


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def has_package(package):
    try:
        return importlib.util.find_spec(package) is not None
    except (ImportError, ValueError):
        return False


HAS_DEPS = all(
    has_package(package)
    for package in (
        "flask", "flask_admin", "flask_sqlalchemy", "sqlalchemy", "slugify", "PIL", "reportlab",
    )
)


if HAS_DEPS:
    from flask import Flask, render_template_string
    from flask_admin import Admin
    from PIL import Image
    from pypdf import PdfReader
    from requests import Timeout
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy import event
    from sqlalchemy.orm import configure_mappers

    import api.admin as admin_module
    from api.models import (
        Categories,
        CheckoutSessions,
        ConfirmedOrderContext,
        OrderDetails,
        Orders,
        Products,
        PaintReference,
        PaintConsumptionConfig,
        PaintColorLink,
        PaintMovement,
        Users,
        WorkOrder,
        db,
    )
    from api.utils import ANCHORAGE_INTERIOR_HOLES, ANCHORAGE_METAL_CLAWS
    from api.work_order_builder import (
        WORK_ORDER_SCHEMA_VERSION,
        WorkOrderBuilder,
        WorkOrderData,
        WorkOrderValidationError,
        assert_snapshot_has_no_economic_data,
        get_or_create_work_order,
    )
    from api.work_order_pdf_service import generate_work_order_pdf
    from api.delivery_receipt_builder import build_delivery_receipt, DeliveryReceiptValidationError
    from api.delivery_receipt_pdf_service import generate_delivery_receipt_pdf


@unittest.skipUnless(HAS_DEPS, "Flask Admin test dependencies are not installed.")
class WorkOrderBuilderTest(unittest.TestCase):
    def setUp(self):
        admin_module.ADMIN_USER = "admin"
        admin_module.ADMIN_PW = "secret"
        configure_mappers()
        self.app = Flask(
            __name__,
            template_folder=str(SRC_DIR / "templates"),
            static_folder=str(SRC_DIR / "static"),
        )
        self.app.config.update(
            TESTING=True,
            SECRET_KEY="work-order-test-secret",
            SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        db.init_app(self.app)
        self.admin = Admin(self.app, url="/admin")
        self.view = admin_module.OrderAdminView(Orders, db.session, name="Pedidos")
        self.admin.add_view(self.view)

        with self.app.app_context():
            db.create_all()
            self.order = self._create_physical_order()
            db.session.commit()
            self.order_id = self.order.id
        self.client = self.app.test_client()

    def test_opening_new_work_order_does_not_write(self):
        with self.app.app_context():
            order = self._create_physical_order()
            db.session.commit()
            order_id = order.id
        page = self.client.get(self._work_order_url(order_id), headers=self._auth_header())
        self.assertIn(b"Crear parte", page.data)
        with self.app.app_context():
            self.assertEqual(WorkOrder.query.filter_by(order_id=order_id).count(), 0)

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _create_physical_order(
        self,
        *,
        include_second_line=False,
        image=True,
        with_checkout_session=True,
    ):
        category = Categories(
            nombre="Rejas",
            descripcion="Categoría de pruebas",
            slug=f"rejas-{Users.query.count() + Products.query.count() + 1}",
        )
        db.session.add(category)
        db.session.flush()
        product = Products(
            nombre="Reja Essex",
            descripcion="Descripción de catálogo que no debe llegar al parte.",
            precio=154.47,
            categoria_id=category.id,
            slug=f"reja-essex-{category.id}",
            imagen="https://res.cloudinary.com/dewanllxn/image/upload/essex.webp" if image else None,
            opening_type="fixed",
        )
        db.session.add(product)
        db.session.flush()
        user = Users(email=f"cliente-{category.id}@example.test", password="hash")
        db.session.add(user)
        db.session.flush()
        order = Orders(
            user_id=user.id,
            total_amount=308.94,
            locator=f"WO{category.id:04d}",
            order_date=datetime(2026, 9, 9, 10, 30),
            order_status="pendiente",
        )
        db.session.add(order)
        db.session.flush()
        detail = OrderDetails(
            order_id=order.id,
            product_id=product.id,
            quantity=2,
            line_type="physical",
            alto=109.0,
            ancho=198.0,
            anclaje=ANCHORAGE_INTERIOR_HOLES,
            color="satinado_blanco",
            screw_length_mm=150,
            screw_supplement=8.95,
            precio_total=154.47,
            firstname="María",
            lastname="Taller",
            shipping_address="Calle de prueba 1",
            shipping_city="Ciudad Real",
            shipping_postal_code="13001",
        )
        db.session.add(detail)
        if include_second_line:
            second = Products(
                nombre="Reja Vermont",
                descripcion="Otra descripción",
                precio=90.0,
                categoria_id=category.id,
                slug=f"reja-vermont-{category.id}",
                opening_type="hinged",
            )
            db.session.add(second)
            db.session.flush()
            db.session.add(
                OrderDetails(
                    order_id=order.id,
                    product_id=second.id,
                    quantity=1,
                    line_type="physical",
                    alto=80.5,
                    ancho=100.0,
                    anclaje=ANCHORAGE_METAL_CLAWS,
                    color="forja_negro",
                    screw_length_mm=None,
                    precio_total=90.0,
                )
            )
        db.session.flush()
        if with_checkout_session:
            db.session.add(
                CheckoutSessions(
                    user_id=user.id,
                    order_id=order.id,
                    public_checkout_token=f"checkout-{category.id}",
                    quote_snapshot={"lines": [{"product_name": "Reja Essex"}]},
                    customer_snapshot={
                        "firstname": "María",
                        "lastname": "Taller",
                        "phone": "600 123 123",
                        "shipping_address": "Calle de prueba 1",
                        "shipping_postal_code": "13001",
                        "shipping_city": "Ciudad Real",
                        "shipping_province": "Ciudad Real",
                        "shipping_country_code": "ES",
                    },
                )
            )
        db.session.flush()
        return order

    def _create_confirmed_context(
        self,
        order,
        *,
        source="web_checkout",
        payment_status="confirmed",
        quote_snapshot=None,
        customer_snapshot=None,
    ):
        checkout_session = getattr(order, "checkout_session", None)
        details = tuple(order.order_details or ())
        if quote_snapshot is None:
            quote_snapshot = {
                "lines": [
                    {
                        "product_id": detail.product_id,
                        "product_name": detail.product.nombre,
                    }
                    for detail in details
                ]
            }
        if customer_snapshot is None:
            customer_snapshot = {
                "firstname": "María",
                "lastname": "Contexto",
                "phone": "600 999 999",
                "shipping_address": "Calle de contexto 1",
                "shipping_postal_code": "13001",
                "shipping_city": "Ciudad Real",
                "shipping_province": "Ciudad Real",
                "shipping_country_code": "ES",
            }

        context = ConfirmedOrderContext(
            order_id=order.id,
            source=source,
            quote_snapshot=quote_snapshot,
            customer_snapshot=customer_snapshot,
            payment_method="stripe" if source == "web_checkout" else "cash",
            payment_status=payment_status,
            payment_reference=(f"pi-context-{order.id}" if source == "web_checkout" else None),
            provider_identifiers=(
                {"payment_intent_id": f"pi-context-{order.id}"}
                if source == "web_checkout"
                else None
            ),
            payment_amount=Decimal(str(order.total_amount)).quantize(Decimal("0.01")),
            currency="EUR",
            confirmed_by=(None if source == "web_checkout" else "admin"),
            source_checkout_session_id=(
                checkout_session.id if source == "web_checkout" and checkout_session else None
            ),
            internal_note=(
                None if source == "web_checkout" else "Pago externo confirmado para la prueba."
            ),
        )
        db.session.add(context)
        db.session.flush()
        return context

    def _auth_header(self):
        token = base64.b64encode(b"admin:secret").decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def _work_order_url(self, order_id=None):
        order_id = order_id or self.order_id
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(".work_order_view"):
                return rule.rule.replace("<int:order_id>", str(order_id))
        raise AssertionError("Work-order route was not registered")

    def _open_work_order(self, order_id=None):
        url = self._work_order_url(order_id)
        page = self.client.get(url, headers=self._auth_header())
        if b'Crear parte' in page.data:
            token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
            created = self.client.post(
                url.rstrip('/') + '/crear/', data={"csrf_token": token},
                headers=self._auth_header(),
            )
            self.assertEqual(created.status_code, 302)
            page = self.client.get(url, headers=self._auth_header())
        return page

    def _observations_url(self, order_id=None):
        order_id = order_id or self.order_id
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(".update_work_order_observations"):
                return rule.rule.replace("<int:order_id>", str(order_id))
        raise AssertionError("Work-order observation route was not registered")

    def _pdf_url(self, order_id=None):
        order_id = order_id or self.order_id
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(".work_order_pdf_view"):
                return rule.rule.replace("<int:order_id>", str(order_id))
        raise AssertionError("Work-order PDF route was not registered")

    def _delivery_receipt_url(self, order_id=None):
        order_id = order_id or self.order_id
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(".delivery_receipt_pdf_view"):
                return rule.rule.replace("<int:order_id>", str(order_id))
        raise AssertionError("Delivery receipt route was not registered")

    def test_delivery_receipt_web_order_is_protected_and_read_only(self):
        self.assertEqual(self.client.get(self._delivery_receipt_url()).status_code, 401)
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            before_status = order.order_status
            before_order = (order.locator, order.total_amount, order.order_date)
            writes = []

            def record_write(connection, cursor, statement, parameters, context, executemany):
                if statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")):
                    writes.append(statement)

            event.listen(db.engine, "before_cursor_execute", record_write)
            try:
                response = self.client.get(self._delivery_receipt_url(), headers=self._auth_header())
            finally:
                event.remove(db.engine, "before_cursor_execute", record_write)

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "application/pdf")
            self.assertIn("parte-entrega-", response.headers["Content-Disposition"])
            self.assertIn("no-store", response.headers["Cache-Control"])
            self.assertTrue(response.data.startswith(b"%PDF"))
            self.assertIn(b"PARTE DE ENTREGA", response.data)
            self.assertIn(b"Reja Essex", response.data)
            self.assertIn(b"FECHA DE ENTREGA", response.data)
            self.assertIn(b"FIRMA DE QUIEN RECIBE", response.data)
            self.assertNotIn(b"308.94", response.data)
            self.assertNotIn(b"154.47", response.data)
            self.assertEqual(writes, [])
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=self.order_id).count(), 0)
            db.session.expire_all()
            order = db.session.get(Orders, self.order_id)
            self.assertEqual(order.order_status, before_status)
            self.assertEqual((order.locator, order.total_amount, order.order_date), before_order)

        details = self.client.get(self._detail_url(), headers=self._auth_header())
        self.assertEqual(details.status_code, 200)
        self.assertIn(b"PARTE DE ENTREGA", details.data)

    def test_delivery_receipt_recovers_historical_customer_and_shipping(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            detail = order.order_details[0]
            detail.firstname = detail.lastname = None
            detail.shipping_address = detail.shipping_city = detail.shipping_postal_code = None
            order.checkout_session.customer_snapshot = {
                "firstname": "Ignacio", "lastname": "Historico",
                "email": "historico@example.test", "phone": "600 366 383",
                "shipping_address": "Calle Historica 366",
                "shipping_postal_code": "13001", "shipping_city": "Ciudad Real",
                "shipping_province": "Ciudad Real", "shipping_country_code": "ES",
            }
            self._create_confirmed_context(order, customer_snapshot={})
            db.session.commit()
            data = build_delivery_receipt(order)
            self.assertEqual(data.customer_name, "Ignacio Historico")
            self.assertEqual(data.phone, "600 366 383")
            self.assertEqual(data.email, "historico@example.test")
            self.assertIn("Calle Historica 366", data.delivery_address)
            self.assertIn("ES", data.delivery_address)

    def test_delivery_receipt_manual_guest_uses_snapshot_without_user(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.checkout_session.order_id = None
            db.session.delete(order.checkout_session)
            order.user_id = None
            self._create_confirmed_context(
                order,
                source="admin_external",
                customer_snapshot={
                    "firstname": "Ana", "lastname": "Sin cuenta",
                    "legal_name": "Taller Ana SL", "email": "ana@example.test",
                    "phone": "600 111 222", "shipping_address": "Avenida Manual 9",
                    "shipping_postal_code": "28001", "shipping_city": "Madrid",
                    "shipping_country_code": "ES",
                },
            )
            db.session.commit()
            self.assertIsNone(order.user)
            data = build_delivery_receipt(order)
            self.assertEqual(data.customer_name, "Taller Ana SL")
            self.assertEqual(data.email, "ana@example.test")
            self.assertTrue(generate_delivery_receipt_pdf(data).startswith(b"%PDF"))
            response = self.client.get(self._delivery_receipt_url(), headers=self._auth_header())
            self.assertEqual(response.status_code, 200)

    def test_delivery_receipt_multiple_lines_and_unambiguous_frozen_names(self):
        with self.app.app_context():
            order = self._create_physical_order(include_second_line=True)
            details = tuple(order.order_details)
            order.checkout_session.quote_snapshot = {
                "lines": [
                    {
                        "product_id": detail.product_id,
                        "product_name": f"Nombre congelado {position}",
                        "alto": detail.alto, "ancho": detail.ancho,
                        "anclaje": detail.anclaje, "color": detail.color,
                    }
                    for position, detail in enumerate(details, start=1)
                ]
            }
            db.session.commit()
            data = build_delivery_receipt(order)
            self.assertEqual(len(data.lines), 2)
            self.assertEqual([line["model_name"] for line in data.lines], ["Nombre congelado 1", "Nombre congelado 2"])
            self.assertEqual([line["quantity"] for line in data.lines], [2, 1])
            self.assertTrue(generate_delivery_receipt_pdf(data).startswith(b"%PDF"))

            order.checkout_session.quote_snapshot = {
                "lines": [{"product_id": details[0].product_id, "product_name": "Nombre sin configuración"}]
            }
            db.session.commit()
            self.assertEqual(build_delivery_receipt(order).lines[0]["model_name"], "Reja Essex")

    def test_delivery_receipt_paginates_long_orders_without_cutting_articles(self):
        with self.app.app_context():
            data = build_delivery_receipt(db.session.get(Orders, self.order_id))
        one_page = PdfReader(BytesIO(generate_delivery_receipt_pdf(data)))
        self.assertEqual(len(one_page.pages), 1)

        long_data = replace(
            data,
            lines=tuple({**data.lines[0], "model_name": f"Modelo entregado {index}"} for index in range(30)),
        )
        long_pdf = PdfReader(BytesIO(generate_delivery_receipt_pdf(long_data)))
        self.assertGreater(len(long_pdf.pages), 1)
        text = "\n".join(page.extract_text() for page in long_pdf.pages)
        self.assertIn("Modelo entregado 0", text)
        self.assertIn("Modelo entregado 29", text)
        self.assertIn("FIRMA DE QUIEN RECIBE", text)

    def test_delivery_receipt_can_use_matching_frozen_work_order_name(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            get_or_create_work_order(db_session=db.session, order=order, created_by="admin")
            db.session.commit()
            order.order_details[0].product.nombre = "Nombre vivo cambiado"
            db.session.commit()

            data = build_delivery_receipt(order)
            self.assertEqual(data.lines[0]["model_name"], "Reja Essex")

            order.work_order.snapshot["lines"][0]["dimensions"]["height"] = "999"
            self.assertEqual(build_delivery_receipt(order).lines[0]["model_name"], "Nombre vivo cambiado")

    def test_delivery_receipt_rejects_design_service_without_creating_work_order(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.order_details[0].line_type = "design_service"
            db.session.commit()
            with self.assertRaises(DeliveryReceiptValidationError):
                build_delivery_receipt(order)

        details = self.client.get(self._detail_url(), headers=self._auth_header())
        self.assertEqual(details.status_code, 200)
        self.assertNotIn(b"PARTE DE ENTREGA</a>", details.data)
        response = self.client.get(self._delivery_receipt_url(), headers=self._auth_header())
        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=self.order_id).count(), 0)

    def _manufactured_url(self, *, manufactured, order_id=None):
        order_id = order_id or self.order_id
        endpoint_suffix = ".mark_work_order_manufactured" if manufactured else ".unmark_work_order_manufactured"
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(endpoint_suffix):
                return rule.rule.replace("<int:order_id>", str(order_id))
        raise AssertionError("Work-order manufactured route was not registered")

    def _detail_url(self, order_id=None):
        order_id = order_id or self.order_id
        for rule in self.app.url_map.iter_rules():
            if rule.endpoint.endswith(".details_view"):
                return f"{rule.rule}?id={order_id}"
        raise AssertionError("Order details route was not registered")

    def test_snapshot_v1_freezes_physical_configuration_without_economic_data(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            work_order, created = get_or_create_work_order(
                db_session=db.session,
                order=order,
                created_by="admin",
            )
            db.session.commit()

            self.assertTrue(created)
            self.assertEqual(work_order.schema_version, WORK_ORDER_SCHEMA_VERSION)
            self.assertIsNone(work_order.snapshot["order"]["estimated_delivery_date"])
            self.assertEqual(work_order.snapshot["lines"][0]["quantity"], 2)
            self.assertEqual(work_order.snapshot["lines"][0]["dimensions"], {
                "unit": "cm", "height": "109", "width": "198",
            })
            self.assertEqual(work_order.snapshot["lines"][0]["anchorage"]["label"], "Agujeros interiores")
            self.assertEqual(work_order.snapshot["lines"][0]["color"]["label"], "Blanco liso")
            self.assertEqual(work_order.snapshot["lines"][0]["color"]["finish_label"], "Satinado liso")
            self.assertEqual(work_order.snapshot["lines"][0]["screws"]["display"], "150 mm")
            self.assertEqual(work_order.snapshot["lines"][0]["opening_type"]["label"], "Fija")
            self.assertEqual(
                work_order.snapshot["lines"][0]["image_url"],
                "https://res.cloudinary.com/dewanllxn/image/upload/essex.webp",
            )
            self.assertEqual(work_order.snapshot["customer"]["phone"], "600 123 123")
            self.assertEqual(work_order.snapshot["customer"]["email"], order.user.email)
            self.assertIn("Ciudad Real", work_order.snapshot["customer"]["delivery_address"])
            assert_snapshot_has_no_economic_data(work_order.snapshot)
            snapshot_json = json.dumps(work_order.snapshot, ensure_ascii=False).lower()
            for forbidden in ("precio", "subtotal", "descuento", "iva", "stripe", "paypal", "factura"):
                self.assertNotIn(forbidden, snapshot_json)

    def test_work_order_prefers_confirmed_context_customer_snapshot(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            self._create_confirmed_context(
                order,
                customer_snapshot={
                    "firstname": "Ana",
                    "lastname": "Confirmada",
                    "phone": "600 777 777",
                    "shipping_address": "Avenida del contexto 10",
                    "shipping_postal_code": "13002",
                    "shipping_city": "Ciudad Real",
                    "shipping_province": "Ciudad Real",
                    "shipping_country_code": "ES",
                },
            )
            work_order, _created = get_or_create_work_order(
                db_session=db.session,
                order=order,
                created_by="admin",
            )
            db.session.commit()

            customer = work_order.snapshot["customer"]
            self.assertEqual(customer["name"], "Ana Confirmada")
            self.assertEqual(customer["phone"], "600 777 777")
            self.assertIn("Avenida del contexto 10", customer["delivery_address"])

    def test_historical_work_order_recovers_missing_customer_and_delivery_metadata_read_only(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            detail = order.order_details[0]
            detail.firstname = None
            detail.lastname = None
            detail.shipping_address = None
            detail.shipping_city = None
            detail.shipping_postal_code = None
            detail.billing_address = None
            detail.billing_city = None
            detail.billing_postal_code = None
            order.checkout_session.customer_snapshot = {
                "firstname": "Ignacio",
                "lastname": "Historico",
                "email": "ignacio.historico@example.test",
                "phone": "600 366 383",
                "shipping_address": "Calle Historica 366",
                "shipping_postal_code": "13001",
                "shipping_city": "Ciudad Real",
                "shipping_province": "Ciudad Real",
                "shipping_country_code": "ES",
            }
            self._create_confirmed_context(order, customer_snapshot={})
            order.estimated_delivery_at = date(2026, 10, 6)

            historical_snapshot = WorkOrderBuilder.build_snapshot(order)
            historical_snapshot["customer"] = {
                "name": None,
                "phone": None,
                "delivery_address": [],
            }
            historical_snapshot["order"].pop("estimated_delivery_date")
            work_order = WorkOrder(
                order_id=order.id,
                schema_version=WORK_ORDER_SCHEMA_VERSION,
                snapshot=historical_snapshot,
                created_by="admin",
            )
            db.session.add(work_order)
            db.session.commit()
            original_snapshot = deepcopy_json(work_order.snapshot)

            data = WorkOrderBuilder.from_work_order(work_order)

            self.assertEqual(data.customer["name"], "Ignacio Historico")
            self.assertEqual(data.customer["phone"], "600 366 383")
            self.assertEqual(data.customer["email"], "ignacio.historico@example.test")
            self.assertIn("Calle Historica 366", data.customer["delivery_address"])
            self.assertEqual(data.order["estimated_delivery_date"], "06/10/2026")
            self.assertEqual(work_order.snapshot, original_snapshot)

        html = self._open_work_order()
        self.assertEqual(html.status_code, 200)
        rendered = html.get_data(as_text=True)
        self.assertIn("Ignacio Historico", rendered)
        self.assertIn("600 366 383", rendered)
        self.assertIn("ignacio.historico@example.test", rendered)
        self.assertIn("Calle Historica 366", rendered)
        self.assertIn("Entrega estimada", rendered)
        self.assertIn("06/10/2026", rendered)

    def test_existing_work_order_is_unique_and_catalog_changes_do_not_change_it(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            work_order, created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            same, created_again = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin-2"
            )
            self.assertTrue(created)
            self.assertFalse(created_again)
            self.assertEqual(same.id, work_order.id)
            unique_constraint_names = {
                constraint.name
                for constraint in WorkOrder.__table__.constraints
                if constraint.__class__.__name__ == "UniqueConstraint"
            }
            self.assertIn("uq_work_orders_order_id", unique_constraint_names)

            product = order.order_details[0].product
            product.nombre = "Nombre cambiado"
            product.imagen = "https://res.cloudinary.com/dewanllxn/image/upload/cambiada.webp"
            product.opening_type = "hinged"
            order.checkout_session.customer_snapshot = {
                "firstname": "Cambio",
                "lastname": "Posterior",
                "phone": "600 000 000",
                "shipping_address": "Calle posterior 1",
                "shipping_city": "Otra ciudad",
                "shipping_postal_code": "00000",
            }
            db.session.commit()

            data = WorkOrderBuilder.from_work_order(db.session.get(WorkOrder, work_order.id))
            self.assertEqual(data.lines[0]["model_name"], "Reja Essex")
            self.assertEqual(data.lines[0]["opening_type"]["label"], "Fija")
            self.assertEqual(
                data.lines[0]["image_url"],
                "https://res.cloudinary.com/dewanllxn/image/upload/essex.webp",
            )
            self.assertEqual(data.customer["name"], "María Taller")
            self.assertEqual(data.customer["phone"], "600 123 123")
            self.assertEqual(data.customer["email"], order.user.email)

    def test_multiple_lines_and_historical_gaps_are_explicit(self):
        with self.app.app_context():
            order = self._create_physical_order(include_second_line=True, image=False)
            db.session.commit()
            work_order, _created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            lines = work_order.snapshot["lines"]
            self.assertEqual([line["line_number"] for line in lines], [1, 2])
            self.assertIsNone(lines[0]["image_url"])
            self.assertEqual(lines[1]["quantity"], 1)
            self.assertEqual(lines[1]["dimensions"]["height"], "80.5")
            self.assertEqual(lines[1]["screws"]["display"], "No aplica")
            self.assertEqual(lines[1]["opening_type"]["label"], "Abatible")

    def test_snapshot_rejects_untrusted_image_urls_without_using_live_catalog_afterwards(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.order_details[0].product.imagen = "https://example.test/untrusted-image.png"
            db.session.commit()
            work_order, _created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            self.assertIsNone(work_order.snapshot["lines"][0]["image_url"])

            order.order_details[0].product.imagen = "https://res.cloudinary.com/dewanllxn/image/upload/new.png"
            db.session.commit()
            data = WorkOrderBuilder.from_work_order(work_order)
            self.assertIsNone(data.lines[0]["image_url"])

    def test_html_work_order_image_host_is_permitted_by_flask_csp(self):
        app_source = (SRC_DIR / "app.py").read_text(encoding="utf-8")
        self.assertIn('"img-src": ["\'self\'", "https://res.cloudinary.com"]', app_source)

    def test_design_service_orders_are_rejected_without_persisting_a_work_order(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.order_details[0].line_type = "design_service"
            with self.assertRaises(WorkOrderValidationError):
                get_or_create_work_order(db_session=db.session, order=order, created_by="admin")
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=order.id).count(), 0)

    def test_internal_notes_are_mutable_without_changing_snapshot(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            work_order, _created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            original_snapshot = deepcopy_json(work_order.snapshot)
            work_order.internal_notes = "Comprobar remates antes de embalar."
            db.session.commit()
            self.assertEqual(work_order.snapshot, original_snapshot)
            work_order.snapshot = {"schema_version": 1, "order": {}, "customer": {}, "lines": []}
            with self.assertRaises(ValueError):
                db.session.commit()
            db.session.rollback()

    def test_admin_work_order_view_is_protected_and_contains_no_economic_data(self):
        unauthenticated = self.client.get(self._work_order_url())
        self.assertEqual(unauthenticated.status_code, 401)

        response = self._open_work_order()
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"PARTE DE FABRICACI", response.data.upper())
        self.assertIn(b"Reja Essex", response.data)
        self.assertIn(b"109 cm", response.data)
        self.assertIn(b"198 cm", response.data)
        self.assertIn(b"Agujeros interiores", response.data)
        self.assertIn(b"Blanco liso", response.data)
        self.assertIn(b"150 mm", response.data)
        self.assertNotIn(b"308.94", response.data)
        self.assertNotIn(b"precio_total", response.data)
        self.assertNotIn(b"PayPal", response.data)

        with self.app.app_context():
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=self.order_id).count(), 1)

    def test_html_work_order_shows_no_consta_when_estimated_delivery_is_absent(self):
        response = self._open_work_order()

        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.get_data(as_text=True),
            r"Entrega estimada</span>\s*<strong>No consta</strong>",
        )

    def test_html_work_order_renders_no_consta_when_customer_email_is_unavailable(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.user_id = None
            db.session.commit()
            db.session.expire(order, ["user"])

        response = self._open_work_order()

        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.get_data(as_text=True),
            r"Email</dt>\s*<dd>No consta</dd>",
        )

    def test_admin_notes_require_csrf_and_preserve_snapshot(self):
        response = self._open_work_order()
        csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()

        missing_csrf = self.client.post(
            self._observations_url(),
            data={"internal_notes": "No debe guardarse"},
            headers=self._auth_header(),
        )
        self.assertEqual(missing_csrf.status_code, 302)

        with self.app.app_context():
            work_order = db.session.query(WorkOrder).filter_by(order_id=self.order_id).one()
            original_snapshot = deepcopy_json(work_order.snapshot)

        saved = self.client.post(
            self._observations_url(),
            data={"csrf_token": csrf_token, "internal_notes": "Preparar embalaje reforzado."},
            headers=self._auth_header(),
        )
        self.assertEqual(saved.status_code, 302)
        with self.app.app_context():
            work_order = db.session.query(WorkOrder).filter_by(order_id=self.order_id).one()
            self.assertEqual(work_order.internal_notes, "Preparar embalaje reforzado.")
            self.assertEqual(work_order.snapshot, original_snapshot)

    def test_pdf_uses_frozen_work_order_data_and_safe_cloudinary_png_rendering(self):
        class FakeImageResponse:
            status_code = 200
            headers = {"Content-Type": "image/png", "Content-Length": "70"}

            def __init__(self, content):
                self._content = content

            def iter_content(self, chunk_size):
                yield self._content

        png = Path(__file__).read_bytes()[:0]
        image_buffer = __import__("io").BytesIO()
        Image.new("RGB", (4, 4), "white").save(image_buffer, format="PNG")
        png = image_buffer.getvalue()

        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.order_details[0].quantity = 12
            order.estimated_delivery_at = date(2026, 10, 6)
            db.session.flush()
            work_order, _created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            data = WorkOrderBuilder.from_work_order(work_order)
            original_snapshot = deepcopy_json(work_order.snapshot)
            order.order_details[0].product.nombre = "Nombre vivo que no debe usarse"
            db.session.commit()

            with patch(
                "api.work_order_pdf_service.requests.get",
                return_value=FakeImageResponse(png),
            ) as request_get:
                pdf = generate_work_order_pdf(data)

            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertIn(b"Reja Essex", pdf)
            self.assertIn(b"Unidades: 12", pdf)
            self.assertIn(b"ENTREGA ESTIMADA", pdf)
            self.assertIn(b"06/10/2026", pdf)
            self.assertIn(b"EMAIL", pdf)
            self.assertIn(order.user.email.encode("utf-8"), pdf)
            self.assertNotIn(b"CANTIDAD", pdf)
            self.assertNotIn(b"308.94", pdf)
            self.assertNotIn(b"PayPal", pdf)
            self.assertEqual(work_order.snapshot, original_snapshot)
            self.assertIn("/image/upload/f_png/", request_get.call_args.args[0])

    def test_pdf_renders_no_consta_when_customer_email_is_unavailable(self):
        data = WorkOrderData(
            schema_version=WORK_ORDER_SCHEMA_VERSION,
            order={
                "locator": "WOEMAIL",
                "ordered_at": "09/09/2026",
                "estimated_delivery_date": None,
            },
            customer={
                "name": "Cliente sin correo",
                "phone": "600 000 000",
                "delivery_address": ["Calle de prueba 1", "13001 Ciudad Real"],
            },
            lines=(
                {
                    "line_number": 1,
                    "product_id": 46,
                    "model_name": "Reja Essex",
                    "quantity": 1,
                    "dimensions": {"unit": "cm", "height": "109", "width": "198"},
                    "anchorage": {"label": "Agujeros interiores"},
                    "color": {"label": "Blanco liso", "finish_label": "Satinado liso"},
                    "screws": {"display": "150 mm"},
                    "opening_type": {"label": "Fija"},
                    "image_url": None,
                },
            ),
            generated_at="20/09/2026",
            internal_notes=None,
            manufactured_at=None,
            manufactured_by=None,
        )

        pdf = generate_work_order_pdf(data)

        self.assertIn(b"EMAIL", pdf)
        self.assertIn(b"No consta", pdf)

    def test_pdf_endpoint_is_protected_and_handles_missing_images(self):
        with self.app.app_context():
            order = self._create_physical_order(image=False)
            db.session.commit()
            order_id = order.id
            get_or_create_work_order(db_session=db.session, order=order, created_by="admin")
            db.session.commit()

        unauthenticated = self.client.get(self._pdf_url(order_id))
        self.assertEqual(unauthenticated.status_code, 401)
        response = self.client.get(self._pdf_url(order_id), headers=self._auth_header())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/pdf")
        self.assertIn(b"Imagen no disponible", response.data)
        self.assertIn(b"ENTREGA ESTIMADA", response.data)
        self.assertIn(b"No consta", response.data)
        self.assertNotIn(b"precio_total", response.data)

    def test_pdf_handles_image_download_failure_and_multiple_frozen_lines(self):
        with self.app.app_context():
            order = self._create_physical_order(include_second_line=True)
            db.session.commit()
            work_order, _created = get_or_create_work_order(
                db_session=db.session, order=order, created_by="admin"
            )
            db.session.commit()
            data = WorkOrderBuilder.from_work_order(work_order)
            with patch("api.work_order_pdf_service.requests.get", side_effect=Timeout):
                pdf = generate_work_order_pdf(data)

            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertIn(b"Reja Essex", pdf)
            self.assertIn(b"Reja Vermont", pdf)
            self.assertIn(b"Imagen no disponible", pdf)
            self.assertNotIn(b"precio_total", pdf)
            self.assertNotIn(b"308.94", pdf)

    def test_manufactured_state_requires_csrf_preserves_order_and_can_be_reversed(self):
        view = self._open_work_order()
        csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"', view.data).group(1).decode()
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            initial_status = order.order_status
            initial_snapshot = deepcopy_json(order.work_order.snapshot)

        unauthenticated = self.client.post(
            self._manufactured_url(manufactured=True),
            data={"csrf_token": csrf_token, "confirm_manufactured": "yes"},
        )
        self.assertEqual(unauthenticated.status_code, 401)
        rejected = self.client.post(
            self._manufactured_url(manufactured=True),
            data={"confirm_manufactured": "yes"},
            headers=self._auth_header(),
        )
        self.assertEqual(rejected.status_code, 302)
        marked = self.client.post(
            self._manufactured_url(manufactured=True),
            data={"csrf_token": csrf_token, "confirm_manufactured": "yes"},
            headers=self._auth_header(),
        )
        self.assertEqual(marked.status_code, 302)
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            self.assertEqual(order.order_status, initial_status)
            self.assertEqual(order.work_order.snapshot, initial_snapshot)
            self.assertIsNotNone(order.work_order.manufactured_at)
            self.assertEqual(order.work_order.manufactured_by, "admin")

        unmarked = self.client.post(
            self._manufactured_url(manufactured=False),
            data={"csrf_token": csrf_token, "confirm_manufactured": "yes"},
            headers=self._auth_header(),
        )
        self.assertEqual(unmarked.status_code, 302)
        with self.app.app_context():
            work_order = db.session.query(WorkOrder).filter_by(order_id=self.order_id).one()
            self.assertIsNone(work_order.manufactured_at)
            self.assertIsNone(work_order.manufactured_by)

    def test_paint_dashboard_forecast_filters_and_reference_alerts(self):
        self.admin.add_view(admin_module.PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory"))
        self.admin.add_view(admin_module.PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales"))
        self.admin.add_view(admin_module.PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios"))
        with self.app.app_context():
            paid = db.session.get(Orders, self.order_id)
            paid.checkout_session.status = "paid"
            paid.order_details[0].quantity = 4
            work_order, _ = get_or_create_work_order(db_session=db.session, order=paid, created_by="admin")
            work_order.manufactured_at = datetime.now()
            work_order.manufactured_by = "admin"
            extra = self._create_physical_order(include_second_line=True)
            extra.checkout_session.status = "paid"
            extra.order_status = "pintura"
            extra.order_details[0].color = "historico_desconocido"
            extra.order_details[1].color = None
            excluded = self._create_physical_order()
            excluded.checkout_session.status = "paid"
            excluded.order_status = "embalaje"
            unpaid = self._create_physical_order()
            unpaid.checkout_session.status = "pending_payment"
            design = self._create_physical_order()
            design.checkout_session.status = "paid"
            design.order_details[0].line_type = "design_service"
            for name, minimum, initial in (("A", "2.000", "1.000"), ("B", "1.000", None), ("C", "3.000", "4.000")):
                reference = PaintReference(
                    brand_range="Synthetic", color_name=name, finish="Satin", texture="Smooth",
                    paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
                    minimum_stock_liters=Decimal(minimum), is_active=True,
                )
                db.session.add(reference)
                db.session.flush()
                if name in {"A", "B"}:
                    db.session.add(PaintColorLink(reference_id=reference.id, commercial_color_code="satinado_blanco"))
                if initial:
                    db.session.add(PaintMovement(reference_id=reference.id, movement_type="initial", quantity_liters=Decimal(initial), reason="Synthetic stock"))
            db.session.commit()
            forecast_queries = []
            def count_forecast_queries(connection, cursor, statement, parameters, context, executemany):
                forecast_queries.append(statement)
            event.listen(db.engine, "before_cursor_execute", count_forecast_queries)
            with self.app.test_request_context("/admin/"):
                forecast = admin_module._paint_production_dashboard(db.session)
            event.remove(db.engine, "before_cursor_execute", count_forecast_queries)
            with self.app.test_request_context("/admin/"):
                queue = admin_module._pending_manufacturing_queue(db.session)
            self.assertEqual(forecast["units"], 7)
            self.assertEqual([color["units"] for color in forecast["colors"]], [4, 2, 1])
            self.assertEqual(len(forecast["colors"][0]["references"]), 2)
            self.assertEqual(forecast["colors"][0]["orders"][0]["units"], 4)
            self.assertEqual(forecast["colors"][0]["orders"][0]["locator"], paid.locator)
            self.assertEqual(forecast["colors"][0]["swatch"], "#ffffff")
            self.assertIn("/paintcolorlink/new/", forecast["colors"][0]["link_url"])
            self.assertIn("/consumption/", forecast["colors"][0]["references"][0]["consumption_url"])
            self.assertEqual(forecast["colors"][0]["references"][0]["stock"], Decimal("1.000"))
            self.assertEqual(forecast["unlinked"], 2)
            self.assertEqual(len(forecast["alerts"]), 2)
            self.assertEqual(len(forecast["inventory"]), 3)
            self.assertEqual(forecast["inventory"][0]["display_name"], "Synthetic · A")
            self.assertEqual(forecast["inventory"][0]["finish"], "Satin")
            self.assertEqual([item["status"] for item in forecast["inventory"]], ["Stock bajo", "Agotado", "Disponible"])
            self.assertEqual(forecast["stock_alert_count"], 2)
            self.assertEqual(forecast["alert_count"], 4)
            # One batched query reads primer/enamel progress for all physical lines.
            self.assertLessEqual(len(forecast_queries), 10)
            self.assertNotIn(excluded.locator, [detail["locator"] for color in forecast["colors"] for detail in color["details"]])
            self.assertNotIn(unpaid.locator, [detail["locator"] for color in forecast["colors"] for detail in color["details"]])
            self.assertNotIn(design.locator, [detail["locator"] for color in forecast["colors"] for detail in color["details"]])
            self.assertNotIn(paid.locator, [item["locator"] for item in queue])

    def test_paint_dashboard_empty_orders_still_reports_low_stock_without_n_plus_one(self):
        self.admin.add_view(admin_module.PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory"))
        self.admin.add_view(admin_module.PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales"))
        self.admin.add_view(admin_module.PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios"))
        with self.app.app_context():
            for index in range(12):
                db.session.add(PaintReference(
                    brand_range="Synthetic", color_name=f"Color {index}", finish="Satin", texture="Smooth",
                    paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
                    minimum_stock_liters=Decimal("1.000"), is_active=True,
                ))
            db.session.add(PaintReference(
                brand_range="Synthetic", color_name="Inactive", finish="Satin", texture="Smooth",
                paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
                minimum_stock_liters=Decimal("1.000"), is_active=False,
            ))
            db.session.commit()
            queries = []
            def count_queries(connection, cursor, statement, parameters, context, executemany):
                queries.append(statement)
            event.listen(db.engine, "before_cursor_execute", count_queries)
            try:
                with self.app.test_request_context("/admin/"):
                    forecast = admin_module._paint_production_dashboard(db.session)
            finally:
                event.remove(db.engine, "before_cursor_execute", count_queries)
            self.assertEqual(forecast["units"], 0)
            self.assertEqual(len(forecast["alerts"]), 12)
            self.assertEqual(len(forecast["inventory"]), 12)
            self.assertLessEqual(len(queries), 6)

    def test_paint_dashboard_groups_order_lines_and_sorts_by_delivery(self):
        self.admin.add_view(admin_module.PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory"))
        self.admin.add_view(admin_module.PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales"))
        self.admin.add_view(admin_module.PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios"))
        with self.app.app_context():
            later = db.session.get(Orders, self.order_id)
            later.checkout_session.status = "paid"
            later.estimated_delivery_at = date(2026, 10, 10)
            earlier = self._create_physical_order(include_second_line=True)
            earlier.checkout_session.status = "paid"
            earlier.estimated_delivery_at = date(2026, 10, 1)
            earlier.order_details[1].color = "satinado_blanco"
            db.session.commit()
            with self.app.test_request_context("/admin/"):
                forecast = admin_module._paint_production_dashboard(db.session)
            color = next(group for group in forecast["colors"] if group["code"] == "satinado_blanco")
            self.assertEqual(color["units"], 5)
            self.assertEqual([order["locator"] for order in color["orders"]], [earlier.locator, later.locator])
            self.assertEqual([order["units"] for order in color["orders"]], [3, 2])
            self.assertEqual([len(order["lines"]) for order in color["orders"]], [2, 1])
            self.assertEqual(color["orders"][0]["delivery_date"], date(2026, 10, 1))

    def test_paint_forecast_keeps_enamel_alternatives_and_primer_separate(self):
        self.admin.add_view(admin_module.PaintInventoryAdminView(name="Stock de pinturas", endpoint="paintinventory"))
        self.admin.add_view(admin_module.PaintColorLinkAdminView(PaintColorLink, db.session, name="Colores comerciales"))
        self.admin.add_view(admin_module.PaintConsumptionConfigAdminView(PaintConsumptionConfig, db.session, name="Consumos medios"))
        with self.app.app_context():
            db.session.add(PaintConsumptionConfig(
                id=1, enamel_liters_per_unit=Decimal("0.750"), primer_liters_per_unit=Decimal("0.500")
            ))
            order = db.session.get(Orders, self.order_id)
            order.checkout_session.status = "paid"
            for name, category, stock in (("A", "esmalte", "1.000"),
                                          ("B", "esmalte", "2.000"),
                                          ("Primer", "imprimación", "0.500"),
                                          ("Primer B", "imprimación", "2.000")):
                reference = PaintReference(
                    brand_range="Synthetic", color_name=name, finish="Satin", texture="Smooth",
                    paint_type="Powder", category=category, purchase_format_liters=Decimal("2.500"),
                    minimum_stock_liters=Decimal("0"), is_active=True,
                )
                db.session.add(reference)
                db.session.flush()
                db.session.add(PaintColorLink(reference_id=reference.id, commercial_color_code="satinado_blanco"))
                db.session.add(PaintMovement(reference_id=reference.id, movement_type="initial",
                                             quantity_liters=Decimal(stock), reason="Synthetic stock"))
            db.session.commit()
            with self.app.test_request_context("/admin/"):
                forecast = admin_module._paint_production_dashboard(db.session)
            color = next(group for group in forecast["colors"] if group["code"] == "satinado_blanco")
            self.assertEqual(color["needed"], Decimal("1.500"))
            self.assertEqual([reference["display_name"] for reference in color["references"]],
                             ["Synthetic · A", "Synthetic · B"])
            self.assertEqual([reference["forecast"]["deficit"] for reference in color["references"]],
                             [Decimal("0.500"), Decimal("0.000")])
            self.assertEqual(forecast["primer"]["needed"], Decimal("1.000"))
            self.assertEqual(len(forecast["primer"]["references"]), 2)
            self.assertEqual(forecast["primer"]["references"][0]["forecast"]["deficit"], Decimal("0.500"))
            self.assertEqual(forecast["primer"]["references"][0]["forecast"]["bottles"], 1)
            self.assertEqual(forecast["primer"]["references"][1]["forecast"]["deficit"], Decimal("0.000"))
            self.assertEqual(forecast["primer"]["references"][1]["forecast"]["bottles"], 0)
            self.assertEqual(db.session.query(PaintMovement).count(), 4)

    def test_production_queue_accepts_confirmed_web_context_without_final_checkout_status(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.checkout_session.status = "pending_payment"
            context = self._create_confirmed_context(order)
            db.session.commit()

            with self.app.test_request_context("/admin/"):
                queue = admin_module._pending_manufacturing_queue(db.session)

            self.assertEqual([item["locator"] for item in queue], [order.locator])
            self.assertEqual(context.payment_status, "confirmed")
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=order.id).count(), 0)

    def test_production_queue_accepts_confirmed_context_without_checkout_session(self):
        with self.app.app_context():
            order = self._create_physical_order(with_checkout_session=False)
            context = self._create_confirmed_context(order, source="admin_external")
            db.session.commit()

            with self.app.test_request_context("/admin/"):
                queue = admin_module._pending_manufacturing_queue(db.session)

            self.assertIsNone(order.checkout_session)
            self.assertEqual(context.source, "admin_external")
            self.assertEqual([item["locator"] for item in queue], [order.locator])
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=order.id).count(), 0)

    def test_guest_manual_order_reaches_production_and_uses_its_frozen_customer_snapshot(self):
        with self.app.app_context():
            order = self._create_physical_order(with_checkout_session=False)
            order.user_id = None
            self._create_confirmed_context(
                order,
                source="admin_external",
                customer_snapshot={
                    "firstname": "Ana",
                    "lastname": "Sin Cuenta",
                    "email": "manual@example.test",
                    "phone": "600 888 888",
                    "billing_address": "Calle Fiscal 1",
                    "billing_postal_code": "13001",
                    "billing_city": "Ciudad Real",
                    "billing_province": "Ciudad Real",
                    "billing_country_code": "ES",
                    "shipping_address": "Calle Entrega 2",
                    "shipping_postal_code": "13002",
                    "shipping_city": "Ciudad Real",
                    "shipping_province": "Ciudad Real",
                    "shipping_country_code": "ES",
                },
            )
            db.session.commit()
            db.session.expire(order, ["user"])
            order_id = order.id

            with self.app.test_request_context("/admin/"):
                queue = admin_module._pending_manufacturing_queue(db.session)
            self.assertIn(order.locator, [item["locator"] for item in queue])

        html = self._open_work_order(order_id)
        self.assertEqual(html.status_code, 200)
        self.assertIn(b"Ana Sin Cuenta", html.data)

        with patch("api.work_order_pdf_service.requests.get", side_effect=Timeout):
            pdf = self.client.get(self._pdf_url(order_id), headers=self._auth_header())
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        self.assertTrue(pdf.data.startswith(b"%PDF"))

        with self.app.app_context():
            work_order = db.session.query(WorkOrder).filter_by(order_id=order_id).one()
            self.assertEqual(work_order.snapshot["customer"]["name"], "Ana Sin Cuenta")
            self.assertEqual(work_order.snapshot["customer"]["phone"], "600 888 888")

    def test_production_queue_excludes_nonconfirmed_context_despite_final_checkout_status(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.checkout_session.status = "paid"
            connection = db.session.connection()
            connection.exec_driver_sql("PRAGMA ignore_check_constraints = ON")
            try:
                self._create_confirmed_context(order, payment_status="pending")

                with self.app.test_request_context("/admin/"):
                    queue = admin_module._pending_manufacturing_queue(db.session)

                self.assertNotIn(order.locator, [item["locator"] for item in queue])
            finally:
                db.session.rollback()
                db.session.connection().exec_driver_sql("PRAGMA ignore_check_constraints = OFF")

    def test_production_queue_preserves_historical_checkout_fallback_without_creating_work_orders(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            order.checkout_session.status = "order_created"
            design_order = self._create_physical_order()
            design_order.order_details[0].line_type = "design_service"
            design_order.checkout_session.status = "order_created"
            cancelled_order = self._create_physical_order()
            cancelled_order.checkout_session.status = "order_created"
            cancelled_order.order_status = "cancelado"
            unpaid_order = self._create_physical_order()
            unpaid_order.checkout_session.status = "pending_payment"
            paid_historical_order = self._create_physical_order()
            paid_historical_order.checkout_session.status = "paid"
            multiple_order = self._create_physical_order(include_second_line=True)
            multiple_order.checkout_session.status = "order_created"
            db.session.commit()

            with self.app.test_request_context("/admin/"):
                queue = admin_module._pending_manufacturing_queue(db.session)
            self.assertEqual(
                [item["locator"] for item in queue],
                [order.locator, paid_historical_order.locator, multiple_order.locator],
            )
            self.assertIn("2 ud.", queue[0]["summary"])
            self.assertEqual(queue[2]["summary"], "2 configuraciones · 3 unidades")
            self.assertNotIn(design_order.locator, [item["locator"] for item in queue])
            self.assertNotIn(cancelled_order.locator, [item["locator"] for item in queue])
            self.assertNotIn(unpaid_order.locator, [item["locator"] for item in queue])
            self.assertEqual(db.session.query(WorkOrder).filter_by(order_id=order.id).count(), 0)

            order.checkout_session.status = "pending_payment"
            db.session.commit()
            with self.app.test_request_context("/admin/"):
                remaining_after_unpaid = admin_module._pending_manufacturing_queue(db.session)
            self.assertEqual(
                [item["locator"] for item in remaining_after_unpaid],
                [paid_historical_order.locator, multiple_order.locator],
            )

            order.checkout_session.status = "order_created"
            get_or_create_work_order(db_session=db.session, order=order, created_by="admin")
            db.session.commit()
            order.work_order.manufactured_at = datetime.now()
            order.work_order.manufactured_by = "admin"
            db.session.commit()
            with self.app.test_request_context("/admin/"):
                remaining = admin_module._pending_manufacturing_queue(db.session)
            self.assertEqual(
                [item["locator"] for item in remaining],
                [paid_historical_order.locator, multiple_order.locator],
            )

    def test_production_queue_exposes_frozen_configurations_and_delivery_countdown(self):
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            detail = order.order_details[0]
            detail.product.nombre = "Nombre vivo del catálogo"
            order.checkout_session.quote_snapshot = {
                "lines": [{
                    "product_id": detail.product_id,
                    "product_name": "Reja fija Essex congelada",
                }]
            }
            order.estimated_delivery_at = date(2026, 9, 16)

            with self.app.test_request_context("/admin/"):
                item = admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))
                self.assertEqual((item["status_code"], item["status_label"]), ("pendiente", "Recibido"))
                self.assertEqual(item["forecast_date"], "16/09/2026 · miércoles")
                self.assertEqual(item["delivery_countdown"], "Faltan 7 días")
                self.assertEqual(item["configurations"], ({
                    "model_name": "Reja fija Essex congelada",
                    "quantity": 2,
                    "quantity_label": "2 uds.",
                    "color_label": "Blanco liso",
                    "color_swatch": "#ffffff",
                    "color_forja": False,
                    "height": "109",
                    "width": "198",
                },))

                order.estimated_delivery_at = date(2026, 9, 10)
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["forecast_date"],
                    "10/09/2026 · jueves",
                )
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["delivery_countdown"],
                    "Falta 1 día",
                )
                order.estimated_delivery_at = date(2026, 9, 9)
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["delivery_countdown"],
                    "Entrega hoy",
                )
                order.estimated_delivery_at = date(2026, 9, 7)
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["delivery_countdown"],
                    "Retraso: 2 días",
                )
                order.estimated_delivery_at = None
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["forecast_date"],
                    "No consta",
                )
                self.assertIsNone(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["delivery_countdown"]
                )

                order.checkout_session.quote_snapshot = {"lines": []}
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["configurations"][0]["model_name"],
                    "Nombre vivo del catálogo",
                )

                self._create_confirmed_context(
                    order,
                    quote_snapshot={
                        "lines": [{
                            "product_id": detail.product_id,
                            "product_name": "Reja fija Essex congelada desde contexto",
                        }]
                    },
                )
                db.session.expire(order, ["confirmed_order_context"])
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order, today=date(2026, 9, 9))["configurations"][0]["model_name"],
                    "Reja fija Essex congelada desde contexto",
                )

            multiple_order = self._create_physical_order(include_second_line=True)
            multiple_order.checkout_session.quote_snapshot = {
                "lines": [
                    {
                        "product_id": multiple_order.order_details[0].product_id,
                        "product_name": "Reja fija Essex",
                    },
                    {
                        "product_id": multiple_order.order_details[1].product_id,
                        "product_name": "Reja Vermont",
                    },
                ]
            }
            with self.app.test_request_context("/admin/"):
                multiple_item = admin_module._pending_manufacturing_item(
                    multiple_order,
                    today=date(2026, 9, 9),
                )
            self.assertEqual(
                [(line["model_name"], line["quantity_label"]) for line in multiple_item["configurations"]],
                [("Reja fija Essex", "2 uds."), ("Reja Vermont", "1 ud.")],
            )
            self.assertEqual(
                [(line["height"], line["width"]) for line in multiple_item["configurations"]],
                [("109", "198"), ("80.5", "100")],
            )

    def test_production_queue_colors_stay_with_their_order_lines(self):
        with self.app.app_context():
            order = self._create_physical_order(include_second_line=True)
            first, second = order.order_details
            with self.app.test_request_context("/admin/"):
                second.color = "satinado_blanco"
                same = admin_module._pending_manufacturing_item(order)["configurations"]
                self.assertEqual([line["color_label"] for line in same], ["Blanco liso", "Blanco liso"])

                second.color = "forja_negro"
                different = admin_module._pending_manufacturing_item(order)["configurations"]
                self.assertEqual([line["color_label"] for line in different], ["Blanco liso", "Negro forja"])
                self.assertEqual([line["color_swatch"] for line in different], ["#ffffff", "#1a1a1a"])
                self.assertEqual([line["color_forja"] for line in different], [False, True])

                first.color = "gris"
                second.color = "RAL 9005"
                historical = admin_module._pending_manufacturing_item(order)["configurations"]
                self.assertEqual([line["color_label"] for line in historical], ["gris", "RAL 9005"])
                self.assertEqual([line["color_swatch"] for line in historical], [None, None])

                second.color = None
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order)["configurations"][1]["color_label"],
                    "Color no consta",
                )

    def test_production_queue_color_template_escapes_historical_values(self):
        template = (SRC_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
        match = re.search(
            r'(<div class="admin-production-queue__configuration">.*?{% endfor %}\s*</div>)',
            template,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        with self.app.app_context():
            html = render_template_string(match.group(1), item={"configurations": [{
                "model_name": "Reja de prueba", "quantity_label": "1 ud.",
                "color_label": '<script>alert("x")</script>', "color_swatch": None,
                "color_forja": False,
            }]})
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(html.count("admin-production-queue__color-text"), 1)

    def test_production_queue_status_badge_uses_one_order_status_for_multiple_lines(self):
        labels = {
            "pendiente": "Recibido",
            "fabricacion": "En fabricación",
            "pintura": "En pintura",
            "embalaje": "En embalaje",
        }
        with self.app.app_context():
            order = db.session.get(Orders, self.order_id)
            with self.app.test_request_context("/admin/"):
                for status, label in labels.items():
                    with self.subTest(status=status):
                        order.order_status = status
                        item = admin_module._pending_manufacturing_item(order)
                        self.assertEqual((item["status_code"], item["status_label"]), (status, label))
                order.order_status = "unexpected"
                item = admin_module._pending_manufacturing_item(order)
                self.assertEqual((item["status_code"], item["status_label"]), ("unknown", "Estado no disponible"))

                multiple_order = self._create_physical_order(include_second_line=True)
                multiple_order.order_status = "pintura"
                multiple_item = admin_module._pending_manufacturing_item(multiple_order)
                self.assertEqual(len(multiple_item["configurations"]), 2)
                self.assertEqual((multiple_item["status_code"], multiple_item["status_label"]), ("pintura", "En pintura"))

        template = (SRC_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
        self.assertEqual(template.count('admin-production-queue__status--{{ item.status_code }}'), 1)
        self.assertLess(template.index('{{ item.locator }}'), template.index('{{ item.status_label }}'))
        self.assertLess(template.index('{{ item.status_label }}'), template.index('{{ item.customer_name }}'))

    def test_production_queue_forecast_weekdays_and_template(self):
        weekdays = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
        for day, weekday in enumerate(weekdays, 7):
            with self.subTest(weekday=weekday):
                self.assertEqual(
                    admin_module._queue_forecast_date(date(2026, 9, day)),
                    f"{day:02d}/09/2026 · {weekday}",
                )
        self.assertEqual(admin_module._queue_forecast_date(None), "No consta")
        template = (SRC_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn("Previsión: {{ item.forecast_date }}", template)
        self.assertIn("{{ item.delivery_countdown }}", template)
        self.assertIn("{{ item.status_label }}", template)
        self.assertIn("{{ item.work_order_url }}", template)

    def test_production_queue_destination_uses_shipping_city_only(self):
        with self.app.app_context():
            order = self._create_physical_order(include_second_line=True)
            first, second = order.order_details
            first.shipping_city = "Madrid"
            second.shipping_city = "Barcelona"
            order.checkout_session.customer_snapshot = {
                "shipping_city": "Sevilla", "billing_city": "Valencia",
            }
            with self.app.test_request_context("/admin/"):
                item = admin_module._pending_manufacturing_item(order)
                self.assertEqual(item["destination_city"], "Madrid")
                self.assertEqual(len(item["configurations"]), 2)

                first.shipping_city = None
                self.assertIsNone(admin_module._pending_manufacturing_item(order)["destination_city"])

                first.shipping_address = first.shipping_postal_code = None
                self.assertEqual(
                    admin_module._pending_manufacturing_item(order)["destination_city"], "Sevilla",
                )

                order.checkout_session.customer_snapshot = {"billing_city": "Valencia"}
                self.assertIsNone(admin_module._pending_manufacturing_item(order)["destination_city"])

    def test_production_queue_destination_template_escapes_and_omits_missing_city(self):
        template = (SRC_DIR / "templates" / "admin" / "dashboard.html").read_text(encoding="utf-8")
        match = re.search(
            r'({% if item.destination_city %}<span class="admin-production-queue__destination">.*?{% endif %})',
            template,
        )
        self.assertIsNotNone(match)
        self.assertLess(template.index("{{ item.customer_name }}"), template.index("{{ item.destination_city }}"))
        self.assertLess(template.index("{{ item.destination_city }}"), template.index("{{ configuration.model_name }}"))
        with self.app.app_context():
            self.assertEqual(render_template_string(match.group(1), item={"destination_city": None}), "")
            html = render_template_string(
                match.group(1), item={"destination_city": '<script>alert("x")</script>'},
            )
        self.assertIn("Destino: &lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_order_detail_action_is_only_available_for_physical_orders(self):
        physical_response = self.client.get(self._detail_url(), headers=self._auth_header())
        self.assertEqual(physical_response.status_code, 200)
        self.assertIn(b"PARTE DE TRABAJO", physical_response.data)

        with self.app.app_context():
            physical = db.session.get(Orders, self.order_id)
            physical.order_details[0].line_type = "design_service"
            db.session.commit()

        design_response = self.client.get(self._detail_url(), headers=self._auth_header())
        self.assertEqual(design_response.status_code, 200)
        self.assertIn(b"No disponible para dise", design_response.data)


def deepcopy_json(value):
    return json.loads(json.dumps(value))


if __name__ == "__main__":
    unittest.main()
