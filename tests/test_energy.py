"""Tests for trapezoid-rule energy calculation and gap handling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app.energy import energy_kwh
from app.ingest import ingest_readings
from app.validation import Reading

BASE_TS = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)


def test_constant_10kw_for_2_hours_equals_20_kwh(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    now = BASE_TS + timedelta(hours=3)
    # 5-minute intervals across 2 hours (25 points inclusive)
    readings = [
        Reading(ts=BASE_TS + timedelta(minutes=5 * i), metric="ac_power_kw", value=10.0)
        for i in range(25)
    ]
    ingest_readings(db_conn, inverter_id, readings, now=now)

    kwh = energy_kwh(db_conn, inverter_id, BASE_TS, BASE_TS + timedelta(hours=2))
    assert kwh == pytest.approx(20.0, rel=1e-6)


def test_one_hour_gap_in_middle_not_counted(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    now = BASE_TS + timedelta(hours=4)

    # 10 kW for 1 hour (08:00 -> 09:00 = 10 kWh),
    # then a 1-hour gap (09:00 -> 10:00 = 0 kWh, skipped),
    # then 10 kW for 1 hour (10:00 -> 11:00 = 10 kWh).
    readings = [
        Reading(ts=BASE_TS + timedelta(minutes=5 * i), metric="ac_power_kw", value=10.0)
        for i in range(13)  # 08:00 .. 09:00
    ] + [
        Reading(
            ts=BASE_TS + timedelta(hours=2, minutes=5 * i),
            metric="ac_power_kw",
            value=10.0,
        )
        for i in range(13)  # 10:00 .. 11:00
    ]
    ingest_readings(db_conn, inverter_id, readings, now=now)

    kwh = energy_kwh(db_conn, inverter_id, BASE_TS, BASE_TS + timedelta(hours=3))
    assert kwh == pytest.approx(20.0, rel=1e-6)


def test_empty_range_returns_zero(
    db_conn: psycopg.Connection, sample_site: dict
) -> None:
    inverter_id = sample_site["inverter_id"]
    kwh = energy_kwh(db_conn, inverter_id, BASE_TS, BASE_TS + timedelta(hours=2))
    assert kwh == 0.0
