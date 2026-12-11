"""Temporary dual-mode customer authentication during the HttpOnly migration."""

from datetime import datetime, timezone

from flask import current_app, jsonify, request
from flask_jwt_extended import decode_token, get_jwt, set_access_cookies, unset_jwt_cookies, verify_jwt_in_request

from api.cors_policy import allowed_browser_origins


COOKIE_NAME = "__Host-mw_access"
PRIVATE_NO_STORE_PATHS = frozenset({
    "/api/login", "/api/signup", "/api/auth/google", "/api/me",
    "/api/auth/session", "/api/auth/session/exchange", "/api/auth/session/logout",
})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
WEBHOOK_PATHS = frozenset({"/api/webhook", "/api/paypal/webhook"})


def configure_customer_cookie_auth(app, environment):
    app.config.update(
        JWT_TOKEN_LOCATION=["headers", "cookies"],
        JWT_ACCESS_COOKIE_NAME=COOKIE_NAME,
        JWT_ACCESS_COOKIE_PATH="/",
        JWT_COOKIE_DOMAIN=None,
        JWT_COOKIE_SECURE=True,
        JWT_COOKIE_SAMESITE="Lax",
        JWT_COOKIE_CSRF_PROTECT=True,
        JWT_CSRF_IN_COOKIES=False,
        JWT_CSRF_HEADER_NAME="X-CSRF-TOKEN",
    )

    @app.before_request
    def protect_customer_cookie_requests():
        if not request.path.startswith("/api/") or request.path in WEBHOOK_PATHS or request.method == "OPTIONS":
            return None

        origin = request.headers.get("Origin")
        if request.method not in SAFE_METHODS and origin and origin not in allowed_browser_origins(environment):
            return jsonify({"message": "Origin not allowed."}), 403

        cookie = request.cookies.get(COOKIE_NAME)
        bearer = request.headers.get("Authorization", "").lower().startswith("bearer ")
        if not cookie:
            return None
        if request.method not in SAFE_METHODS and not origin:
            return jsonify({"message": "Origin required for cookie authentication."}), 403

        if bearer:
            verify_jwt_in_request(locations=["headers"])
            bearer_claims = get_jwt().copy()
            # Verifying the cookie separately also enforces its CSRF header on writes.
            verify_jwt_in_request(locations=["cookies"])
            cookie_claims = get_jwt()
            if (bearer_claims.get("sub"), bearer_claims.get("credential_version")) != (
                cookie_claims.get("sub"), cookie_claims.get("credential_version")
            ):
                return jsonify({"message": "Conflicting credentials."}), 401
        return None

    @app.after_request
    def prevent_private_auth_caching(response):
        if request.path in PRIVATE_NO_STORE_PATHS:
            response.headers["Cache-Control"] = "no-store"
        return response


def may_issue_customer_cookie(environment):
    origin = request.headers.get("Origin")
    return origin is not None and origin in allowed_browser_origins(environment)


def set_customer_access_cookie(response, encoded_token, expires_at):
    remaining = int(expires_at - datetime.now(timezone.utc).timestamp())
    if remaining <= 0:
        raise ValueError("The access token has expired.")
    set_access_cookies(response, encoded_token, max_age=remaining)
    return response


def maybe_set_login_cookie(response, user, encoded_token):
    if user.is_admin or not may_issue_customer_cookie(current_app.config.get("APP_ENV", "production")):
        return response
    return set_customer_access_cookie(response, encoded_token, decode_token(encoded_token)["exp"])


def clear_customer_access_cookie(response):
    unset_jwt_cookies(response)
    return response
