"""Seed a few synthetic delivery commitments in the dedicated Codespaces database."""

import ipaddress
import os
import socket
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

DATABASE_NAME = "metalwolft_delivery_phase1_test"
url = urlsplit(os.environ.get("TEST_DATABASE_URL", ""))
if (os.environ.get("APP_ENV") != "test"
        or os.environ.get("DATABASE_URL") != os.environ.get("TEST_DATABASE_URL")
        or url.hostname != "db" or url.port != 5432
        or url.username != "gitpod" or url.path != f"/{DATABASE_NAME}"):
    raise SystemExit("BLOCKED: dedicated local test connection is required")

from sqlalchemy import text  # noqa: E402
from app import app  # noqa: E402
from api.models import (Categories, ConfirmedOrderContext, OrderDetails, Orders,
                        Products, WorkOrder, db)  # noqa: E402

with app.app_context():
    if app.config["SQLALCHEMY_DATABASE_URI"] != os.environ["TEST_DATABASE_URL"]:
        raise SystemExit("BLOCKED: Flask selected a different database")
    name, user, address = db.session.execute(text(
        "SELECT current_database(), current_user, inet_server_addr()"
    )).one()
    resolved = {row[4][0] for row in socket.getaddrinfo("db", 5432)}
    if (name != DATABASE_NAME or user != "gitpod" or str(address) not in resolved
            or not ipaddress.ip_address(str(address)).is_private):
        raise SystemExit("BLOCKED: database identity is not the local devcontainer")

    category = db.session.query(Categories).filter_by(slug="delivery-demo-only").first()
    if category is None:
        category = Categories(nombre="Demo entrega", descripcion="Datos ficticios",
                              slug="delivery-demo-only")
        db.session.add(category)
        db.session.flush()
    products = []
    for index in (1, 2):
        slug = f"delivery-demo-model-{index}"
        product = db.session.query(Products).filter_by(slug=slug).first()
        if product is None:
            product = Products(nombre=f"Reja demo {index}", slug=slug,
                               descripcion="Producto ficticio", precio=1, categoria=category)
            db.session.add(product)
            db.session.flush()
        products.append(product)

    today = datetime.now(ZoneInfo("Europe/Madrid")).date()
    examples = (
        ("DV2001", "pendiente", today + timedelta(days=3), products[0], 3, False),
        ("DV2002", "enviado", today + timedelta(days=3), products[1], 2, True),
        ("DV2003", "pintura", today + timedelta(days=20), products[0], 4, False),
    )
    for locator, status, delivery_day, product, quantity, manufactured in examples:
        if db.session.query(Orders.id).filter_by(locator=locator).first():
            continue
        order = Orders(locator=locator, total_amount=1, order_status=status,
                       estimated_delivery_at=delivery_day)
        db.session.add(order)
        db.session.flush()
        db.session.add(OrderDetails(order_id=order.id, product_id=product.id,
                                    quantity=quantity, precio_total=1, line_type="physical"))
        db.session.add(ConfirmedOrderContext(
            order_id=order.id, source="admin_external", quote_snapshot={},
            customer_snapshot={}, payment_method="external_other",
            payment_status="confirmed", payment_amount=Decimal("1.00")))
        if manufactured:
            db.session.add(WorkOrder(order_id=order.id, schema_version=1, snapshot={},
                                     created_by="demo", manufactured_at=datetime.now()))
    db.session.commit()
print("PASS: synthetic delivery commitments are ready in the local database")
