import sys
import os

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

import re
import logging
from urllib.parse import urlencode, urlsplit
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from datetime import timedelta
from flask import Flask, jsonify, send_from_directory, request, current_app, redirect
from flask_migrate import Migrate
from flask_jwt_extended import JWTManager
from flask_talisman import Talisman

from api.utils import APIException, mail
from api.routes import api
from api.admin import setup_admin, _admin_credentials_valid
from api.admin_csrf import submitted_admin_csrf_token, valid_admin_csrf_token
from api.cors_policy import apply_cors_policy
from api.customer_cookie_auth import configure_customer_cookie_auth
from api.commands import setup_commands
from api.models import db
from api.seo_routes import seo_bp
from api.email_routes import email_bp
from api.customer_photo_routes import PhotoUploadRequest, customer_photo_bp
from api.customer_photo_license import PHOTO_LICENSE_TEXT, PHOTO_LICENSE_VERSION
from api.password_recovery_endpoints import auth_bp
from api.credential_security import register_credential_revocation
from api.invoice_preview import api_invoice_preview
from api.budget_routes import budget_bp
from api.security_routes import security_bp
from api.product_lifecycle import resolve_publicly_accessible_product_by_slugs
from legacy_public_routes import (
    REDIRECT_MAP, GONE_PATHS, NEXT_STOREFRONT_REDIRECTS,
    NEXT_PRODUCT_REDIRECT_SLUGS,
)


# 1) Entorno y paths
static_file_dir = os.path.abspath(
    os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "build")
)
hashed_asset_segment_pattern = re.compile(r"^[0-9a-f]{8,}$", re.IGNORECASE)
BOOLEAN_TRUE_VALUES = {"1", "true", "t", "yes", "on"}
BOOLEAN_FALSE_VALUES = {"0", "false", "f", "no", "off"}
LOCAL_SQLITE_DATABASE_URI = "sqlite:////tmp/test.db"
PRODUCTION_APP_ENV = "production"
VALID_APP_ENVIRONMENTS = {PRODUCTION_APP_ENV, "development", "test"}
NON_PRODUCT_PATH_PREFIXES = {"admin", "api", "mi-cuenta", "static"}
STOREFRONT_URL = "https://www.metalwolft.com"
PRODUCT_REDIRECT_QUERY_KEYS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
})
LEGACY_COMMERCE_REDIRECTS = {
    "/cart": "/cart",
    "/checkout-form": "/checkout",
    "/login": "/login",
    "/mi-cuenta": "/mi-cuenta",
    "/profile": "/mi-cuenta",
    "/thank-you": "/thank-you",
}


def parse_boolean_env(name, *, default=False):
    raw_value = os.getenv(name)
    if raw_value is None or raw_value.strip() == "":
        return default

    normalized_value = raw_value.strip().lower()
    if normalized_value in BOOLEAN_TRUE_VALUES:
        return True
    if normalized_value in BOOLEAN_FALSE_VALUES:
        return False

    logging.getLogger(__name__).warning(
        "Invalid boolean value for %s=%r. Falling back to %s.",
        name,
        raw_value,
        default,
    )
    return default


def resolve_app_environment(app_env=None):
    environment_name = app_env if app_env is not None else os.getenv("APP_ENV")
    if environment_name is None or environment_name.strip() == "":
        raise RuntimeError(
            "APP_ENV is required and must be one of: production, development, test."
        )

    normalized_environment = environment_name.strip().lower()
    if normalized_environment not in VALID_APP_ENVIRONMENTS:
        raise RuntimeError(
            "Invalid APP_ENV. Expected one of: production, development, test."
        )

    return normalized_environment


def resolve_database_uri(database_url=None, app_env=None):
    environment = resolve_app_environment(app_env)
    configured_database_url = (
        database_url if database_url is not None else os.getenv("DATABASE_URL")
    )
    if configured_database_url:
        return configured_database_url.replace("postgres://", "postgresql://")

    if environment == PRODUCTION_APP_ENV:
        raise RuntimeError(
            "DATABASE_URL is required when APP_ENV=production. "
            "Production startup is blocked to avoid unsafe SQLite fallback."
        )

    return LOCAL_SQLITE_DATABASE_URI


