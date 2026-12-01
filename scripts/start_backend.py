"""Start Flask normally; in the devcontainer, prepare only its isolated local DB."""

import getpass
import ipaddress
import os
import runpy
import shutil
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


class BackendSetupError(RuntimeError):
    pass


def collect_admin_credentials(environ, *, prompt=getpass.getpass):
    username = environ.get("ADMIN_USER", "").strip()
    password = environ.get("ADMIN_PW", "")
    if not username or not password:
        if not sys.stdin.isatty():
            raise BackendSetupError("Admin credentials are missing; start from an interactive Codespaces terminal.")
        print("First local start: enter your existing admin credentials. They stay in the ignored local .env file.")
        username = username or prompt("Admin user: ").strip()
        password = password or prompt("Admin password: ")
    if not username or not password:
        raise BackendSetupError("Admin credentials cannot be empty.")
    return username, password


def verify_local_target(environ, *, connect=None, resolve=None):
    from scripts.bootstrap_dev_database import BootstrapSafetyError, validate_database_url

    if environ.get("APP_ENV") != "development":
        raise BackendSetupError("The local devcontainer must run with APP_ENV=development.")
    url = environ.get("LOCAL_DEV_DATABASE_URL", "")
    if not url:
        raise BackendSetupError("LOCAL_DEV_DATABASE_URL is missing from the app container.")
    try:
        target = validate_database_url(url, environ)
    except BootstrapSafetyError as exc:
        raise BackendSetupError("The configured database is not the isolated local development target.") from exc
    if target.host != "db" or target.port != 5432:
        raise BackendSetupError("Expected the local Docker Compose PostgreSQL service on db:5432.")
    parsed = urlparse(url)
    if not parsed.username:
        raise BackendSetupError("Local development database user is missing.")
    resolver = resolve or socket.getaddrinfo
    addresses = {row[4][0] for row in resolver("db", 5432)}
    if not addresses or not all(ipaddress.ip_address(address).is_private for address in addresses):
        raise BackendSetupError("The Docker Compose database address is not private.")

    if connect is None:
        import psycopg2
        connect = psycopg2.connect
    try:
        connection = connect(url, connect_timeout=3, options="-c statement_timeout=5000")
    except Exception as exc:
        detail = str(exc).lower()
        if "password authentication failed" in detail:
            raise BackendSetupError("Local PostgreSQL authentication failed; check the devcontainer database credentials without changing data.") from exc
        raise BackendSetupError("Cannot connect to the local Docker Compose PostgreSQL service.") from exc
    try:
        connection.set_session(readonly=True, autocommit=False)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, host(inet_server_addr())")
            database, user, server_address = cursor.fetchone()
            if database != target.database or user != parsed.username or server_address not in addresses:
                raise BackendSetupError("Effective PostgreSQL destination differs from the local Compose service.")
            cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")
            tables = {row[0] for row in cursor.fetchall()}
            revisions = []
            if "alembic_version" in tables:
                cursor.execute("SELECT version_num FROM alembic_version")
                revisions = [row[0] for row in cursor.fetchall()]
        connection.rollback()
    finally:
        connection.close()
    return tables, revisions


def repository_head():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(ROOT / "src" / "migrations"))
    try:
        head = ScriptDirectory.from_config(config).get_current_head()
    except Exception as exc:
        raise BackendSetupError("Alembic has multiple or invalid heads; no automatic setup attempted.") from exc
    if not head:
        raise BackendSetupError("Alembic has no head revision.")
    return head


def ensure_local_schema(environ, tables, revisions, head, *, expected_tables=None, bootstrap=None):
    if not tables:
        print("Local database is empty; initializing the current development schema.")
        if bootstrap is None:
            from scripts.bootstrap_dev_database import bootstrap_dev_database
            bootstrap = bootstrap_dev_database
        bootstrap(confirm=True, environ=environ)
        return "initialized"
    if revisions != [head]:
        raise BackendSetupError("Local schema is partial or at another Alembic revision; refusing automatic repair.")
    missing = (set(expected_tables) if expected_tables is not None else {"orders"}) - tables
    if missing:
        raise BackendSetupError("Local schema is marked current but required tables are absent; refusing automatic repair.")
    return "existing"


def persist_local_environment(url, username, password):
    from dotenv import set_key

    env_file = ROOT / ".env"
    if not env_file.exists():
        shutil.copyfile(ROOT / ".env.example", env_file)
    os.chmod(env_file, 0o600)
    for key, value in (("DATABASE_URL", url), ("LOCAL_DEV_DATABASE_URL", url),
                       ("APP_ENV", "development"),
                       ("ADMIN_USER", username), ("ADMIN_PW", password)):
        set_key(str(env_file), key, value, quote_mode="always")
    os.chmod(env_file, 0o600)


def prepare_codespaces():
    tables, revisions = verify_local_target(os.environ)
    username, password = collect_admin_credentials(os.environ)
    url = os.environ["LOCAL_DEV_DATABASE_URL"]
    os.environ["DATABASE_URL"] = url
    os.environ["ADMIN_USER"] = username
    os.environ["ADMIN_PW"] = password
    persist_local_environment(url, username, password)
    head = repository_head()
    from api.models import db
    expected_tables = set(db.metadata.tables)
    result = ensure_local_schema(os.environ, tables, revisions, head, expected_tables=expected_tables)
    if result == "initialized":
        checked_tables, checked_revisions = verify_local_target(os.environ)
        if checked_revisions != [head] or not expected_tables.issubset(checked_tables):
            raise BackendSetupError("Local schema initialization could not be verified.")
    print("Local PostgreSQL, Alembic and admin credentials verified. Starting Flask.")


def main():
    os.chdir(ROOT)
    if os.getenv("CODESPACES") and not os.getenv("LOCAL_DEV_DATABASE_URL"):
        raise SystemExit("BLOCKED: Codespaces requires an explicit local database target before startup.")
    if os.getenv("LOCAL_DEV_DATABASE_URL"):
        try:
            prepare_codespaces()
        except Exception as exc:
            if isinstance(exc, BackendSetupError):
                message = str(exc)
            else:
                message = "Codespaces preflight failed; no server started. Check the local database service."
            raise SystemExit(f"BLOCKED: {message}") from None
    runpy.run_path(str(ROOT / "src" / "app.py"), run_name="__main__")


if __name__ == "__main__":
    main()
