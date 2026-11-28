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

    category = db.session.query(Categories).filter_by(slug="rejas-para-ventanas").first()
    if category is None:
        category = Categories(nombre="Rejas para ventanas", descripcion="Catalogo ficticio de pruebas",
                              slug="rejas-para-ventanas")
        db.session.add(category)
        db.session.flush()
    subcategory = db.session.query(Subcategories).filter_by(nombre="Fijas demo", categoria_id=category.id).first()
    if subcategory is None:
        subcategory = Subcategories(nombre="Fijas demo", categoria=category)
        db.session.add(subcategory)
        db.session.flush()
    hinged_subcategory = db.session.query(Subcategories).filter_by(
        nombre="Abatibles demo", categoria_id=category.id
    ).first()
    if hinged_subcategory is None:
        hinged_subcategory = Subcategories(nombre="Abatibles demo", categoria=category)
        db.session.add(hinged_subcategory)
        db.session.flush()

    catalog_models = (
        ("reja-fija-albany", "Reja fija Albany", "fixed", 10),
        ("reja-fija-idaho", "Reja fija Idaho", "fixed", 11),
        ("reja-abatible-essex", "Reja abatible Essex", "hinged", 12),
        ("reja-abatible-albany", "Reja abatible Albany", "hinged", 13),
        ("reja-abatible-cortland", "Reja abatible Cortland", "hinged", 14),
        ("reja-abatible-idaho", "Reja abatible Idaho", "hinged", 15),
        ("reja-abatible-maryland-para-ventanas", "Reja abatible Maryland para ventanas", "hinged", 16),
        ("reja-fija-cortland", "Reja fija Cortland", "fixed", 17),
        ("reja-fija-maryland", "Reja fija Maryland", "fixed", 18),
        ("reja-fija-essex", "Reja fija Essex", "fixed", 19),
        ("reja-puerta-albany", "Reja puerta Albany", "fixed", 20),
        ("reja-puerta-cortland", "Reja puerta Cortland", "fixed", 21),
        ("reja-puerta-maryland", "Reja puerta Maryland", "fixed", 22),
    )
    for slug, name, opening_type, sort_order in catalog_models:
        if db.session.query(Products.id).filter_by(slug=slug).first():
            continue
        db.session.add(Products(
            nombre=name, descripcion="Producto ficticio para validar el build",
            categoria=category,
            subcategoria=hinged_subcategory if opening_type == "hinged" else subcategory,
            sort_order=sort_order, precio=150.00, opening_type=opening_type,
            published=True, available_for_sale=True,
        ))

    for index, price, discount, published in (
        (1, 95.00, None, True),
        (2, 125.50, 110.00, True),
        (3, 159.00, None, True),
        (4, 189.00, None, False),
    ):
        slug = f"reja-tarifa-demo-{index}"
        product = db.session.query(Products).filter_by(slug=slug).first()
        if product:
            product.categoria = category
            product.subcategoria = subcategory
            continue
        db.session.add(Products(
            nombre=f"Reja tarifa demo {index}",
            descripcion="Producto ficticio", categoria=category, subcategoria=subcategory,
            sort_order=index, precio=price, precio_rebajado=discount,
            published=published, available_for_sale=published,
        ))
    # Previous seed versions supplied slugs that the model hook overwrote, creating
    # visible duplicate fixtures on every run. Retire only those local demo rows.
    legacy_names = {f"{name} demo" for _, name, _, _ in catalog_models}
    legacy_names.add("Reja abatible Maryland demo")
    for product in db.session.query(Products).filter(
        Products.categoria_id == category.id,
        Products.nombre.in_(legacy_names),
    ):
        product.available_for_sale = False
        product.published = False
    for index in range(1, 5):
        name = f"Reja tarifa demo {index}"
        canonical_slug = f"reja-tarifa-demo-{index}"
        for product in db.session.query(Products).filter_by(
            categoria_id=category.id, nombre=name
        ):
            if product.slug != canonical_slug:
                product.available_for_sale = False
                product.published = False

    db.session.commit()
    expected = {slug for slug, _, _, _ in catalog_models}
    expected.update(f"reja-tarifa-demo-{index}" for index in range(1, 5))
    actual = {
        product.slug for product in db.session.query(Products).filter(
            Products.categoria_id == category.id,
            Products.slug.in_(expected),
        )
    }
    if actual != expected:
        raise SystemExit("BLOCKED: local seed persisted unexpected product slugs: "
                         + ", ".join(sorted(expected - actual)))
    visible = db.session.query(Products).filter_by(
        categoria_id=category.id, published=True, available_for_sale=True,
    ).all()
    visible_slugs = [product.slug for product in visible]
    required = expected - {"reja-tarifa-demo-4"}
    if not required <= set(visible_slugs) or visible_slugs.count("reja-tarifa-demo-1") != 1:
        raise SystemExit("BLOCKED: local catalog visibility does not match the synthetic fixture")
print("PASS: 17 synthetic catalog and price slugs persisted in the local database")
