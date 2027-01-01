"""Opt-in PostgreSQL checks. Never falls back to DATABASE_URL."""

import importlib.util
import os
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from api.models import (  # noqa: E402
    PaintColorLink, PaintMovement, PaintReference, PaintValuationEntry,
    PaintWorkSession, PaintWorkSessionMovement,
)
from api.paint_inventory import paint_stock_liters, record_paint_movement, record_paint_purchase, record_paint_count  # noqa: E402
from api.paint_valuation import record_stock_valuation, valuation_balance  # noqa: E402


def migration(name):
    path = ROOT / "src/migrations/versions" / name
    spec = importlib.util.spec_from_file_location(name.removesuffix(".py"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def apply_migration(connection, module, action):
    original = module.op
    module.op = Operations(MigrationContext.configure(connection))
    try:
        getattr(module, action)()
    finally:
        module.op = original


@unittest.skipUnless(os.getenv("PAINT_TEST_DATABASE_URL"), "Set PAINT_TEST_DATABASE_URL explicitly for isolated PostgreSQL tests")
class PaintInventoryPostgresTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(os.environ["PAINT_TEST_DATABASE_URL"])
        if (url.get_backend_name() != "postgresql" or url.host not in {"db", "localhost", "127.0.0.1"}
                or url.database != "metalwolft_paint_test"):
            raise RuntimeError("Paint tests require the local metalwolft_paint_test database; Neon is forbidden.")
        cls.schema = f"paint_test_{uuid4().hex}"
        cls.manager = create_engine(url)
        with cls.manager.begin() as connection:
            if connection.scalar(text("SELECT current_database()")) != "metalwolft_paint_test":
                raise RuntimeError("Unexpected PostgreSQL database.")
            if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_settings WHERE name LIKE 'neon.%')")):
                raise RuntimeError("Neon settings detected; refusing paint tests.")
            connection.execute(text(f"CREATE SCHEMA {cls.schema}"))
        cls.engine = create_engine(url, connect_args={"options": f"-c search_path={cls.schema}"}, pool_size=4)
        cls.foundation = migration("d8e9f0a1b2c3_paint_inventory_foundations.py")
        cls.idempotency = migration("e9f0a1b2c3d4_paint_movement_idempotency.py")
        cls.consumption = migration("c7e8f901a2b3_paint_consumption_config.py")
        cls.work_sessions = migration("b2e4f6a8c0d2_paint_work_sessions.py")
        cls.valuation = migration("7f4e9a1c2b3d_paint_valuation.py")
        with cls.engine.begin() as connection:
            connection.execute(text("CREATE TABLE existing_marker (id integer primary key)"))
            connection.execute(text("INSERT INTO existing_marker (id) VALUES (42)"))
            connection.execute(text("CREATE TABLE order_details (id integer primary key)"))
            apply_migration(connection, cls.foundation, "upgrade")
            apply_migration(connection, cls.idempotency, "upgrade")
            apply_migration(connection, cls.consumption, "upgrade")
            apply_migration(connection, cls.work_sessions, "upgrade")
            apply_migration(connection, cls.valuation, "upgrade")

    @classmethod
    def tearDownClass(cls):
        try:
            with cls.engine.begin() as connection:
                apply_migration(connection, cls.valuation, "downgrade")
                apply_migration(connection, cls.work_sessions, "downgrade")
                apply_migration(connection, cls.consumption, "downgrade")
                apply_migration(connection, cls.idempotency, "downgrade")
                apply_migration(connection, cls.foundation, "downgrade")
                assert connection.scalar(text("SELECT id FROM existing_marker")) == 42
                assert "paint_references" not in inspect(connection).get_table_names()
                connection.execute(text("DROP TABLE order_details"))
        finally:
            cls.engine.dispose()
            with cls.manager.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {cls.schema} CASCADE"))
            cls.manager.dispose()

    def test_consumption_config_migration_defaults_and_constraints(self):
        with self.engine.begin() as connection:
            self.assertEqual(connection.scalar(text(
                "SELECT enamel_liters_per_unit FROM paint_consumption_config WHERE id = 1"
            )), Decimal("0.600"))
            self.assertEqual(connection.scalar(text(
                "SELECT primer_liters_per_unit FROM paint_consumption_config WHERE id = 1"
            )), Decimal("0.600"))
            self.assertIn("paint_consumption_config", inspect(connection).get_table_names())
        for statement in (
            "INSERT INTO paint_consumption_config VALUES (2, 0.600, 0.600)",
            "UPDATE paint_consumption_config SET primer_liters_per_unit = 0 WHERE id = 1",
        ):
            with self.assertRaises(IntegrityError), self.engine.begin() as connection:
                connection.execute(text(statement))

    def new_reference(self, initial="10.000"):
        with Session(self.engine) as session:
            item = PaintReference(
                brand_range="Synthetic", color_name="Grey", finish="Satin", texture="Smooth",
                paint_type="Powder", category="esmalte", purchase_format_liters=Decimal("2.500"),
                minimum_stock_liters=Decimal("0"), is_active=True,
            )
            session.add(item)
            session.flush()
            reference_id = item.id
            record_paint_movement(session, reference_id=reference_id, movement_type="initial", quantity_liters=initial, reason="Synthetic initial")
            session.commit()
        return reference_id

    def test_decimal_links_and_database_immutability(self):
        reference_id = self.new_reference("0.100")
        with Session(self.engine) as session:
            session.add(PaintColorLink(reference_id=reference_id, commercial_color_code="satinado_gris"))
            record_paint_purchase(session, reference_id=reference_id, bottle_count="2", capacity_liters="0.100", reason="Synthetic purchase", acquisition_cost="3.25")
            session.commit()
            self.assertEqual(paint_stock_liters(session, reference_id), Decimal("0.300"))
            self.assertEqual(session.scalar(select(PaintColorLink).where(PaintColorLink.reference_id == reference_id)).commercial_color_code, "satinado_gris")
            movement_id = session.scalar(select(PaintMovement.id).where(PaintMovement.reference_id == reference_id))
        for statement in (
            text("UPDATE paint_movements SET reason='changed' WHERE id=:id"),
            text("DELETE FROM paint_movements WHERE id=:id"),
        ):
            with self.assertRaises(DBAPIError):
                with self.engine.begin() as connection:
                    connection.execute(statement, {"id": movement_id})
        with self.assertRaises(DBAPIError):
            with self.engine.begin() as connection:
                connection.execute(text("INSERT INTO paint_movements (reference_id, movement_type, quantity_liters, reason) VALUES (:id, 'consumption', -0.301, 'Invalid')"), {"id": reference_id})

    def test_two_concurrent_consumptions_cannot_overdraw(self):
        reference_id = self.new_reference()
        barrier = threading.Barrier(2)

        def consume():
            with Session(self.engine) as session:
                barrier.wait(timeout=10)
                try:
                    record_paint_movement(session, reference_id=reference_id, movement_type="consumption", quantity_liters="-7.000", reason="Synthetic use")
                    session.commit()
                    return True
                except ValueError:
                    session.rollback()
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: consume(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        with Session(self.engine) as session:
            self.assertEqual(paint_stock_liters(session, reference_id), Decimal("3.000"))
            self.assertEqual(session.scalar(select(PaintMovement).where(PaintMovement.reference_id == reference_id).order_by(PaintMovement.id.desc())).movement_type, "consumption")

    def test_concurrent_purchase_and_consumption_keep_both_movements(self):
        reference_id = self.new_reference()
        barrier = threading.Barrier(2)

        def change(kind):
            with Session(self.engine) as session:
                barrier.wait(timeout=10)
                if kind == "purchase":
                    record_paint_purchase(session, reference_id=reference_id, bottle_count="2", capacity_liters="2.500", reason="Synthetic purchase")
                else:
                    record_paint_movement(session, reference_id=reference_id, movement_type="consumption", quantity_liters="-3.000", reason="Synthetic use")
                session.commit()

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(change, ("purchase", "consumption")))
        with Session(self.engine) as session:
            self.assertEqual(paint_stock_liters(session, reference_id), Decimal("12.000"))
            self.assertEqual(len(session.scalars(select(PaintMovement).where(PaintMovement.reference_id == reference_id)).all()), 3)

    def test_duplicate_purchase_key_concurrently_creates_one_movement(self):
        reference_id = self.new_reference()
        barrier = threading.Barrier(2)

        def purchase():
            with Session(self.engine) as session:
                barrier.wait(timeout=10)
                try:
                    record_paint_purchase(
                        session, reference_id=reference_id, bottle_count="2", capacity_liters="2.500",
                        reason="Synthetic purchase", request_key="synthetic-duplicate-purchase",
                    )
                    session.commit()
                    return True
                except IntegrityError:
                    session.rollback()
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: purchase(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        with Session(self.engine) as session:
            self.assertEqual(paint_stock_liters(session, reference_id), Decimal("15.000"))
            self.assertEqual(len(session.scalars(select(PaintMovement).where(PaintMovement.reference_id == reference_id)).all()), 2)

    def test_concurrent_count_observes_committed_purchase(self):
        reference_id = self.new_reference()
        purchase_recorded = threading.Event()
        release_purchase = threading.Event()
        count_started = threading.Event()

        def purchase():
            with Session(self.engine) as session:
                record_paint_purchase(session, reference_id=reference_id, bottle_count="2", capacity_liters="2.500", reason="Synthetic purchase")
                purchase_recorded.set()
                if not release_purchase.wait(timeout=10):
                    raise TimeoutError("Purchase release timed out")
                session.commit()

        def count():
            if not purchase_recorded.wait(timeout=10):
                raise TimeoutError("Purchase did not acquire the reference lock")
            with Session(self.engine) as session:
                count_started.set()
                movement = record_paint_count(session, reference_id=reference_id, observed_liters="8.000", reason="Synthetic count")
                session.commit()
                return movement.quantity_liters

        with ThreadPoolExecutor(max_workers=2) as pool:
            purchase_future = pool.submit(purchase)
            count_future = pool.submit(count)
            self.assertTrue(count_started.wait(timeout=10))
            release_purchase.set()
            purchase_future.result(timeout=10)
            self.assertEqual(count_future.result(timeout=10), Decimal("-7.000"))
        with Session(self.engine) as session:
            self.assertEqual(paint_stock_liters(session, reference_id), Decimal("8.000"))
            self.assertEqual(len(session.scalars(select(PaintMovement).where(PaintMovement.reference_id == reference_id)).all()), 3)

    def test_valuation_migration_and_immutable_entries(self):
        with self.engine.begin() as connection:
            self.assertIn("paint_valuation_entries", inspect(connection).get_table_names())
            self.assertIn("purchase_supplier", [column["name"] for column in inspect(connection).get_columns("paint_movements")])
        reference_id = self.new_reference("1.000")
        with Session(self.engine) as session:
            entry = record_stock_valuation(
                session, reference_id=reference_id, quantity_liters="1.000", total_cost="9.00",
                basis="accredited", reason="Synthetic documented opening", request_key="synthetic-postgres-opening",
            )
            session.commit()
            entry_id = entry.id
            self.assertEqual(valuation_balance(session, reference_id)["known_value"], Decimal("9.000000"))
        with self.assertRaises(DBAPIError):
            with self.engine.begin() as connection:
                connection.execute(text("UPDATE paint_valuation_entries SET reason='changed' WHERE id=:id"), {"id": entry_id})

    def test_concurrent_valued_consumption_is_serialized(self):
        reference_id = self.new_reference("10.000")
        with Session(self.engine) as session:
            record_stock_valuation(session, reference_id=reference_id, quantity_liters="10.000", total_cost="100.00",
                                   basis="accredited", reason="Synthetic opening", request_key=f"{reference_id}-valuation-opening")
            session.commit()
        barrier = threading.Barrier(2)

        def consume():
            with Session(self.engine) as session:
                barrier.wait(timeout=10)
                try:
                    record_paint_movement(session, reference_id=reference_id, movement_type="consumption",
                                          quantity_liters="-7.000", reason="Synthetic use")
                    session.commit()
                    return True
                except ValueError:
                    session.rollback()
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(lambda _: consume(), range(2))), [False, True])
        with Session(self.engine) as session:
            balance = valuation_balance(session, reference_id)
            self.assertEqual((balance["stock"], balance["known_value"]), (Decimal("3.000"), Decimal("30.000000")))
            self.assertEqual(session.scalar(select(func.count(PaintValuationEntry.id)).where(PaintValuationEntry.reference_id == reference_id)), 3)

    def test_concurrent_opening_cannot_value_same_unknown_stock_twice(self):
        reference_id = self.new_reference("1.000")
        barrier = threading.Barrier(2)

        def value(index):
            with Session(self.engine) as session:
                barrier.wait(timeout=10)
                try:
                    record_stock_valuation(
                        session, reference_id=reference_id, quantity_liters="1.000", total_cost="9.00",
                        basis="accredited", reason="Synthetic documented opening",
                        request_key=f"{reference_id}-concurrent-opening-{index}",
                    )
                    session.commit()
                    return True
                except ValueError:
                    session.rollback()
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(value, range(2))), [False, True])
        with Session(self.engine) as session:
            self.assertEqual(valuation_balance(session, reference_id)["unknown_liters"], Decimal("0.000"))
            self.assertEqual(valuation_balance(session, reference_id)["known_value"], Decimal("9.000000"))

    def test_paint_session_can_link_valued_movement_without_a_second_debit(self):
        reference_id = self.new_reference("2.000")
        with Session(self.engine) as session:
            record_stock_valuation(session, reference_id=reference_id, quantity_liters="2.000", total_cost="20.00",
                                   basis="accredited", reason="Documented", request_key=f"{reference_id}-session-opening")
            movement = record_paint_movement(session, reference_id=reference_id, movement_type="consumption",
                                             quantity_liters="-0.500", reason="Synthetic paint work")
            work = PaintWorkSession(treatment="enamel", kind="work", request_key=f"{reference_id}-session-key",
                                    actor="synthetic", note="Synthetic work")
            session.add(work)
            session.flush()
            session.add(PaintWorkSessionMovement(session_id=work.id, movement_id=movement.id))
            session.commit()
        with Session(self.engine) as session:
            self.assertEqual((paint_stock_liters(session, reference_id), valuation_balance(session, reference_id)["known_value"]),
                             (Decimal("1.500"), Decimal("15.000000")))
            self.assertEqual(session.scalar(select(func.count(PaintValuationEntry.id)).where(PaintValuationEntry.reference_id == reference_id)), 3)


if __name__ == "__main__":
    unittest.main()
