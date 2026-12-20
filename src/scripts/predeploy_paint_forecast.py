"""Guard the one-time paint consumption migration in Render Pre-Deploy.

Run from Render's ``src`` root with ``python -m scripts.predeploy_paint_forecast``.
"""

import subprocess
import sys
from decimal import Decimal

from sqlalchemy import inspect, text

from scripts.predeploy_paint_inventory import PredeployError, current_revision, verify_target


BASE_REVISION = "e9f0a1b2c3d4"
TARGET_REVISION = "c7e8f901a2b3"
TABLE = "paint_consumption_config"
CHECKS = {"ck_paint_consumption_singleton", "ck_paint_consumption_rates_positive"}


def verify_integrity(engine, *, require_defaults=False):
    if current_revision(engine) != TARGET_REVISION:
        raise PredeployError("Paint consumption migration did not reach the expected revision")
    schema = inspect(engine)
    if not schema.has_table(TABLE):
        raise PredeployError("Paint consumption table is missing")
    columns = {column["name"]: column for column in schema.get_columns(TABLE)}
    if set(columns) != {"id", "enamel_liters_per_unit", "primer_liters_per_unit"}:
        raise PredeployError("Paint consumption columns differ from the approved schema")
    for name in ("enamel_liters_per_unit", "primer_liters_per_unit"):
        column = columns[name]
        if column["nullable"] or column["type"].precision != 8 or column["type"].scale != 3:
            raise PredeployError("Paint consumption precision or nullability is incorrect")
    if not CHECKS.issubset({item["name"] for item in schema.get_check_constraints(TABLE)}):
        raise PredeployError("Paint consumption constraints are missing")
    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT id, enamel_liters_per_unit, primer_liters_per_unit FROM paint_consumption_config"
        )).tuples().all()
    if len(rows) != 1 or rows[0][0] != 1 or rows[0][1] <= 0 or rows[0][2] <= 0:
        raise PredeployError("Paint consumption singleton or rates are invalid")
    if require_defaults and tuple(Decimal(str(value)) for value in rows[0][1:]) != (
        Decimal("0.600"), Decimal("0.600")
    ):
        raise PredeployError("Paint consumption initial rates differ from the approved defaults")
    print("Verified paint consumption schema and configuration", flush=True)


def upgrade_to_target():
    result = subprocess.run(
        [sys.executable, "-m", "flask", "--app", "app", "db", "upgrade", "-d", "migrations", TARGET_REVISION],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise PredeployError(f"Flask-Migrate failed (exit {result.returncode}); deployment blocked")
    print("Flask-Migrate upgrade completed", flush=True)


def run(engine, upgrade=upgrade_to_target):
    verify_target(engine)
    revision = current_revision(engine)
    print(f"Alembic revision before Pre-Deploy: {revision}", flush=True)
    if revision == BASE_REVISION:
        if inspect(engine).has_table(TABLE):
            raise PredeployError("Paint consumption table exists before its Alembic revision")
        upgrade()
        verify_target(engine)
        verify_integrity(engine, require_defaults=True)
    elif revision == TARGET_REVISION:
        verify_integrity(engine)
    else:
        raise PredeployError("Unexpected Alembic revision; refusing to run migrations")


def main():
    try:
        from app import app, db

        with app.app_context():
            run(db.engine)
    except Exception as error:
        if isinstance(error, PredeployError):
            print(f"Pre-Deploy blocked: {error}", file=sys.stderr)
        else:
            print(f"Pre-Deploy blocked by {type(error).__name__}; no credentials logged", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
