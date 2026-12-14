"""Database connection, migration, and test database helpers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import psycopg
from dotenv import load_dotenv
from psycopg import sql

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"
TEST_DB_NAME = "solar_test"


def _load_env() -> None:
    """Load variables from the project's .env file without overriding existing env vars."""
    load_dotenv(PROJECT_ROOT / ".env", override=False)


def get_connection(
    dbname: Optional[str] = None,
    *,
    autocommit: bool = False,
) -> psycopg.Connection:
    """Open a PostgreSQL connection using credentials from .env / environment variables."""
    _load_env()

    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = int(os.environ.get("POSTGRES_PORT", "5433"))
    user = os.environ.get("POSTGRES_USER", "solar")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    target_db = dbname or os.environ.get("POSTGRES_DB", "solar")

    return psycopg.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        dbname=target_db,
        autocommit=autocommit,
        options="-c timezone=UTC",
    )


def apply_migrations(conn: psycopg.Connection) -> list[str]:
    """Apply all pending SQL migration files in sorted filename order.

    Returns the list of newly applied migration filenames.
    """
    applied_now: list[str] = []
    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            cur.execute("SELECT filename FROM schema_migrations")
            already_applied = {row[0] for row in cur.fetchall()}

            for path in migration_files:
                if path.name in already_applied:
                    continue
                sql_text = path.read_text(encoding="utf-8")
                cur.execute(sql_text)
                cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (path.name,),
                )
                applied_now.append(path.name)

    return applied_now


def reset_schema(conn: psycopg.Connection, *, allow_non_test: bool = False) -> None:
    """Drop and recreate the public schema, then apply all migrations.

    Safety guard: refuses to run unless the connected database name ends with '_test',
    or allow_non_test=True is explicitly passed (reserved for the interactive CLI seed).
    """
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            row = cur.fetchone()
            db_name = row[0] if row else ""

            if not db_name.endswith("_test") and not allow_non_test:
                raise RuntimeError(
                    f"Refusing to reset schema on non-test database '{db_name}'. "
                    "Database name must end with '_test' unless explicitly allowed."
                )

            cur.execute("DROP SCHEMA public CASCADE")
            cur.execute("CREATE SCHEMA public")

    apply_migrations(conn)


def ensure_test_database(dbname: str = TEST_DB_NAME) -> None:
    """Ensure the separate test database exists, creating it if needed."""
    if not dbname.endswith("_test"):
        raise ValueError(f"Test database name must end with '_test', got '{dbname}'.")

    with get_connection(dbname="postgres", autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (dbname,))
            exists = cur.fetchone() is not None
            if not exists:
                cur.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname))
                )
