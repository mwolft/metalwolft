import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from dotenv import dotenv_values

from scripts.start_backend import (
    BackendSetupError,
    collect_admin_credentials,
    ensure_local_schema,
    persist_local_environment,
    selected_database_url,
    verify_local_target,
    verify_remote_target,
)


LOCAL_ENV = {
    "CODESPACES": "true",
    "APP_ENV": "development",
    "LOCAL_DEV_DATABASE_URL": "postgresql://gitpod:postgres@db:5432/example",
}


class Cursor:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql):
        self.statements.append(sql)

    def fetchone(self):
        return next(self.rows)

    def fetchall(self):
        return next(self.rows)


class StartBackendTest(unittest.TestCase):
    def test_selected_database_url_respects_explicit_file_without_rebuild(self):
        self.assertEqual(selected_database_url({**LOCAL_ENV, "DATABASE_URL": LOCAL_ENV["LOCAL_DEV_DATABASE_URL"]},
                                               {"DATABASE_URL": "postgresql://dev@ep-development.neon.tech/neondb"}),
                         "postgresql://dev@ep-development.neon.tech/neondb")
        self.assertEqual(selected_database_url(LOCAL_ENV, {}), LOCAL_ENV["LOCAL_DEV_DATABASE_URL"])

    def test_existing_credentials_need_no_prompt(self):
        prompt = Mock(side_effect=AssertionError("prompt must not run"))
        self.assertEqual(collect_admin_credentials({"ADMIN_USER": "demo", "ADMIN_PW": "test"}, prompt=prompt), ("demo", "test"))

    def test_missing_credentials_prompt_once(self):
        prompt = Mock(side_effect=["demo", "test"])
        with unittest.mock.patch("scripts.start_backend.sys.stdin.isatty", return_value=True):
            self.assertEqual(collect_admin_credentials({}, prompt=prompt), ("demo", "test"))
        self.assertEqual(prompt.call_count, 2)

    def test_only_empty_database_is_initialized(self):
        bootstrap = Mock()
        self.assertEqual(ensure_local_schema(LOCAL_ENV, set(), [], "head", bootstrap=bootstrap), "initialized")
        bootstrap.assert_called_once()
        self.assertEqual(ensure_local_schema(LOCAL_ENV, {"orders", "alembic_version"}, ["head"], "head", bootstrap=bootstrap), "existing")
        with self.assertRaises(BackendSetupError):
            ensure_local_schema(LOCAL_ENV, {"alembic_version"}, [], "head", bootstrap=bootstrap)
        with self.assertRaises(BackendSetupError):
            ensure_local_schema(LOCAL_ENV, {"alembic_version"}, ["head"], "head", bootstrap=bootstrap)
        with self.assertRaises(BackendSetupError):
            ensure_local_schema(LOCAL_ENV, {"orders", "alembic_version"}, ["old"], "head", bootstrap=bootstrap)
        with self.assertRaises(BackendSetupError):
            ensure_local_schema(LOCAL_ENV, {"orders", "alembic_version"}, ["head"], "head", expected_tables={"orders", "products"}, bootstrap=bootstrap)
        bootstrap.assert_called_once()

    def test_rejects_non_local_target_before_connecting(self):
        connect = Mock()
        with self.assertRaises(BackendSetupError):
            verify_local_target({**LOCAL_ENV, "LOCAL_DEV_DATABASE_URL": "postgresql://user:pass@external.example/example"}, connect=connect)
        connect.assert_not_called()

    def test_effective_connection_identity_and_schema(self):
        connection = Mock()
        connection.cursor.return_value = Cursor([
            ("example", "gitpod", "172.20.0.2"),
            [("alembic_version",), ("orders",)],
            [("head",)],
        ])
        resolve = Mock(return_value=[(None, None, None, None, ("172.20.0.2", 5432))])
        self.assertEqual(verify_local_target(LOCAL_ENV, connect=Mock(return_value=connection), resolve=resolve), ({"alembic_version", "orders"}, ["head"]))
        connection.set_session.assert_called_once_with(readonly=True, autocommit=False)
        connection.close.assert_called_once()

    def test_mismatched_connection_is_rejected(self):
        connection = Mock()
        connection.cursor.return_value = Cursor([("production", "gitpod", "172.20.0.2")])
        resolve = Mock(return_value=[(None, None, None, None, ("172.20.0.2", 5432))])
        with self.assertRaises(BackendSetupError):
            verify_local_target(LOCAL_ENV, connect=Mock(return_value=connection), resolve=resolve)
        connection.close.assert_called_once()

    def test_local_database_authentication_failure_has_safe_diagnostic(self):
        resolve = Mock(return_value=[(None, None, None, None, ("172.20.0.2", 5432))])
        connect = Mock(side_effect=RuntimeError("password authentication failed for user"))
        with self.assertRaisesRegex(BackendSetupError, "Local PostgreSQL authentication failed"):
            verify_local_target(LOCAL_ENV, connect=connect, resolve=resolve)

    def test_local_credentials_and_database_persist_without_duplicates(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env.example").write_text("APP_ENV=development\n", encoding="utf-8")
            with patch("scripts.start_backend.ROOT", root):
                persist_local_environment("usuario", "clave de prueba")
                persist_local_environment("usuario", "clave de prueba")
            values = dotenv_values(root / ".env")
            self.assertEqual(values["APP_ENV"], "development")
            self.assertEqual(values["ADMIN_USER"], "usuario")
            self.assertEqual(values["ADMIN_PW"], "clave de prueba")
            self.assertNotIn("DATABASE_URL", values)
            self.assertNotIn("LOCAL_DEV_DATABASE_URL", values)
            self.assertEqual((root / ".env").read_text(encoding="utf-8").count("ADMIN_USER="), 1)

    def test_existing_database_selection_is_not_rewritten(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".env").write_text("DATABASE_URL=postgresql://dev@db:5432/example\n", encoding="utf-8")
            with patch("scripts.start_backend.ROOT", root):
                persist_local_environment("usuario", "clave de prueba")
            self.assertEqual(dotenv_values(root / ".env")["DATABASE_URL"], "postgresql://dev@db:5432/example")

    def test_remote_endpoint_must_be_independently_verified_before_connect(self):
        url = "postgresql://dev:secret@ep-development-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
        connect = Mock()
        with self.assertRaisesRegex(BackendSetupError, "Remote database blocked"):
            verify_remote_target(url, LOCAL_ENV, connect=connect)
        connect.assert_not_called()
        with self.assertRaisesRegex(BackendSetupError, "Remote database blocked"):
            verify_remote_target(url, {**LOCAL_ENV, "CODESPACES_VERIFIED_NEON_ENDPOINT_ID": "ep-other"}, connect=connect)
        connect.assert_not_called()

    def test_known_production_endpoint_is_accepted_read_only(self):
        url = "postgresql://dev:secret@ep-empty-feather-ag41wwpr-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
        connection = Mock()
        cursor = Cursor([
            ("neondb", "dev"),
            [("alembic_version",), ("orders",)],
            [("head",)],
        ])
        connection.cursor.return_value = cursor
        connect = Mock(return_value=connection)
        result = verify_remote_target(url, LOCAL_ENV, connect=connect)
        self.assertEqual(result, ({"alembic_version", "orders"}, ["head"], True))
        self.assertEqual(connect.call_args.kwargs["options"], "-c default_transaction_read_only=on")
        self.assertEqual(cursor.statements[:2], ["SET LOCAL statement_timeout = '5s'", "SET LOCAL lock_timeout = '1s'"])
        connection.set_session.assert_called_once_with(readonly=True, autocommit=False)
        connection.rollback.assert_called_once()

    def test_other_neon_endpoint_without_verification_is_rejected(self):
        url = "postgresql://dev:secret@ep-unknown-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
        connect = Mock()
        with self.assertRaises(BackendSetupError):
            verify_remote_target(url, LOCAL_ENV, connect=connect)
        connect.assert_not_called()

    def test_production_environment_marker_blocks_remote_connection(self):
        url = "postgresql://dev:secret@ep-development-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
        connect = Mock()
        environ = {**LOCAL_ENV, "CODESPACES_VERIFIED_NEON_ENDPOINT_ID": "ep-development", "FLASK_ENV": "production"}
        with self.assertRaises(BackendSetupError):
            verify_remote_target(url, environ, connect=connect)
        connect.assert_not_called()

    def test_verified_remote_is_only_inspected_read_only(self):
        url = "postgresql://dev:secret@ep-development-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"
        connection = Mock()
        connection.cursor.return_value = Cursor([
            ("neondb", "dev"),
            [("alembic_version",), ("orders",)],
            [("head",)],
        ])
        environ = {**LOCAL_ENV, "CODESPACES_VERIFIED_NEON_ENDPOINT_ID": "ep-development"}
        self.assertEqual(verify_remote_target(url, environ, connect=Mock(return_value=connection)), ({"alembic_version", "orders"}, ["head"], False))
        connection.set_session.assert_called_once_with(readonly=True, autocommit=False)
        connection.rollback.assert_called_once()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
