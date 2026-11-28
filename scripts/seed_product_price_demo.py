"""Add synthetic price rows to the isolated Codespaces delivery demo database."""

import ipaddress
import os
import socket
from urllib.parse import urlsplit


DATABASE_NAME = "metalwolft_delivery_phase1_test"
url = urlsplit(os.environ.get("TEST_DATABASE_URL", ""))
if (os.environ.get("APP_ENV") != "test"
        or os.environ.get("DATABASE_URL") != os.environ.get("TEST_DATABASE_URL")
        or url.hostname != "db" or url.port != 5432
        or url.username != "gitpod" or url.path != f"/{DATABASE_NAME}"):
    raise SystemExit("BLOCKED: dedicated local test connection is required")

from sqlalchemy import text  # noqa: E402
from app import app  # noqa: E402
from api.models import Categories, Products, Subcategories, db  # noqa: E402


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

    category = db.session.query(Categories).filter_by(slug="price-demo-only").first()
    if category is None:
        category = Categories(nombre="Tarifas demo", descripcion="Datos ficticios",
                              slug="price-demo-only")
        db.session.add(category)
        db.session.flush()
    subcategory = db.session.query(Subcategories).filter_by(nombre="Fijas demo", categoria_id=category.id).first()
    if subcategory is None:
        subcategory = Subcategories(nombre="Fijas demo", categoria=category)
        db.session.add(subcategory)
        db.session.flush()
    for index, price, discount, published in (
        (1, 95.00, None, True),
        (2, 125.50, 110.00, True),
        (3, 159.00, None, True),
        (4, 189.00, None, False),
    ):
        slug = f"price-demo-model-{index}"
        if db.session.query(Products.id).filter_by(slug=slug).first():
            continue
        db.session.add(Products(
            nombre=f"Reja tarifa demo {index}", slug=slug,
            descripcion="Producto ficticio", categoria=category, subcategoria=subcategory,
            sort_order=index, precio=price, precio_rebajado=discount,
            published=published, available_for_sale=published,
        ))
    db.session.commit()
print("PASS: synthetic price rows are ready in the local database")
