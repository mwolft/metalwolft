"""Opt-in PostgreSQL migration check; never uses DATABASE_URL as a fallback."""

import importlib.util
import os
import unittest
from pathlib import Path
from urllib.parse import urlsplit

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


MIGRATION = Path(__file__).resolve().parents[1] / "src/migrations/versions/a8c4e6f102b3_paint_automatic_consumption.py"


class PaintAutoMigrationPostgresTest(unittest.TestCase):
    def test_upgrade_preserves_rows_and_marks_existing_sessions_unknown(self):
        url = os.environ.get("PAINT_AUTO_MIGRATION_TEST_DATABASE_URL")
        if not url:
            self.skipTest("Set an explicit isolated PostgreSQL migration test URL")
        target = urlsplit(url)
        if (target.scheme not in {"postgresql", "postgresql+psycopg2"}
                or target.hostname != "127.0.0.1" or target.port != 55433
                or target.path != "/paint_auto_migration_test"):
            raise RuntimeError("Refusing a non-isolated migration target")
        spec = importlib.util.spec_from_file_location("paint_auto_migration", MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.assertEqual(migration.down_revision, "7f4e9a1c2b3d")
        engine = sa.create_engine(url)
        old = sa.MetaData()
        sa.Table("orders", old, sa.Column("id", sa.Integer, primary_key=True))
        sa.Table("paint_references", old, sa.Column("id", sa.Integer, primary_key=True))
        sa.Table("paint_consumption_config", old, sa.Column("id", sa.Integer, primary_key=True),
                 sa.Column("enamel_liters_per_unit", sa.Numeric(8, 3), nullable=False),
                 sa.Column("primer_liters_per_unit", sa.Numeric(8, 3), nullable=False))
        sa.Table("paint_color_links", old, sa.Column("id", sa.Integer, primary_key=True),
                 sa.Column("reference_id", sa.Integer, nullable=False),
                 sa.Column("commercial_color_code", sa.String(50), nullable=False))
        sa.Table("paint_work_sessions", old, sa.Column("id", sa.Integer, primary_key=True),
                 sa.Column("treatment", sa.String(12), nullable=False),
                 sa.Column("kind", sa.String(12), nullable=False))
        try:
            old.create_all(engine)
            with engine.begin() as connection:
                connection.execute(sa.text("INSERT INTO orders (id) VALUES (1)"))
                connection.execute(sa.text("INSERT INTO paint_references (id) VALUES (1), (2)"))
                connection.execute(sa.text("INSERT INTO paint_consumption_config (id, enamel_liters_per_unit, primer_liters_per_unit) VALUES (1, 0.600, 0.600)"))
                connection.execute(sa.text("INSERT INTO paint_work_sessions (id, treatment, kind) VALUES (1, 'primer', 'work')"))
                context = MigrationContext.configure(connection)
                with Operations.context(context):
                    migration.upgrade()
                self.assertFalse(connection.scalar(sa.text("SELECT automatic_consumption_enabled FROM paint_consumption_config WHERE id = 1")))
                self.assertEqual(connection.execute(sa.text("SELECT source, liters_basis FROM paint_work_sessions WHERE id = 1")).one(),
                                 ("legacy", "unknown"))
                self.assertIn("paint_auto_consumption_issues", sa.inspect(connection).get_table_names())
                connection.execute(sa.text("INSERT INTO paint_color_links (id, reference_id, commercial_color_code, is_preferred) VALUES (1, 1, 'blanco', true)"))
                with self.assertRaises(sa.exc.IntegrityError):
                    with connection.begin_nested():
                        connection.execute(sa.text("INSERT INTO paint_color_links (id, reference_id, commercial_color_code, is_preferred) VALUES (2, 2, 'blanco', true)"))
                with Operations.context(context):
                    migration.downgrade()
                self.assertEqual(connection.scalar(sa.text("SELECT count(*) FROM paint_work_sessions")), 1)
        finally:
            old.drop_all(engine, checkfirst=True)
            engine.dispose()