def resolve_signing_keys(app_env=None, environ=None):
    environment = resolve_app_environment(app_env)
    config = os.environ if environ is None else environ
    flask_key = config.get("FLASK_APP_KEY")
    jwt_key = config.get("JWT_SECRET_KEY")
    if environment != PRODUCTION_APP_ENV:
        return flask_key if flask_key is not None else "sample key", jwt_key

    for name, value in (("FLASK_APP_KEY", flask_key), ("JWT_SECRET_KEY", jwt_key)):
        if (not isinstance(value, str) or len(value) < 32 or value != value.strip()
                or len(set(value)) < 12
                or value.casefold() in {"sample key", "any key works"}):
            raise RuntimeError(f"{name} must be a distinct, strong production signing key.")
    if flask_key == jwt_key:
        raise RuntimeError("FLASK_APP_KEY and JWT_SECRET_KEY must be distinct in production.")
    return flask_key, jwt_key


env = resolve_app_environment()
flask_signing_key, jwt_signing_key = resolve_signing_keys(env)
print(f"App env: {env}")


def should_force_https():
    explicit_force = os.getenv("FORCE_HTTPS")
    if explicit_force is not None:
        return parse_boolean_env("FORCE_HTTPS", default=False)

    is_local_or_dev = env != PRODUCTION_APP_ENV
    return not is_local_or_dev


def is_hashed_asset_path(path):
    filename = os.path.basename(path)
    if not filename or filename == "index.html":
        return False

    stem, _ = os.path.splitext(filename)
    segments = re.split(r"[._-]", stem)
    return any(
        hashed_asset_segment_pattern.fullmatch(segment)
        for segment in segments
        if segment
    )


def get_cache_control_for_path(path):
    if not path or path == "index.html":
        return "no-cache, max-age=0, must-revalidate"

    if is_hashed_asset_path(path):
        return "public, max-age=31536000, immutable"

    return "no-cache, max-age=0, must-revalidate"


# 2) Sesion requests con reintentos (para Prerender)
session = requests.Session()
retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[502, 503, 504])
session.mount("https://", HTTPAdapter(max_retries=retries))


# 3) Creacion de la app
app = Flask(__name__)
app.secret_key = flask_signing_key
app.request_class = PhotoUploadRequest
app.config["APP_ENV"] = env
app.logger.setLevel(logging.INFO)
app.url_map.strict_slashes = False


# 4) Content Security Policy
talisman_csp = {
    "default-src": ["'self'"],
    "script-src": [
        "'self'",
        "'nonce-1a12a484-04e3-48bb-9ab9-06bbefd67b71'",
        "*.redsys.es",
        "'sha256-nmdWpNZtfW/g70FiD8aVMrYnm6eHHzPr1+Bs1kHTXWA='",
        "'sha256-L/bgcJk7dMrzaGC8frU560Om/mGzl/NWZt9OsuF0fr8='",
        "'unsafe-inline'",
    ],
    "style-src": ["'self'", "'unsafe-inline'", "https://fonts.googleapis.com"],
    "font-src": ["'self'", "https://fonts.gstatic.com"],
    "img-src": ["'self'", "https://res.cloudinary.com"],
}
force_https = should_force_https()


@app.after_request
def protect_legacy_commerce_redirect_referrer(response):
    if (request.endpoint == "serve_spa" and request.method in {"GET", "HEAD"}
            and _normalized_public_path(request.path) in LEGACY_COMMERCE_REDIRECTS
            and response.status_code == 302):
        response.headers["Referrer-Policy"] = "no-referrer"
    return response


Talisman(app, content_security_policy=talisman_csp, force_https=force_https)


# 5) CORS
@app.after_request
def restrict_browser_origins(response):
    return apply_cors_policy(response, env)


