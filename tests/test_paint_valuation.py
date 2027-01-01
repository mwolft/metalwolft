"""Synthetic unit checks for the append-only paint valuation ledger."""

import sys
import importlib.util
import unittest
from decimal import Decimal
from pathlib import Path

from flask import Flask
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from api.models import db, PaintMovement, PaintReference, PaintValuationEntry  # noqa: E402
from api.paint_inventory import record_paint_movement, record_paint_purchase, paint_stock_liters  # noqa: E402
from api.paint_valuation import (  # noqa: E402
    accredit_estimate, container_valuation_cost, purchase_prices, record_stock_valuation, record_value_correction,
    valuation_balance,
)


class PaintValuationTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SQLALCHEMY_TRACK_MODIFICATIONS=False)
        db.init_app(self.app)
        self.context = self.app.app_context()
        self.context.push()
        db.create_all()
        reference = PaintReference(
            brand_range="Synthetic", color_name="Blue", finish="Satin", texture="Smooth",
            paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
            minimum_stock_liters=Decimal("0"), is_active=True,
        )
        db.session.add(reference)
        db.session.commit()
        self.reference_id = reference.id

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def movement(self, kind, amount, cost=None):
        return record_paint_movement(
            db.session, reference_id=self.reference_id, movement_type=kind,
            quantity_liters=amount, reason="Synthetic", acquisition_cost=cost,
        )

    def test_container_cost_decimal_and_half_up_rounding(self):
        self.assertEqual(
            container_valuation_cost("1.500", "0.750", "12.30"),
            (Decimal("16.400000"), Decimal("24.60")),
        )
        self.assertEqual(
            container_valuation_cost("1.000", "4.000", "0.10"),
            (Decimal("0.025000"), Decimal("0.03")),
        )
        for quantity, capacity, price in (("0", "1.000", "5.00"), ("1.000", "0", "5.00"),
                                          ("1.000", "1.000", "-1.00"), ("1.000", "1.000", "1.001"),
                                          ("0.001", "4.000", "0.01")):
            with self.assertRaises(ValueError):
                container_valuation_cost(quantity, capacity, price)

    def test_opening_does_not_add_liters_and_unknown_is_not_zero_cost(self):
        self.movement("initial", "10.000")
        record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="4.000",
                               total_cost="40.00", basis="accredited", reason="Documented invoice",
                               request_key="opening-evidence-test")
        db.session.commit()
        balance = valuation_balance(db.session, self.reference_id)
        self.assertEqual(paint_stock_liters(db.session, self.reference_id), Decimal("10.000"))
        self.assertEqual(balance["unknown_liters"], Decimal("6.000"))
        self.assertEqual(balance["known_value"], Decimal("40.000000"))
        self.assertFalse(balance["complete"])
        with self.assertRaises(ValueError):
            record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="7.000",
                                   total_cost="70.00", basis="estimated", reason="Too much",
                                   request_key="over-valuation-test")

    def test_weighted_average_and_proportional_consumption(self):
        self.movement("initial", "10.000")
        record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="5.000",
                               total_cost="50.00", basis="accredited", reason="Documented",
                               request_key="weighted-opening-test")
        record_paint_purchase(db.session, reference_id=self.reference_id, bottle_count="2", capacity_liters="2.500",
                              reason="Synthetic purchase", acquisition_cost="100.00", purchase_supplier="Supplier",
                              purchase_invoice_number="INV-1")
        self.assertEqual(valuation_balance(db.session, self.reference_id)["average_cost"], Decimal("15.000000"))
        outgoing = self.movement("consumption", "-3.000")
        db.session.commit()
        balance = valuation_balance(db.session, self.reference_id)
        entry = db.session.scalar(select(PaintValuationEntry).where(PaintValuationEntry.movement_id == outgoing.id))
        self.assertEqual((balance["stock"], balance["unknown_liters"]), (Decimal("12.000"), Decimal("4.000")))
        self.assertEqual((balance["accredited_liters"], balance["known_value"]), (Decimal("8.000"), Decimal("120.000000")))
        self.assertEqual(entry.accredited_value_delta, Decimal("-30.000000"))
        self.assertEqual(purchase_prices(db.session, self.reference_id)[-1][1], Decimal("20.000000"))

    def test_estimated_cost_loss_and_traceable_corrections(self):
        self.movement("initial", "2.000")
        record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="2.000",
                               total_cost="8.00", basis="estimated", reason="Supplier quotation",
                               request_key="estimated-opening-test")
        accredit_estimate(db.session, reference_id=self.reference_id, quantity_liters="1.000",
                          reason="Invoice received", request_key="accredit-estimate-test")
        record_value_correction(db.session, reference_id=self.reference_id, value_delta="1.00",
                                basis="accredited", reason="Invoice correction", request_key="cost-correction-test")
        loss = self.movement("loss", "-1.000")
        db.session.commit()
        entry = db.session.scalar(select(PaintValuationEntry).where(PaintValuationEntry.movement_id == loss.id))
        self.assertEqual(-entry.accredited_value_delta - entry.estimated_value_delta, Decimal("4.500000"))
        self.assertEqual(valuation_balance(db.session, self.reference_id)["known_value"], Decimal("4.500000"))
        self.assertEqual(db.session.query(PaintMovement).count(), 2)
        with self.assertRaises(ValueError):
            record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="0.001",
                                   total_cost="1.00", basis="estimated", reason="Duplicate",
                                   request_key="estimated-opening-test")

    def test_partial_loss_splits_accredited_estimated_and_unknown_liters(self):
        self.movement("initial", "10.000")
        record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="4.000",
                               total_cost="40.00", basis="accredited", reason="Invoice",
                               request_key="split-accredited-test")
        record_stock_valuation(db.session, reference_id=self.reference_id, quantity_liters="2.000",
                               total_cost="10.00", basis="estimated", reason="Quotation",
                               request_key="split-estimated-test")
        outgoing = self.movement("loss", "-5.000")
        db.session.commit()
        entry = db.session.scalar(select(PaintValuationEntry).where(PaintValuationEntry.movement_id == outgoing.id))
        self.assertEqual((entry.accredited_liters_delta, entry.estimated_liters_delta),
                         (Decimal("-2.000"), Decimal("-1.000")))
        balance = valuation_balance(db.session, self.reference_id)
        self.assertEqual((balance["stock"], balance["unknown_liters"], balance["known_value"]),
                         (Decimal("5.000"), Decimal("2.000"), Decimal("25.000000")))

    def test_failed_movement_and_valuation_are_atomic(self):
        self.movement("initial", "1.000")
        db.session.commit()
        with self.assertRaises(ValueError):
            self.movement("consumption", "-1.001")
        self.assertEqual(db.session.query(PaintValuationEntry).count(), 1)
        with self.assertRaises(ValueError):
            record_value_correction(db.session, reference_id=self.reference_id, value_delta="-1.00",
                                    basis="accredited", reason="No valued stock", request_key="invalid-correction-test")
        self.assertEqual(db.session.query(PaintValuationEntry).count(), 1)
        with self.assertRaises((ValueError, IntegrityError)):
            entry = db.session.scalar(select(PaintValuationEntry).where(PaintValuationEntry.reference_id == self.reference_id))
            entry.reason = "Changed"
            db.session.commit()
        db.session.rollback()


