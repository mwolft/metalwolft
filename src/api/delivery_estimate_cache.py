"""Notify Next.js after committed administrative changes."""

import os
import json
from urllib.parse import urlsplit, urlunsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


REVALIDATION_PATH = "/api/internal/revalidate-delivery-estimate"
PRODUCT_PRICE_REVALIDATION_PATH = "/api/internal/revalidate-product-prices"


def _revalidate_cache(logger, path, *, environ=None, http_open=None):
    config = os.environ if environ is None else environ
    secret = config.get("DELIVERY_ESTIMATE_REVALIDATION_SECRET", "")
    configured_target = config.get("DELIVERY_ESTIMATE_REVALIDATION_URL", "")
    if not secret or len(secret) < 32 or not configured_target:
        logger.warning("delivery_cache_revalidation_not_configured")
        return False

    try:
        configured = urlsplit(configured_target)
        target = urlunsplit(configured._replace(path=path))
        parsed = urlsplit(target)
        target_port = parsed.port
        frontend_host = urlsplit(config.get("FRONTEND_URL", "")).hostname
    except ValueError:
        logger.warning("delivery_cache_revalidation_target_rejected")
        return False
    app_env = config.get("APP_ENV", "")
    local_hosts = {"127.0.0.1", "localhost", "::1"}
    if (configured.path != REVALIDATION_PATH or parsed.path != path
            or parsed.query or parsed.fragment
            or parsed.username or parsed.password or not parsed.hostname
            or parsed.scheme not in {"http", "https"}
            or (app_env == "production" and (parsed.scheme != "https" or parsed.hostname != frontend_host
                                             or target_port not in (None, 443)))
            or (app_env not in {"production", "development", "test"})
            or (app_env != "production" and parsed.hostname not in local_hosts)):
        logger.warning("delivery_cache_revalidation_target_rejected")
        return False

    open_request = http_open or build_opener(_NoRedirect()).open
    try:
        request = Request(target, headers={"x-delivery-revalidation-secret": secret},
                          data=b"", method="POST")
        with open_request(request, timeout=3) as response:
            if response.status != 200 or json.loads(response.read()).get("revalidated") is not True:
                logger.warning("delivery_cache_revalidation_failed status=%s", response.status)
                return False
    except Exception as exc:
        logger.warning("delivery_cache_revalidation_failed error_type=%s", type(exc).__name__)
        return False
    return True


def revalidate_delivery_estimate_cache(logger, *, environ=None, http_open=None):
    return _revalidate_cache(logger, REVALIDATION_PATH, environ=environ, http_open=http_open)


def revalidate_product_prices_cache(logger, *, environ=None, http_open=None):
    return _revalidate_cache(logger, PRODUCT_PRICE_REVALIDATION_PATH,
                             environ=environ, http_open=http_open)