# 6) Base de datos
app.config["SQLALCHEMY_DATABASE_URI"] = resolve_database_uri()
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 1800,
    "pool_size": 5,
    "max_overflow": 10,
}
app.config["VERIFACTU_ENABLED"] = parse_boolean_env("VERIFACTU_ENABLED", default=False)
app.config["VERIFACTU_SYSTEM_NAME"] = os.getenv("VERIFACTU_SYSTEM_NAME")
app.config["VERIFACTU_SYSTEM_VERSION"] = os.getenv("VERIFACTU_SYSTEM_VERSION")
app.config["VERIFACTU_SYSTEM_ID"] = os.getenv("VERIFACTU_SYSTEM_ID")
app.config["VERIFACTU_INSTALLATION_ID"] = os.getenv("VERIFACTU_INSTALLATION_ID")
app.config["VERIFACTU_PRODUCER_NAME"] = os.getenv("VERIFACTU_PRODUCER_NAME")
app.config["VERIFACTU_PRODUCER_TAX_ID"] = os.getenv("VERIFACTU_PRODUCER_TAX_ID")
Migrate(app, db, directory="src/migrations", compare_type=True)
db.init_app(app)


# 7) JWT
app.config["JWT_SECRET_KEY"] = jwt_signing_key
app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(hours=24)
configure_customer_cookie_auth(app, env)
jwt_manager = JWTManager(app)
register_credential_revocation(jwt_manager)


# 8) Mail
app.config["MAIL_SERVER"] = os.getenv("MAIL_SERVER", "smtp.example.com")
app.config["MAIL_PORT"] = int(os.getenv("MAIL_PORT", 587))
app.config["MAIL_USE_TLS"] = os.getenv("MAIL_USE_TLS", "True").lower() in ["true", "1", "t"]
app.config["MAIL_USE_SSL"] = os.getenv("MAIL_USE_SSL", "False").lower() in ["true", "1", "t"]
app.config["MAIL_USERNAME"] = os.getenv("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = os.getenv("MAIL_PASSWORD")
app.config["MAIL_DEFAULT_SENDER"] = os.getenv(
    "MAIL_DEFAULT_SENDER", app.config["MAIL_USERNAME"]
)
app.config["FRONTEND_URL"] = os.getenv("FRONTEND_URL", "http://localhost:3000")
app.config["CUSTOMER_PHOTOS_ENABLED"] = parse_boolean_env("CUSTOMER_PHOTOS_ENABLED", default=False)
app.config["CUSTOMER_PHOTOS_INCENTIVE_ENABLED"] = parse_boolean_env(
    "CUSTOMER_PHOTOS_INCENTIVE_ENABLED", default=False,
)
app.config["CUSTOMER_PHOTOS_INCENTIVE_TEST_MODE"] = parse_boolean_env(
    "CUSTOMER_PHOTOS_INCENTIVE_TEST_MODE", default=False,
)
app.config["CUSTOMER_PHOTOS_INCENTIVE_TEST_DB_HOST"] = os.getenv("CUSTOMER_PHOTOS_INCENTIVE_TEST_DB_HOST", "")
app.config["CUSTOMER_PHOTOS_INCENTIVE_TEST_EMAILS"] = os.getenv("CUSTOMER_PHOTOS_INCENTIVE_TEST_EMAILS", "")
app.config["CUSTOMER_PHOTOS_TOKEN_DAYS"] = int(os.getenv("CUSTOMER_PHOTOS_TOKEN_DAYS", "30"))
app.config["CUSTOMER_PHOTOS_TERMS_VERSION"] = PHOTO_LICENSE_VERSION
app.config["CUSTOMER_PHOTOS_TERMS_URL"] = os.getenv("CUSTOMER_PHOTOS_TERMS_URL", "")
app.config["CUSTOMER_PHOTOS_TERMS_TEXT"] = os.getenv("CUSTOMER_PHOTOS_TERMS_TEXT", "")
app.config["CUSTOMER_PHOTOS_CONSENT_TEXT"] = PHOTO_LICENSE_TEXT
app.config["SUPPLIER_DOCUMENT_STORAGE_PROVIDER"] = (
    os.getenv("SUPPLIER_DOCUMENT_STORAGE_PROVIDER") or ""
).strip().lower()
app.config["R2_BUCKET_NAME"] = (os.getenv("R2_BUCKET_NAME") or "").strip()
app.config["R2_ENDPOINT_URL"] = (os.getenv("R2_ENDPOINT_URL") or "").strip()
app.config["R2_ACCESS_KEY_ID"] = (os.getenv("R2_ACCESS_KEY_ID") or "").strip()
app.config["R2_SECRET_ACCESS_KEY"] = (os.getenv("R2_SECRET_ACCESS_KEY") or "").strip()
app.config["SUPPLIER_DOCUMENT_MAX_BYTES"] = 15 * 1024 * 1024
app.config["SUPPLIER_INVOICE_EXTRACTION_PROVIDER"] = (
    os.getenv("SUPPLIER_INVOICE_EXTRACTION_PROVIDER") or "fake"
).strip().lower()
app.config["AWS_TEXTRACT_REGION"] = (os.getenv("AWS_TEXTRACT_REGION") or "").strip()
app.config["AWS_TEXTRACT_ACCESS_KEY_ID"] = (os.getenv("AWS_TEXTRACT_ACCESS_KEY_ID") or "").strip()
app.config["AWS_TEXTRACT_SECRET_ACCESS_KEY"] = (os.getenv("AWS_TEXTRACT_SECRET_ACCESS_KEY") or "").strip()
app.config["AWS_TEXTRACT_CONNECT_TIMEOUT_SECONDS"] = os.getenv(
    "AWS_TEXTRACT_CONNECT_TIMEOUT_SECONDS", "5"
)
app.config["AWS_TEXTRACT_READ_TIMEOUT_SECONDS"] = os.getenv(
    "AWS_TEXTRACT_READ_TIMEOUT_SECONDS", "30"
)
app.config["OPENAI_API_KEY"] = (os.getenv("OPENAI_API_KEY") or "").strip()
app.config["OPENAI_SUPPLIER_INVOICE_MODEL"] = (
    os.getenv("OPENAI_SUPPLIER_INVOICE_MODEL") or "gpt-4.1-mini"
).strip()
app.config["OPENAI_SUPPLIER_INVOICE_TIMEOUT_SECONDS"] = os.getenv(
    "OPENAI_SUPPLIER_INVOICE_TIMEOUT_SECONDS", "45"
)
app.config["INVOICE_FOLDER"] = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "src",
    "assets",
    "invoices",
)
app.config["ENABLE_INVOICE_WORKFLOW_AFTER_CHECKOUT"] = parse_boolean_env(
    "ENABLE_INVOICE_WORKFLOW_AFTER_CHECKOUT",
    default=False,
)
mail.init_app(app)


