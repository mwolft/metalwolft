"""Browser-origin policy; authentication remains the responsibility of each route."""

import os
from urllib.parse import urlsplit

from flask import request


PUBLIC_READ_PATHS = frozenset({
    "/api/categories", "/api/products", "/api/posts", "/api/delivery-estimate",
    "/api/sitemap/products", "/api/product_images",
})
PUBLIC_READ_PREFIXES = (
    "/api/category/", "/api/posts/",
)
WEBHOOK_PATHS = frozenset({"/api/webhook", "/api/paypal/webhook"})
ALLOWED_HEADERS = "Content-Type, Authorization, Idempotency-Key"
ALLOWED_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"


def allowed_browser_origins(environment):
    origins = {"https://www.metalwolft.com", "https://metalwolft.com"}
    configured = os.getenv("FRONTEND_URL", "").rstrip("/")
    if configured and urlsplit(configured).scheme == "https":
        origins.add(configured)
    if environment != "production":
        origins.update({
            "http://localhost:3000", "http://localhost:3002",
            "http://127.0.0.1:3000", "http://127.0.0.1:3002",
        })
        codespace = os.getenv("CODESPACE_NAME", "")
        if codespace and all(char.isalnum() or char == "-" for char in codespace):
            origins.add(f"https://{codespace}-3002.app.github.dev")
        origins.update(
            value.strip().rstrip("/") for value in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
            if value.strip()
        )
    return origins


def is_public_read(path, method):
    if method != "GET":
        return False
    if path in PUBLIC_READ_PATHS or any(path.startswith(prefix) for prefix in PUBLIC_READ_PREFIXES):
        return True
    return path.startswith("/api/products/") and path.count("/") == 3


def apply_cors_policy(response, environment):
    # Route-local legacy headers must not override this single final policy.
    for header in (
        "Access-Control-Allow-Origin", "Access-Control-Allow-Credentials",
        "Access-Control-Allow-Headers", "Access-Control-Allow-Methods",
    ):
        response.headers.pop(header, None)

    path = request.path
    origin = request.headers.get("Origin")
    if not origin or not path.startswith("/api/") or path in WEBHOOK_PATHS:
        return response

    requested_method = request.headers.get("Access-Control-Request-Method", "GET") if request.method == "OPTIONS" else request.method
    if is_public_read(path, requested_method):
        response.headers["Access-Control-Allow-Origin"] = "*"
    elif origin in allowed_browser_origins(environment):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.vary.add("Origin")
    else:
        return response

    if request.method == "OPTIONS":
        response.headers["Access-Control-Allow-Methods"] = ALLOWED_METHODS
        response.headers["Access-Control-Allow-Headers"] = ALLOWED_HEADERS
    return response
