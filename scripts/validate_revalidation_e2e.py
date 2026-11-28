"""Exercise selective Next.js invalidation against the dedicated Codespaces demo."""

import base64
import html
import json
import os
import re
from decimal import Decimal
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen


API = "http://127.0.0.1:3001"
WEB = "http://127.0.0.1:3002"
DB_NAME = "metalwolft_delivery_phase1_test"
db_url = urlsplit(os.environ.get("TEST_DATABASE_URL", ""))
if (os.environ.get("APP_ENV") != "test"
        or os.environ.get("DATABASE_URL") != os.environ.get("TEST_DATABASE_URL")
        or (db_url.hostname, db_url.port, db_url.username, db_url.path)
        != ("db", 5432, "gitpod", f"/{DB_NAME}")
        or os.environ.get("DELIVERY_ESTIMATE_REVALIDATION_URL")
        != WEB + "/api/internal/revalidate-delivery-estimate"
        or len(os.environ.get("DELIVERY_ESTIMATE_REVALIDATION_SECRET", "")) < 32):
    raise SystemExit("BLOCKED: isolated demo environment is not configured")

from sqlalchemy import text  # noqa: E402
from app import app  # noqa: E402
from api.models import db  # noqa: E402

with app.app_context():
    if app.config["SQLALCHEMY_DATABASE_URI"] != os.environ["TEST_DATABASE_URL"]:
        raise SystemExit("BLOCKED: Flask selected an unexpected database")
    identity = db.session.execute(text(
        "SELECT current_database(), current_user, inet_server_addr()"
    )).one()
    if identity[0] != DB_NAME or identity[1] != "gitpod" or not identity[2]:
        raise SystemExit("BLOCKED: local database identity mismatch")
    db.session.rollback()

auth = base64.b64encode(b"delivery-demo:local-delivery-demo-only").decode("ascii")
# Flask-Talisman marks session cookies Secure. The isolated loopback harness uses
# HTTP, while real admin traffic reaches Flask through an HTTPS proxy.
admin = build_opener(HTTPCookieProcessor(CookieJar(
    policy=DefaultCookiePolicy(secure_protocols=("http", "https"))
)))


def request(url, *, opener=None, data=None, headers=None, method=None):
    req = Request(url, data=data, headers=headers or {}, method=method)
    try:
        with (opener or urlopen)(req, timeout=15) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as error:
        return error.code, error.read().decode("utf-8")


def admin_request(path, *, data=None, headers=None):
    all_headers = {"Authorization": "Basic " + auth, **(headers or {})}
    return request(API + path, opener=admin.open, data=data, headers=all_headers)


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


for path in ("revalidate-delivery-estimate", "revalidate-product-prices"):
    status, _ = request(WEB + "/api/internal/" + path, data=b"", method="POST")
    expect(status == 401, path + " accepted an unauthenticated request")
    status, _ = request(WEB + "/api/internal/" + path, data=b"", method="POST",
                        headers={"x-delivery-revalidation-secret": "wrong"})
    expect(status == 401, path + " accepted an invalid secret")
print("PASS: both revalidation endpoints reject missing and invalid credentials")

delivery_page = WEB + "/plazos-entrega-rejas-a-medida"
product_page = WEB + "/rejas-para-ventanas/reja-tarifa-demo-1"
category_page = WEB + "/rejas-para-ventanas"


def dates_from_web():
    status, body = request(delivery_page)
    expect(status == 200, "delivery page is unavailable")
    values = re.findall(r'<time[^>]*dateTime="(\d{4}-\d{2}-\d{2})"', body, re.I)
    expect(len(values) >= 2, "delivery dates not found in server-rendered HTML")
    return values[0], values[1]


def price_from_web(url, *, card=False):
    status, body = request(url)
    expect(status == 200, "demo product page is unavailable")
    body = html.unescape(body)
    if card:
        cards = re.findall(r"<article\b[^>]*>.*?</article>", body, re.S)
        matching = [item for item in cards if "Reja tarifa demo 1" in item]
        expect(len(matching) == 1, "synthetic product card not found exactly once")
        body = matching[0]
    price_class = "mw-product-card__price-rates" if card else "mw-configurator-price-base"
    price_block = re.search(
        rf'<div class="{price_class}"[^>]*>(.*?)</div>', body, re.S
    )
    expect(price_block is not None, "price block not found in server-rendered HTML")
    price_text = re.sub(r"<[^>]*>", " ", price_block.group(1))
    match = re.search(r'(\d{1,5}(?:[.,]\d{2})?)\s*€/m²', price_text)
    expect(match is not None, "price not found in server-rendered HTML")
    return Decimal(match.group(1).replace(",", "."))