# 9) Admin y comandos CLI
setup_admin(app)


@app.before_request
def protect_admin_writes():
    if not request.path.startswith("/admin/") or request.method in {"GET", "HEAD", "OPTIONS"}:
        return None
    if not _admin_credentials_valid(request.authorization or {}):
        return ("Login required", 401, {"WWW-Authenticate": 'Basic realm="Login Required"'})
    if not valid_admin_csrf_token(submitted_admin_csrf_token()):
        return ("Invalid or expired CSRF token", 400)
    return None
setup_commands(app)


# 10) Blueprints
app.register_blueprint(api, url_prefix="/api")
app.register_blueprint(email_bp, url_prefix="/api/email")
app.register_blueprint(customer_photo_bp, url_prefix="/api/customer-photos")
app.register_blueprint(auth_bp, url_prefix="/api/auth")
app.register_blueprint(api_invoice_preview, url_prefix="/api")
app.register_blueprint(budget_bp, url_prefix="/api")
app.register_blueprint(security_bp, url_prefix="/api")
app.register_blueprint(seo_bp)


@app.before_request
def handle_legacy_public_urls():
    if request.path == "/" and request.method in {"GET", "HEAD"} and current_app.config["APP_ENV"] == "development":
        response = redirect("/admin/", code=302)
        response.headers["Cache-Control"] = "no-store"
        return response

    if request.path in REDIRECT_MAP:
        destination = REDIRECT_MAP[request.path]
        if request.method in {"GET", "HEAD"}:
            return redirect_to_storefront(destination)
        return redirect(destination, code=301)

    if request.path in GONE_PATHS:
        return "Pagina obsoleta", 410

    if request.method in {"GET", "HEAD"} and request.endpoint == "serve_spa":
        normalized_path = _normalized_public_path(request.path)
        if normalized_path in LEGACY_COMMERCE_REDIRECTS:
            return redirect_legacy_commerce(normalized_path)
        if normalized_path == "/reset-password":
            response = redirect_to_storefront("/reset-password", code=302)
            response.headers["Cache-Control"] = "no-store"
            return response

        destination = NEXT_STOREFRONT_REDIRECTS.get(normalized_path)
        if destination is not None:
            return redirect_to_storefront(destination)


