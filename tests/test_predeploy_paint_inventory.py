"""Isolated checks for the production paint Pre-Deploy guard."""

import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock, Mock, patch

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


SCRIPT = Path(__file__).resolve().parents[1] / "src" / "scripts" / "predeploy_paint_inventory.py"
spec = importlib.util.spec_from_file_location("predeploy_paint_inventory", SCRIPT)
predeploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(predeploy)


class PredeployPaintInventoryTests(unittest.TestCase):
    def test_base_revision_upgrades_and_requires_empty_new_tables(self):
        upgrade = Mock()
        with patch.object(predeploy, "verify_target") as target, patch.object(
            predeploy, "current_revision", return_value=predeploy.BASE_REVISION
        ), patch.object(predeploy, "verify_unmigrated") as baseline, patch.object(
            predeploy, "verify_integrity"
        ) as integrity:
            predeploy.run(Mock(), upgrade)
        self.assertEqual(target.call_count, 2)
        baseline.assert_called_once()
        upgrade.assert_called_once()
        integrity.assert_called_once_with(target.call_args.args[0], require_empty=True)

    def test_target_revision_is_idempotent_and_preserves_real_inventory(self):
        upgrade = Mock()
        with patch.object(predeploy, "verify_target"), patch.object(
            predeploy, "current_revision", return_value=predeploy.TARGET_REVISION
        ), patch.object(predeploy, "verify_integrity") as integrity:
            predeploy.run(Mock(), upgrade)
        upgrade.assert_not_called()
        self.assertFalse(integrity.call_args.kwargs["require_empty"])

    def test_unexpected_revision_aborts_without_upgrade(self):
        upgrade = Mock()
        with patch.object(predeploy, "verify_target"), patch.object(
            predeploy, "current_revision", return_value="d8e9f0a1b2c3"
        ):
            with self.assertRaises(predeploy.PredeployError):
                predeploy.run(Mock(), upgrade)
        upgrade.assert_not_called()

    def test_wrong_flask_engine_target_aborts_before_connecting(self):
        engine = Mock()
        engine.url = make_url("postgresql://user:password@ep-other-pooler.c-2.eu-central-1.aws.neon.tech/neondb")
        with self.assertRaises(predeploy.PredeployError):
            predeploy.verify_target(engine)
        engine.connect.assert_not_called()

    def test_missing_database_name_aborts(self):
        engine = Mock()
        engine.url = make_url(
            "postgresql://user:password@ep-empty-feather-ag41wwpr-pooler.c-2.eu-central-1.aws.neon.tech/other"
        )
        with self.assertRaises(predeploy.PredeployError):
            predeploy.verify_target(engine)

    def test_partial_migration_aborts(self):
        with patch.object(predeploy, "inspect") as inspector:
            inspector.return_value.get_table_names.return_value = ["paint_references"]
            with self.assertRaises(predeploy.PredeployError):
                predeploy.verify_unmigrated(Mock())

    def test_failed_upgrade_has_nonzero_error_without_provider_output(self):
        with patch.object(predeploy.subprocess, "run") as process:
            process.return_value.returncode = 9
            with self.assertRaisesRegex(predeploy.PredeployError, "exit 9"):
                predeploy.upgrade_to_target()
        self.assertTrue(process.call_args.kwargs["capture_output"])
        self.assertEqual(
            process.call_args.args[0],
            [predeploy.sys.executable, "-m", "flask", "--app", "app", "db", "upgrade", "-d", "migrations", predeploy.TARGET_REVISION],
        )

    def test_integrity_checks_schema_triggers_and_empty_tables(self):
        engine = MagicMock()
        schema = Mock()
        schema.get_table_names.return_value = list(predeploy.PAINT_TABLES)
        schema.get_check_constraints.side_effect = lambda table: [
            {"name": name} for name in (
                ("ck_paint_reference_format_positive", "ck_paint_reference_minimum_nonnegative")
                if table == "paint_references" else
                ("ck_paint_movement_nonzero", "ck_paint_movement_direction", "ck_paint_movement_cost_nonnegative")
            )
        ]
        schema.get_indexes.side_effect = lambda table: [
            {"name": name, "unique": name == "uq_paint_movements_request_key"}
            for name in (
                ("ix_paint_color_links_code",) if table == "paint_color_links" else
                ("ix_paint_movements_reference_id", "uq_paint_movements_request_key")
            )
        ]
        schema.get_unique_constraints.return_value = [{"name": "uq_paint_color_link_reference_code"}]
        schema.get_foreign_keys.return_value = [
            {"constrained_columns": ["reference_id"], "referred_table": "paint_references"}
        ]

        connection = engine.connect.return_value.__enter__.return_value
        sqlite = create_engine("sqlite://")
        with sqlite.connect() as real_connection:
            enabled = ["O"]

            def query(statement, parameters=None):
                if "pg_trigger" in str(statement):
                    return real_connection.execute(text(
                        "SELECT 'paint_movements_nonnegative' AS tgname, :enabled AS tgenabled "
                        "UNION ALL SELECT 'paint_movements_immutable', 'O'"
                    ), {"enabled": enabled[0]})
                result = Mock()
                result.scalar_one.return_value = 0
                return result

            connection.execute.side_effect = query
            with patch.object(predeploy, "inspect", return_value=schema), patch.object(
                predeploy, "current_revision", return_value=predeploy.TARGET_REVISION
            ):
                predeploy.verify_integrity(engine, require_empty=True)
                enabled[0] = "D"
                with self.assertRaisesRegex(predeploy.PredeployError, "triggers"):
                    predeploy.verify_integrity(engine, require_empty=False)
        sqlite.dispose()

    def test_main_fails_closed_when_app_cannot_load(self):
        with patch.dict("sys.modules", {"app": None}):
            self.assertEqual(predeploy.main(), 1)


if __name__ == "__main__":
    unittest.main()