class PaintValuationMigrationTest(unittest.TestCase):
    def test_additive_migration_preserves_existing_rows_and_can_reverse_locally(self):
        path = Path(__file__).resolve().parents[1] / "src/migrations/versions/7f4e9a1c2b3d_paint_valuation.py"
        spec = importlib.util.spec_from_file_location("paint_valuation_migration_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        engine = create_engine("sqlite:///:memory:")
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE paint_references (id INTEGER PRIMARY KEY)"))
            connection.execute(text("CREATE TABLE paint_movements (id INTEGER PRIMARY KEY, reference_id INTEGER, quantity_liters NUMERIC(12,3), acquisition_cost NUMERIC(12,2))"))
            connection.execute(text("INSERT INTO paint_references (id) VALUES (1)"))
            connection.execute(text("INSERT INTO paint_movements (id, reference_id, quantity_liters, acquisition_cost) VALUES (1, 1, 2.000, 12.00)"))
            original = module.op
            module.op = Operations(MigrationContext.configure(connection))
            try:
                module.upgrade()
                self.assertIn("paint_valuation_entries", inspect(connection).get_table_names())
                self.assertEqual(connection.scalar(text("SELECT COUNT(*) FROM paint_valuation_entries")), 0)
                self.assertEqual(connection.scalar(text("SELECT acquisition_cost FROM paint_movements WHERE id=1")), 12)
                module.downgrade()
                self.assertNotIn("paint_valuation_entries", inspect(connection).get_table_names())
                self.assertEqual(connection.scalar(text("SELECT quantity_liters FROM paint_movements WHERE id=1")), 2)
            finally:
                module.op = original
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
