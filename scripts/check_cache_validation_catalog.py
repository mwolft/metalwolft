"""Fail before Next build if the isolated Flask catalog fixture is incomplete."""

import json
from urllib.request import urlopen


API = "http://127.0.0.1:3001/api"
CATEGORY = "rejas-para-ventanas"
FEATURED = {"reja-fija-albany", "reja-fija-idaho", "reja-abatible-essex"}
HINGED = {
    "reja-abatible-albany", "reja-abatible-cortland", "reja-abatible-essex",
    "reja-abatible-idaho", "reja-abatible-maryland-para-ventanas",
}
FAMILY_VARIANTS = {
    "reja-fija-albany", "reja-fija-cortland", "reja-fija-maryland",
    "reja-fija-essex", "reja-fija-idaho", "reja-puerta-albany",
    "reja-puerta-cortland", "reja-puerta-maryland",
}
PRICE_DEMO = "reja-tarifa-demo-1"


def fetch(path):
    with urlopen(API + path, timeout=10) as response:
        if response.status != 200:
            raise RuntimeError(f"Unexpected local API status for {path}")
        return json.load(response)


categories = fetch("/categories")
if not any(category.get("slug") == CATEGORY for category in categories):
    raise SystemExit("BLOCKED: public test category is absent from /api/categories")

products = fetch(f"/category/{CATEGORY}/products")
if not isinstance(products, list) or any(not isinstance(product, dict) for product in products):
    raise SystemExit("BLOCKED: category API did not return a list of product objects")
by_slug = {product.get("slug"): product for product in products}
required = FEATURED | HINGED | FAMILY_VARIANTS | {PRICE_DEMO}
missing = required - by_slug.keys()
if missing:
    actual = sorted(slug for slug in by_slug if isinstance(slug, str))
    raise SystemExit(
        f"BLOCKED: category API returned {len(products)} products, "
        f"{len(required) - len(missing)}/{len(required)} required slugs; "
        "missing: " + ", ".join(sorted(missing)) + "; "
        "first actual slugs: " + ", ".join(actual[:8])
    )
if any(by_slug[slug].get("opening_type") != "hinged" for slug in HINGED):
    raise SystemExit("BLOCKED: synthetic hinged product type is incorrect")
if any(not by_slug[slug].get("available_for_sale") for slug in required):
    raise SystemExit("BLOCKED: a required synthetic product is unavailable")

sitemap = fetch("/sitemap/products")
sitemap_slugs = {
    product.get("slug") for product in sitemap
    if product.get("category_slug") == CATEGORY
}
if not required <= sitemap_slugs:
    raise SystemExit("BLOCKED: synthetic catalog is absent from the sitemap API")

for slug in sorted(required):
    detail = fetch(f"/{CATEGORY}/{slug}")
    if detail.get("slug") != slug or detail.get("category_slug") != CATEGORY:
        raise SystemExit(f"BLOCKED: synthetic product detail is inconsistent: {slug}")

delivery = fetch("/delivery-estimate")
if not delivery.get("start_date") or not delivery.get("end_date"):
    raise SystemExit("BLOCKED: local delivery estimate is incomplete")

print("PASS: all catalog, product, sitemap and delivery API build inputs are ready locally")