def redirect_to_storefront(path, *, code=301):
    query = request.query_string.decode("latin-1")
    destination = f"{STOREFRONT_URL}{path}"
    if query:
        destination = f"{destination}?{query}"
    return redirect(destination, code=code)


def _validated_commerce_frontend_origin():
    configured = str(current_app.config.get("FRONTEND_URL") or "").strip()
    try:
        parsed = urlsplit(configured)
        if (parsed.username or parsed.password or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or not parsed.hostname):
            return None
        if current_app.config["APP_ENV"] == PRODUCTION_APP_ENV:
            if parsed.scheme != "https" or parsed.netloc != "www.metalwolft.com":
                return None
        elif not (
            parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
            or parsed.scheme == "https" and parsed.hostname.endswith(".app.github.dev")
        ):
            return None
        _ = parsed.port
    except ValueError:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _safe_legacy_next_path(value):
    if not value or len(value) > 512 or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or any(ord(char) < 32 for char in value):
        return None
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return None
    path = LEGACY_COMMERCE_REDIRECTS.get(parsed.path, parsed.path)
    return f"{path}?{parsed.query}" if parsed.query else path


def redirect_legacy_commerce(path):
    frontend_origin = _validated_commerce_frontend_origin()
    if frontend_origin is None:
        response = jsonify({"message": "Frontend temporarily unavailable"})
        response.status_code = 503
        response.headers["Cache-Control"] = "no-store"
        return response

    parameters = []
    if path == "/login":
        next_path = _safe_legacy_next_path(request.args.get("next"))
        if next_path:
            parameters.append(("next", next_path))
        if request.args.get("password_changed") == "1":
            parameters.append(("password_changed", "1"))
    elif path == "/cart" and request.args.get("step") in {"review", "details", "payment"}:
        parameters.append(("step", request.args["step"]))
    elif path == "/thank-you":
        for key in ("checkout_token", "public_checkout_token", "payment_intent_id"):
            value = request.args.get(key, "")
            if value and len(value) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", value):
                parameters.append((key, value))

    destination = f"{frontend_origin}{LEGACY_COMMERCE_REDIRECTS[path]}"
    if parameters:
        destination = f"{destination}?{urlencode(parameters)}"
    response = redirect(destination, code=302)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


def redirect_verified_product(path):
    query = urlencode([
        (key, value)
        for key, value in request.args.items(multi=True)
        if key in PRODUCT_REDIRECT_QUERY_KEYS and len(value) <= 200
    ])
    destination = f"{STOREFRONT_URL}{path}"
    if query:
        destination = f"{destination}?{query}"
    response = redirect(destination, code=302)
    response.headers["Cache-Control"] = "no-store"
    return response


def _public_product_path_segments(path):
    segments = path.strip("/").split("/")
    if len(segments) != 2 or not all(segments):
        return None
    return tuple(segments)


def _normalized_public_path(path):
    normalized = path.strip("/")
    return f"/{normalized}" if normalized else "/"


def _legacy_spa_asset_exists(path):
    relative_path = path.lstrip("/")
    if not relative_path:
        return False

    candidate = os.path.abspath(os.path.join(static_file_dir, relative_path))
    try:
        is_inside_build = (
            os.path.commonpath((static_file_dir, candidate)) == static_file_dir
        )
    except ValueError:
        return False
    return is_inside_build and os.path.isfile(candidate)


