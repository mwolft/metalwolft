"""One-time, guarded paint inventory migration for Render Pre-Deploy.

Run from Render's ``src`` root directory. Never use ``db.create_all`` here.
"""

import subprocess
import sys

from sqlalchemy import inspect, text


BASE_REVISION = "0a5d5e1b2c3d"
TARGET_REVISION = "e9f0a1b2c3d4"
EXPECTED_HOST_ID = "ep-empty-feather-ag41wwpr-pooler"
EXPECTED_DATABASE = "neondb"
PAINT_TABLES = frozenset({"paint_references", "paint_color_links", "paint_movements"})


class PredeployError(RuntimeError):
    pass


def verify_target(engine):
    url = engine.url
    host = url.host or ""
    if not (
        url.drivername.startswith("postgresql")
        and host.split(".")[0] == EXPECTED_HOST_ID
        and host.endswith(".neon.tech")
        and url.database == EXPECTED_DATABASE
    ):
        raise PredeployError("Flask-SQLAlchemy is not connected to the approved Neon endpoint")
    with engine.connect() as connection:
        if connection.execute(text("SELECT current_database() ")).scalar_one() != EXPECTED_DATABASE:
            raise PredeployError("The connected PostgreSQL database is not the approved database")
    print("Verified production Flask-SQLAlchemy database target", flush=True)


def current_revision(engine):
    with engine.connect() as connection:
        revisions = connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    if len(revisions) != 1:
        raise PredeployError("Expected exactly one Alembic revision")
    return revisions[0]


def verify_unmigrated(engine):
    present = PAINT_TABLES.intersection(inspect(engine).get_table_names())
    if present:
        raise PredeployError("Paint tables exist before their Alembic revision")


def verify_integrity(engine, *, require_empty):
    if current_revision(engine) != TARGET_REVISION:
        raise PredeployError("Paint migrations did not reach the expected revision")
    schema = inspect(engine)
    if not PAINT_TABLES.issubset(schema.get_table_names()):
        raise PredeployError("Paint inventory tables are missing")

    checks = {
        item["name"]
        for table in ("paint_references", "paint_movements")
        for item in schema.get_check_constraints(table)
    }
    required_checks = {
        "ck_paint_reference_format_positive",
        "ck_paint_reference_minimum_nonnegative",
        "ck_paint_movement_nonzero",
        "ck_paint_movement_direction",
        "ck_paint_movement_cost_nonnegative",
    }
    if not required_checks.issubset(checks):
        raise PredeployError("Paint inventory check constraints are missing")

    indexes = {
        item["name"]: item
        for table in ("paint_color_links", "paint_movements")
        for item in schema.get_indexes(table)
    }
    if not {"ix_paint_color_links_code", "ix_paint_movements_reference_id"}.issubset(indexes):
        raise PredeployError("Paint inventory indexes are missing")
    if not indexes.get("uq_paint_movements_request_key", {}).get("unique"):
        raise PredeployError("Paint movement idempotency index is missing")
    if "uq_paint_color_link_reference_code" not in {
        item["name"] for item in schema.get_unique_constraints("paint_color_links")
    }:
        raise PredeployError("Paint color association uniqueness is missing")
    for table in ("paint_color_links", "paint_movements"):
        if not any(
            key["constrained_columns"] == ["reference_id"]
            and key["referred_table"] == "paint_references"
            for key in schema.get_foreign_keys(table)
        ):
            raise PredeployError(f"Paint reference foreign key is missing on {table}")

    with engine.connect() as connection:
        triggers = {row[0]: row[1] for row in connection.execute(text("""
            SELECT tgname, tgenabled FROM pg_trigger
            WHERE tgrelid = to_regclass('public.paint_movements') AND NOT tgisinternal
        """))}
        if not all(triggers.get(name) == "O" for name in (
            "paint_movements_nonnegative", "paint_movements_immutable"
        )):
            raise PredeployError("Required paint movement triggers are missing or disabled")
        if require_empty:
            for table in sorted(PAINT_TABLES):
                if connection.execute(text(f'SELECT count(*) FROM "{table}"')).scalar_one():
                    raise PredeployError("New paint inventory tables contain unexpected rows")

    print("Verified paint tables, constraints, indexes and triggers", flush=True)
    if require_empty:
        print("Verified new paint tables contain no demonstration data", flush=True)


def run(engine, upgrade):
    verify_target(engine)
    revision = current_revision(engine)
    print(f"Alembic revision before Pre-Deploy: {revision}", flush=True)
    if revision == BASE_REVISION:
        verify_unmigrated(engine)
        upgrade()
        verify_target(engine)
        verify_integrity(engine, require_empty=True)
    elif revision == TARGET_REVISION:
        verify_integrity(engine, require_empty=False)
    else:
        raise PredeployError("Unexpected Alembic revision; refusing to run migrations")


def upgrade_to_target():
    result = subprocess.run(
        [sys.executable, "-m", "flask", "--app", "app", "db", "-d", "migrations", "upgrade", TARGET_REVISION],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise PredeployError(f"Flask-Migrate failed (exit {result.returncode}); deployment blocked")
    print("Flask-Migrate upgrade completed", flush=True)


def main():
    try:
        from app import app, db

        with app.app_context():
            run(db.engine, upgrade_to_target)
    except Exception as error:
        if isinstance(error, PredeployError):
            print(f"Pre-Deploy blocked: {error}", file=sys.stderr)
        else:
            print(f"Pre-Deploy blocked by {type(error).__name__}; no credentials logged", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
