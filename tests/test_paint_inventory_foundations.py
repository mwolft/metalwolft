"""Synthetic, isolated checks for paint inventory foundations."""

import importlib.util
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from flask import Flask
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from api.models import db, PaintColorLink, PaintMovement, PaintReference  # noqa: E402
from api.paint_inventory import paint_stock_liters, record_paint_movement  # noqa: E402
from api.admin import PaintReferenceAdminView, PaintColorLinkAdminView  # noqa: E402
from flask_admin.form import SecureForm


def reference(**overrides):
    values = dict(
        brand_range="Synthetic range", color_name="Synthetic grey", ral_code="RAL 7000",
        finish="satin", texture="smooth", paint_type="powder", category="esmalte",
        purchase_format_liters=Decimal("2.500"), minimum_stock_liters=Decimal("0.250"),
        is_active=True,
    )
    values.update(overrides)
    return PaintReference(**values)


class PaintInventoryModelTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def test_many_to_many_colors_and_decimal_stock(self):
        first, second = reference(), reference(color_name="Alternative")
        db.session.add_all((first, second))
        db.session.flush()
        db.session.add_all((
            PaintColorLink(reference_id=first.id, commercial_color_code="satinado_gris"),
            PaintColorLink(reference_id=first.id, commercial_color_code="satinado_negro"),
            PaintColorLink(reference_id=second.id, commercial_color_code="satinado_gris"),
        ))
        record_paint_movement(db.session, reference_id=first.id, movement_type="initial", quantity_liters="1.125", reason="Initial count")
        record_paint_movement(db.session, reference_id=first.id, movement_type="consumption", quantity_liters="-0.125", reason="Sample")
        db.session.commit()
        self.assertEqual(paint_stock_liters(db.session, first.id), Decimal("1.000"))
        self.assertEqual(len(first.color_links), 2)
        self.assertEqual(db.session.query(PaintColorLink).filter_by(commercial_color_code="satinado_gris").count(), 2)
        self.assertEqual(db.session.query(PaintMovement).count(), 2)

    def test_invalid_movements_and_negative_stock_do_not_write(self):
        item = reference()
        db.session.add(item)
        db.session.commit()
        for kind, quantity in (("initial", "0"), ("purchase", "-1"), ("loss", "1"), ("adjustment", "0.0001"), ("consumption", "-0.001"), ("purchase", 0.1), ("purchase", "1000000000")):
            with self.assertRaises(ValueError):
                record_paint_movement(db.session, reference_id=item.id, movement_type=kind, quantity_liters=quantity, reason="Invalid")
        self.assertEqual(db.session.query(PaintMovement).count(), 0)
        record_paint_movement(db.session, reference_id=item.id, movement_type="purchase", quantity_liters="0.500", reason="Purchase", acquisition_cost="12.30")
        with self.assertRaises(ValueError):
            record_paint_movement(db.session, reference_id=item.id, movement_type="adjustment", quantity_liters="-0.501", reason="Too much")
        self.assertEqual(paint_stock_liters(db.session, item.id), Decimal("0.500"))

    def test_movement_is_immutable_and_reference_cannot_be_deleted_with_history(self):
        item = reference()
        db.session.add(item)
        db.session.flush()
        movement = record_paint_movement(db.session, reference_id=item.id, movement_type="initial", quantity_liters="1.000", reason="Initial")
        db.session.commit()
        movement.reason = "Changed"
        with self.assertRaises(ValueError):
            db.session.commit()
        db.session.rollback()
        db.session.delete(movement)
        with self.assertRaises(ValueError):
            db.session.commit()
        db.session.rollback()
        db.session.delete(item)
        with self.assertRaises((ValueError, IntegrityError)):
            db.session.commit()
        db.session.rollback()

    def test_reference_constraints_and_unique_link(self):
        item = reference(minimum_stock_liters=Decimal("-1"))
        db.session.add(item)
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

        item = reference()
        db.session.add(item)
        db.session.flush()
        db.session.add_all((
            PaintColorLink(reference_id=item.id, commercial_color_code="satinado_gris"),
            PaintColorLink(reference_id=item.id, commercial_color_code="satinado_gris"),
        ))
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_admin_reference_deletion_is_disabled_and_colors_are_known(self):
        self.assertFalse(PaintReferenceAdminView.can_delete)
        self.assertTrue(issubclass(PaintReferenceAdminView.form_base_class, SecureForm))
        self.assertIn("satinado_gris", dict(PaintColorLinkAdminView.form_choices["commercial_color_code"]))


class PaintInventoryMigrationTest(unittest.TestCase):
    def test_additive_upgrade_and_reverse_on_local_database(self):
        path = ROOT / "src/migrations/versions/d8e9f0a1b2c3_paint_inventory_foundations.py"
        spec = importlib.util.spec_from_file_location("paint_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        next_path = ROOT / "src/migrations/versions/e9f0a1b2c3d4_paint_movement_idempotency.py"
        next_spec = importlib.util.spec_from_file_location("paint_idempotency_migration", next_path)
        next_migration = importlib.util.module_from_spec(next_spec)
        next_spec.loader.exec_module(next_migration)
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine(f"sqlite:///{Path(directory) / 'paint-test.db'}")
            with engine.begin() as connection:
                connection.execute(text("CREATE TABLE existing_orders_marker (id INTEGER PRIMARY KEY)"))
                connection.execute(text("INSERT INTO existing_orders_marker (id) VALUES (42)"))
                context = MigrationContext.configure(connection)
                operations = Operations(context)
                original_op = migration.op
                next_original_op = next_migration.op
                migration.op = operations
                next_migration.op = operations
                try:
                    migration.upgrade()
                    next_migration.upgrade()
                    self.assertTrue({"paint_references", "paint_color_links", "paint_movements"}.issubset(inspect(connection).get_table_names()))
                    self.assertIn("request_key", {column["name"] for column in inspect(connection).get_columns("paint_movements")})
                    self.assertEqual(connection.scalar(text("SELECT id FROM existing_orders_marker")), 42)
                    next_migration.downgrade()
                    migration.downgrade()
                    self.assertEqual(connection.scalar(text("SELECT id FROM existing_orders_marker")), 42)
                    self.assertFalse("paint_references" in inspect(connection).get_table_names())
                finally:
                    migration.op = original_op
                    next_migration.op = next_original_op
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
