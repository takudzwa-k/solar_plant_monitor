"""Database schema constraint tests."""

from __future__ import annotations

from datetime import datetime, timezone

import psycopg
import pytest


def test_bad_metric_name_rejected_by_db_constraint(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO readings (device_id, ts, metric, value)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        sample_site["inverter_id"],
                        datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc),
                        "unknown_metric",
                        10.0,
                    ),
                )


def test_negative_site_capacity_rejected(db_conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sites (name, capacity_kw)
                    VALUES ('Bad Site', -10.0)
                    """
                )


def test_zero_site_capacity_rejected(db_conn: psycopg.Connection) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sites (name, capacity_kw)
                    VALUES ('Zero Site', 0.0)
                    """
                )


def test_inverter_without_rated_kw_rejected(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO devices (site_id, kind, name, rated_kw)
                    VALUES (%s, 'inverter', 'Inverter Missing Rating', NULL)
                    """,
                    (sample_site["site_id"],),
                )


def test_inverter_with_non_positive_rated_kw_rejected(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO devices (site_id, kind, name, rated_kw)
                    VALUES (%s, 'inverter', 'Inverter Zero', 0.0)
                    """,
                    (sample_site["site_id"],),
                )


def test_weather_station_with_rated_kw_rejected(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO devices (site_id, kind, name, rated_kw)
                    VALUES (%s, 'weather_station', 'Weather Bad', 10.0)
                    """,
                    (sample_site["site_id"],),
                )


def test_duplicate_device_name_in_same_site_rejected(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db_conn.transaction():
            with db_conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO devices (site_id, kind, name, rated_kw)
                    VALUES (%s, 'inverter', 'Inverter 1', 25.0)
                    """,
                    (sample_site["site_id"],),
                )