status, direct_body = request(API + "/api/delivery-estimate")
expect(status == 200, "Flask delivery API is unavailable")
direct = json.loads(direct_body)
original_dates = dates_from_web()
expect(original_dates == (direct["start_date"], direct["end_date"]),
       "initial Next.js dates differ from live Flask: check build-time cache or API target")
original_detail_price = price_from_web(product_page)
original_list_price = price_from_web(category_page, card=True)
expect(original_detail_price == original_list_price,
       "initial detail and category prices differ")
print("PASS: initial production-mode Next.js dates and synthetic prices are coherent")

status, dashboard = admin_request("/admin/")
expect(status == 200, "admin dashboard is unavailable")
widget = re.search(r'<div id="admin-delivery-widget"[^>]*>', dashboard, re.S)
expect(widget is not None, "delivery widget is unavailable")
attrs = dict(re.findall(r'data-([\w-]+)="([^"]*)"', widget.group()))
base = int(attrs["base"])
width = int(attrs["range"])
expect(base < 365, "cannot safely increment demo delivery base")

status, prices = admin_request("/admin/productprices/?published=1")
expect(status == 200, "price admin is unavailable")
csrf = re.search(r'id="product-prices"[^>]*data-csrf="([^"]+)"', prices)
expect(csrf is not None, "price CSRF token is unavailable")
row = re.search(r'<tr data-product-id="(\d+)" data-original="([^"]+)"[^>]*>\s*<td>[^<]*</td>\s*<td[^>]*>Reja tarifa demo 1\b', prices)
expect(row is not None, "synthetic product row is unavailable")
product_id, original_price = row.groups()
new_price = Decimal(original_price) + Decimal("1.00")


def save_delivery(new_base, old_base):
    payload = urlencode({"csrf_token": attrs["csrf"], "delivery_days": new_base,
                         "range_days": width, "original_delivery_days": old_base,
                         "original_range_days": width}).encode()
    status, body = admin_request("/admin/delivery-estimate/save", data=payload,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    expect(status == 200, f"delivery admin save failed ({status}): {body[:300]}")
    result = json.loads(body)
    expect(result.get("saved") and result.get("cache_revalidated"),
           "delivery was saved but Next.js revalidation failed")


def save_price(new, old):
    payload = json.dumps({"changes": [{"id": product_id, "original": str(old),
                                         "price": str(new)}]}).encode()
    status, body = admin_request("/admin/productprices/", data=payload,
                                 headers={"Content-Type": "application/json",
                                          "X-CSRF-Token": csrf.group(1)})
    expect(status == 200, f"price admin save failed ({status}): {body[:300]}")
    result = json.loads(body)
    expect(result.get("saved") == 1 and result.get("cache_revalidated"),
           "price was saved but Next.js revalidation failed")


try:
    save_delivery(base + 1, base)
    status, direct_body = request(API + "/api/delivery-estimate")
    expect(status == 200, "Flask delivery API failed after save")
    direct = json.loads(direct_body)
    updated_dates = dates_from_web()
    expect(updated_dates == (direct["start_date"], direct["end_date"]),
           "delivery cache did not update after save")
    expect(updated_dates != original_dates, "demo delivery change did not alter dates")
    expect(price_from_web(product_page) == original_detail_price,
           "delivery revalidation unexpectedly changed product price")
    save_price(new_price, Decimal(original_price))
    expect(price_from_web(product_page) == new_price, "detail price cache did not update")
    expect(price_from_web(category_page, card=True) == new_price,
           "category price cache did not update")
    expect(dates_from_web() == updated_dates,
           "product price revalidation unexpectedly changed delivery dates")
    print("PASS: delivery and price saves selectively updated production-mode Next.js")
finally:
    with app.app_context():
        current_base = db.session.execute(text(
            "SELECT delivery_days FROM delivery_estimate_config WHERE is_active = true"
        )).scalar_one()
        current_price = Decimal(str(db.session.execute(text(
            "SELECT precio FROM products WHERE id = :id"
        ), {"id": int(product_id)}).scalar_one()))
        db.session.rollback()
    expect(current_base in (base, base + 1), "demo delivery config changed concurrently")
    expect(current_price in (Decimal(original_price), new_price),
           "demo product price changed concurrently")
    if current_price != Decimal(original_price):
        save_price(Decimal(original_price), current_price)
    if current_base != base:
        save_delivery(base, current_base)
    print("PASS: synthetic demo settings restored")