@app.before_request
def classify_public_product_route():
    if request.method not in {"GET", "HEAD"} or request.endpoint != "serve_spa":
        return None

    segments = _public_product_path_segments(request.path)
    if segments is None:
        return None

    category_slug, product_slug = segments
    if (
        category_slug in NON_PRODUCT_PATH_PREFIXES
        or os.path.splitext(product_slug)[1]
    ):
        return None

    try:
        category, product = resolve_publicly_accessible_product_by_slugs(
            category_slug,
            product_slug,
        )
    except Exception:
        current_app.logger.exception(
            "Unable to resolve public product route %s/%s",
            category_slug,
            product_slug,
        )
        response = jsonify({"message": "Service temporarily unavailable"})
        response.status_code = 503
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    if category is None:
        return None

    if product is None:
        response = jsonify({"message": "Product not found"})
        response.status_code = 404
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        return response

    if (
        category_slug == "rejas-para-ventanas"
        and product_slug in NEXT_PRODUCT_REDIRECT_SLUGS
    ):
        return redirect_verified_product(f"/{category_slug}/{product_slug}")

    response = jsonify({"message": "Product not found"})
    response.status_code = 404
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@app.before_request
def classify_legacy_spa_route():
    if request.method not in {"GET", "HEAD"} or request.endpoint != "serve_spa":
        return None

    normalized_path = _normalized_public_path(request.path)
    if _legacy_spa_asset_exists(request.path):
        return None

    response = jsonify({"message": "Not found"})
    response.status_code = 404
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


# 11) Prerender.io para bots
BOT_USER_AGENTS = [
    "googlebot",
    "bingbot",
    "yandex",
    "baiduspider",
    "facebookexternalhit",
    "twitterbot",
    "rogerbot",
    "linkedinbot",
    "embedly",
    "quora link preview",
    "showyoubot",
    "outbrain",
    "pinterest",
    "vkShare",
    "W3C_Validator",
]
PRERENDER_SERVICE_URL = os.getenv(
    "PRERENDER_SERVICE_URL",
    "https://service.prerender.io/",
)
PRERENDER_TOKEN = os.getenv("PRERENDER_TOKEN")


@app.before_request
def prerender_io():
    excluded_paths = [
        "/sitemap.xml",
        "/robots.txt",
        "/favicon.ico",
        "/_debug_build_files",
    ]

    if request.path.startswith("/api/") or request.path.startswith("/static/"):
        return

    if request.path in excluded_paths:
        return

    ua = request.headers.get("User-Agent", "").lower()
    is_bot = any(bot in ua for bot in BOT_USER_AGENTS)
    current_app.logger.info(f"[Prerender] UA={ua!r} is_bot={is_bot} path={request.path}")

    if request.method == "GET" and is_bot:
        target = f"{PRERENDER_SERVICE_URL}https://www.metalwolft.com{request.path}"
        current_app.logger.info(f"[Prerender] Fetching snapshot from {target}")

        try:
            resp = session.get(
                target,
                headers={
                    "X-Prerender-Token": PRERENDER_TOKEN,
                    "User-Agent": ua,
                },
                timeout=10,
            )
            current_app.logger.info(f"[Prerender] Got status {resp.status_code}")
            return resp.content, resp.status_code, resp.headers.items()
        except Exception as e:
            current_app.logger.warning(f"[Prerender] ERROR fetching snapshot: {e}")
            return None


# 12) Manejo de errores
@app.errorhandler(APIException)
def handle_invalid_usage(error):
    return jsonify(error.to_dict()), error.status_code


# 13) Servir la SPA React
@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_spa(path):
    full_path = os.path.join(static_file_dir, path)
    if path and os.path.isfile(full_path):
        response = send_from_directory(static_file_dir, path)
        response.headers["Cache-Control"] = get_cache_control_for_path(path)
        return response

    response = send_from_directory(static_file_dir, "index.html")
    response.headers["Cache-Control"] = get_cache_control_for_path("index.html")
    return response


# 14) Debug build files
@app.route("/_debug_build_files", methods=["GET"])
def debug_build_files():
    files = []
    for root, dirs, filenames in os.walk(static_file_dir):
        for name in filenames:
            rel = os.path.relpath(os.path.join(root, name), static_file_dir)
            files.append(rel)
    return jsonify(sorted(files))


# 15) Endpoints auxiliares
@app.route("/sitemap.xml")
def serve_sitemap():
    return send_from_directory(
        os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "static"),
        "sitemap.xml",
        mimetype="application/xml",
    )


# 16) Lanzamiento local
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3001))
    app.run(host="0.0.0.0", port=port, debug=(env == "development"))
