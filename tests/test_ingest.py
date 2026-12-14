"""Tests for transactional ingestion, deduplication, and rejected audit trail."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.ingest import ingest_readings
from app.validation import Reading

FIXED_NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


def test_valid_batch_inserted_and_resend_gives_all_duplicates(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    batch = [
        Reading(ts=FIXED_NOW - timedelta(minutes=10), metric="ac_power_kw", value=12.5),
        Reading(ts=FIXED_NOW - timedelta(minutes=10), metric="dc_voltage_v", value=605.0),
        Reading(ts=FIXED_NOW - timedelta(minutes=10), metric="temperature_c", value=35.0),
    ]

    first = ingest_readings(db_conn, inverter_id, batch, now=FIXED_NOW)
    assert first.inserted == 3
    assert first.duplicates == 0
    assert first.rejected == 0

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM readings")
        assert cur.fetchone()[0] == 3

    # Sending the exact same batch again must be safe and leave row count unchanged.
    second = ingest_readings(db_conn, inverter_id, batch, now=FIXED_NOW)
    assert second.inserted == 0
    assert second.duplicates == 3
    assert second.rejected == 0

    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM readings")
        assert cur.fetchone()[0] == 3


def test_mixed_batch_inserts_good_and_audits_bad(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    batch = [
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="ac_power_kw", value=15.0),
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="ac_power_kw", value=999.0),
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="dc_voltage_v", value=math.nan),
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="irradiance_wm2", value=500.0),
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="temperature_c", value=32.5),
    ]

    res = ingest_readings(db_conn, inverter_id, batch, now=FIXED_NOW)
    assert res.inserted == 2
    assert res.duplicates == 0
    assert res.rejected == 3

    with db_conn.cursor() as cur:
        cur.execute("SELECT metric, value FROM readings ORDER BY metric")
        assert cur.fetchall() == [("ac_power_kw", 15.0), ("temperature_c", 32.5)]

        cur.execute(
            "SELECT device_id, metric, reason FROM rejected_readings ORDER BY id"
        )
        rejected_rows = cur.fetchall()
        assert len(rejected_rows) == 3
        for dev_id, _metric, reason in rejected_rows:
            assert dev_id == inverter_id
            assert reason and len(reason) > 0


def test_unknown_device_raises(db_conn: psycopg.Connection) -> None:
    batch = [Reading(ts=FIXED_NOW, metric="ac_power_kw", value=10.0)]
    with pytest.raises(ValueError, match="Unknown device_id"):
        ingest_readings(db_conn, 999999, batch, now=FIXED_NOW)


def test_failing_insert_rolls_back_entire_batch(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    """A database failure mid-batch must roll back earlier rows in the same call."""
    inverter_id = sample_site["inverter_id"]

    # Create a trigger that aborts when inserting dc_voltage_v, simulating a mid-batch DB error.
    with db_conn.transaction():
        with db_conn.cursor() as cur:
            cur.execute(
                """
                CREATE OR REPLACE FUNCTION fail_on_voltage()
                RETURNS trigger AS $$
                BEGIN
                    IF NEW.metric = 'dc_voltage_v' THEN
                        RAISE EXCEPTION 'Simulated database failure';
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;

                CREATE TRIGGER trg_fail_on_voltage
                BEFORE INSERT ON readings
                FOR EACH ROW EXECUTE FUNCTION fail_on_voltage();
                """
            )

    batch = [
        # First row is valid and would succeed before the trigger fires.
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="ac_power_kw", value=12.0),
        # Second row is invalid and would write to rejected_readings before the trigger fires.
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="temperature_c", value=500.0),
        # Third row triggers the database exception.
        Reading(ts=FIXED_NOW - timedelta(minutes=5), metric="dc_voltage_v", value=600.0),
    ]

    with pytest.raises(psycopg.errors.RaiseException, match="Simulated database failure"):
        ingest_readings(db_conn, inverter_id, batch, now=FIXED_NOW)

    # Neither readings nor rejected_readings should contain partial data.
    with db_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM readings")
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT COUNT(*) FROM rejected_readings")
        assert cur.fetchone()[0] == 0


def test_same_key_same_value_counted_as_duplicate(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    ts = FIXED_NOW - timedelta(minutes=10)
    reading = [Reading(ts=ts, metric="ac_power_kw", value=14.25)]

    first = ingest_readings(db_conn, inverter_id, reading, now=FIXED_NOW)
    assert first.inserted == 1
    assert first.duplicates == 0
    assert first.rejected == 0

    second = ingest_readings(db_conn, inverter_id, reading, now=FIXED_NOW)
    assert second.inserted == 0
    assert second.duplicates == 1
    assert second.rejected == 0

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT value FROM readings WHERE device_id = %s AND ts = %s AND metric = 'ac_power_kw'",
            (inverter_id, ts),
        )
        assert cur.fetchall() == [(14.25,)]
        cur.execute("SELECT COUNT(*) FROM rejected_readings")
        assert cur.fetchone()[0] == 0


def test_same_key_different_value_keeps_original_and_audits_conflict_twice(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    ts = FIXED_NOW - timedelta(minutes=10)

    initial = ingest_readings(
        db_conn,
        inverter_id,
        [Reading(ts=ts, metric="ac_power_kw", value=14.25)],
        now=FIXED_NOW,
    )
    assert initial.inserted == 1
    assert initial.duplicates == 0
    assert initial.rejected == 0

    conflicting = [Reading(ts=ts, metric="ac_power_kw", value=18.75)]

    # First conflicting send: keep original 14.25, record 18.75 as rejected.
    first_conflict = ingest_readings(db_conn, inverter_id, conflicting, now=FIXED_NOW)
    assert first_conflict.inserted == 0
    assert first_conflict.duplicates == 0
    assert first_conflict.rejected == 1

    # Second identical conflicting send: still conflicts with original 14.25, recorded again.
    second_conflict = ingest_readings(db_conn, inverter_id, conflicting, now=FIXED_NOW)
    assert second_conflict.inserted == 0
    assert second_conflict.duplicates == 0
    assert second_conflict.rejected == 1

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT value FROM readings WHERE device_id = %s AND ts = %s AND metric = 'ac_power_kw'",
            (inverter_id, ts),
        )
        assert cur.fetchall() == [(14.25,)]

        cur.execute(
            """
            SELECT device_id, ts, metric, value, reason
            FROM rejected_readings
            ORDER BY id
            """
        )
        rejected_rows = cur.fetchall()
        assert rejected_rows == [
            (inverter_id, ts, "ac_power_kw", 18.75, "conflicts with stored value"),
            (inverter_id, ts, "ac_power_kw", 18.75, "conflicts with stored value"),
        ]
