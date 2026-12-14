"""Pytest fixtures for testing against the separate solar_test database."""

from __future__ import annotations

import psycopg
import pytest

from app.db import TEST_DB_NAME, ensure_test_database, get_connection, reset_schema


@pytest.fixture(scope="session", autouse=True)
def _create_test_db() -> None:
    """Ensure the separate solar_test database exists before running tests."""
    ensure_test_database(TEST_DB_NAME)


@pytest.fixture()
def db_conn() -> psycopg.Connection:
    """Provide a connection to solar_test with a fresh schema for every test."""
    conn = get_connection(dbname=TEST_DB_NAME)
    try:
        reset_schema(conn)
        yield conn
    finally:
        conn.close()


@pytest.fixture()
def sample_site(db_conn: psycopg.Connection) -> dict:
    """Create a sample site with one inverter and one weather station."""
    with db_conn.transaction():
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sites (name, capacity_kw, timezone)
                VALUES ('Test Farm', 50.0, 'Africa/Harare')
                RETURNING id
                """
            )
            site_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO devices (site_id, kind, name, rated_kw)
                VALUES (%s, 'inverter', 'Inverter 1', 25.0)
                RETURNING id
                """,
                (site_id,),
            )
            inverter_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO devices (site_id, kind, name, rated_kw)
                VALUES (%s, 'weather_station', 'Weather 1', NULL)
                RETURNING id
                """,
                (site_id,),
            )
            weather_id = cur.fetchone()[0]

    return {
        "site_id": site_id,
        "inverter_id": inverter_id,
        "weather_id": weather_id,
    }
