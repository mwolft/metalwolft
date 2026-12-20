"""Fail-closed checks for the one-time paint forecast Pre-Deploy."""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sqlalchemy import create_engine, inspect, text


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scripts import predeploy_paint_forecast as predeploy


class PredeployPaintForecastTests(unittest.TestCase):
    def test_base_revision_upgrades_only_after_target_and_schema_checks(self):
        engine = Mock()
        upgrade = Mock()
        with patch.object(predeploy, "verify_target") as target, patch.object(
            predeploy, "current_revision", return_value=predeploy.BASE_REVISION
        ), patch.object(predeploy, "inspect") as inspector, patch.object(
            predeploy, "verify_integrity"
        ) as integrity:
            inspector.return_value.has_table.return_value = False
            predeploy.run(engine, upgrade)
        self.assertEqual(target.call_count, 2)
        upgrade.assert_called_once_with()
        integrity.assert_called_once_with(engine, require_defaults=True)

    def test_applied_revision_is_idempotent(self):
        engine = Mock()
        upgrade = Mock()
        with patch.object(predeploy, "verify_target"), patch.object(
            predeploy, "current_revision", return_value=predeploy.TARGET_REVISION
        ), patch.object(predeploy, "verify_integrity") as integrity:
            predeploy.run(engine, upgrade)
        upgrade.assert_not_called()
        integrity.assert_called_once_with(engine)

    def test_unexpected_revision_or_existing_table_blocks_upgrade(self):
        engine = Mock()
        upgrade = Mock()
        with patch.object(predeploy, "verify_target"), patch.object(
            predeploy, "current_revision", return_value="unexpected"
        ):
            with self.assertRaises(predeploy.PredeployError):
                predeploy.run(engine, upgrade)
        with patch.object(predeploy, "verify_target"), patch.object(
            predeploy, "current_revision", return_value=predeploy.BASE_REVISION
        ), patch.object(predeploy, "inspect") as inspector:
            inspector.return_value.has_table.return_value = True
            with self.assertRaises(predeploy.PredeployError):
                predeploy.run(engine, upgrade)
        upgrade.assert_not_called()

    def test_wrong_destination_blocks_before_upgrade(self):
        engine = Mock()
        upgrade = Mock()
        with patch.object(predeploy, "verify_target", side_effect=predeploy.PredeployError("wrong target")):
            with self.assertRaises(predeploy.PredeployError):
                predeploy.run(engine, upgrade)
        upgrade.assert_not_called()

    def test_failed_migration_returns_nonzero_without_leaking_provider_output(self):
        with patch.object(predeploy.subprocess, "run") as process:
            process.return_value.returncode = 9
            with self.assertRaisesRegex(predeploy.PredeployError, "exit 9"):
                predeploy.upgrade_to_target()
        self.assertTrue(process.call_args.kwargs["capture_output"])
        self.assertEqual(process.call_args.args[0][-3:], ["-d", "migrations", predeploy.TARGET_REVISION])

    def test_integrity_reads_real_sqlalchemy_rows_and_constraints(self):
        engine = create_engine("sqlite://")
        with engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE paint_consumption_config (
                    id INTEGER PRIMARY KEY,
                    enamel_liters_per_unit NUMERIC(8,3) NOT NULL,
                    primer_liters_per_unit NUMERIC(8,3) NOT NULL,
                    CONSTRAINT ck_paint_consumption_singleton CHECK (id = 1),
                    CONSTRAINT ck_paint_consumption_rates_positive
                        CHECK (enamel_liters_per_unit > 0 AND primer_liters_per_unit > 0)
                )
            """))
            connection.execute(text(
                "INSERT INTO paint_consumption_config VALUES (1, 0.600, 0.600)"
            ))
        schema = inspect(engine)
        # SQLite's inspector conflates adjacent named CHECK clauses; PostgreSQL is covered separately.
        with patch.object(predeploy, "current_revision", return_value=predeploy.TARGET_REVISION), patch.object(
            predeploy, "inspect", return_value=schema
        ), patch.object(schema, "get_check_constraints", return_value=[
            {"name": name} for name in predeploy.CHECKS
        ]):
            predeploy.verify_integrity(engine, require_defaults=True)
            with engine.begin() as connection:
                connection.execute(text(
                    "UPDATE paint_consumption_config SET enamel_liters_per_unit = 0.750"
                ))
            predeploy.verify_integrity(engine)
            with self.assertRaises(predeploy.PredeployError):
                predeploy.verify_integrity(engine, require_defaults=True)
        engine.dispose()

    def test_main_fails_closed_when_app_unavailable(self):
        with patch.dict("sys.modules", {"app": None}):
            self.assertEqual(predeploy.main(), 1)


if __name__ == "__main__":
    unittest.main()
