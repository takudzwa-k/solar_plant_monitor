"""Tests for quiet inverter alarm detection and the `alarms` CLI command."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import cli
from app.alarms import (
    HEALTHY_RATIO,
    find_low_output_inverters,
    find_quiet_inverters,
    find_underperforming_inverters,
)
from app.db import TEST_DB_NAME
from app.ingest import ingest_readings
from app.validation import Reading

CHECK_TIME = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)


def test_fresh_inverter_is_not_quiet(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inverter_id = sample_site["inverter_id"]
    reading_ts = CHECK_TIME - timedelta(minutes=5)
    ingest_readings(
        db_conn,
        inverter_id,
        [Reading(ts=reading_ts, metric="ac_power_kw", value=12.0)],
        now=CHECK_TIME,
    )

    assert find_quiet_inverters(db_conn, at=CHECK_TIME) == []

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    assert capsys.readouterr().out.strip() == "No alarms"


def test_exactly_15_minutes_old_is_not_quiet(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inverter_id = sample_site["inverter_id"]
    reading_ts = CHECK_TIME - timedelta(minutes=15)
    ingest_readings(
        db_conn,
        inverter_id,
        [Reading(ts=reading_ts, metric="ac_power_kw", value=12.0)],
        now=CHECK_TIME,
    )

    assert find_quiet_inverters(db_conn, at=CHECK_TIME) == []

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    assert capsys.readouterr().out.strip() == "No alarms"


def test_older_than_15_minutes_is_quiet(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inverter_id = sample_site["inverter_id"]
    reading_ts = CHECK_TIME - timedelta(minutes=15, seconds=1)
    ingest_readings(
        db_conn,
        inverter_id,
        [Reading(ts=reading_ts, metric="ac_power_kw", value=12.0)],
        now=CHECK_TIME,
    )

    alarms = find_quiet_inverters(db_conn, at=CHECK_TIME)
    assert len(alarms) == 1
    assert alarms[0].device_id == inverter_id
    assert alarms[0].device_name == "Inverter 1"
    assert alarms[0].last_reading_ts == reading_ts

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "Inverter 1" in out
    assert "2026-12-15 11:44:59 CAT" in out
    assert "No alarms" not in out


def test_never_reported_inverter_is_quiet(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Weather 1 also has no readings, but only inverters trigger quiet inverter alarms.
    alarms = find_quiet_inverters(db_conn, at=CHECK_TIME)
    assert len(alarms) == 1
    assert alarms[0].device_id == sample_site["inverter_id"]
    assert alarms[0].device_name == "Inverter 1"
    assert alarms[0].last_reading_ts is None

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "Inverter 1" in out
    assert "never" in out
    assert "Weather 1" not in out


def test_cli_alarms_rejects_naive_at_timestamp(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["alarms", "--at", "2026-12-15T12:00:00"])
    assert exc_info.value.code == 2


def _add_second_inverter(db_conn: psycopg.Connection, site_id: int) -> int:
    """Insert a second 25 kW inverter on `site_id` and return its id."""
    with db_conn.transaction():
        with db_conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO devices (site_id, kind, name, rated_kw)
                VALUES (%s, 'inverter', 'Inverter 2', 25.0)
                RETURNING id
                """,
                (site_id,),
            )
            return cur.fetchone()[0]


def test_underperforming_normal_pair_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inv1 = sample_site["inverter_id"]
    inv2 = _add_second_inverter(db_conn, sample_site["site_id"])
    ts = CHECK_TIME - timedelta(minutes=5)

    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=20.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv2, [Reading(ts=ts, metric="ac_power_kw", value=19.0)], now=CHECK_TIME
    )

    assert find_underperforming_inverters(db_conn, at=CHECK_TIME) == []

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    assert capsys.readouterr().out.strip() == "No alarms"


def test_underperforming_one_at_50_percent_triggers_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inv1 = sample_site["inverter_id"]
    inv2 = _add_second_inverter(db_conn, sample_site["site_id"])
    ts = CHECK_TIME - timedelta(minutes=5)

    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=20.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv2, [Reading(ts=ts, metric="ac_power_kw", value=10.0)], now=CHECK_TIME
    )

    alarms = find_underperforming_inverters(db_conn, at=CHECK_TIME)
    assert len(alarms) == 1
    assert alarms[0].device_id == inv2
    assert alarms[0].device_name == "Inverter 2"
    assert alarms[0].power_kw == pytest.approx(10.0)
    assert alarms[0].peer_avg_kw == pytest.approx(20.0)

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "Underperforming Inverters" in out
    assert "Inverter 2" in out
    assert "10.00 kW" in out
    assert "20.00 kW" in out
    assert "50.0%" in out
    assert "No alarms" not in out


def test_underperforming_exactly_70_percent_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    inv2 = _add_second_inverter(db_conn, sample_site["site_id"])
    ts = CHECK_TIME - timedelta(minutes=5)

    # 6.3 is exactly 70% of 9.0 (also exercises binary float edge case 9.0 * 0.7).
    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=9.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv2, [Reading(ts=ts, metric="ac_power_kw", value=6.3)], now=CHECK_TIME
    )

    assert find_underperforming_inverters(db_conn, at=CHECK_TIME) == []


def test_underperforming_peers_below_5kw_at_night_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    inv2 = _add_second_inverter(db_conn, sample_site["site_id"])
    ts = CHECK_TIME - timedelta(minutes=5)

    # Even with Inverter 2 at 0 kW, peer average (4.0 kW) is below 5.0 kW.
    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=4.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv2, [Reading(ts=ts, metric="ac_power_kw", value=0.0)], now=CHECK_TIME
    )

    assert find_underperforming_inverters(db_conn, at=CHECK_TIME) == []


def test_underperforming_single_inverter_site_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=0.0)], now=CHECK_TIME
    )

    assert find_underperforming_inverters(db_conn, at=CHECK_TIME) == []


def test_low_output_healthy_inverter_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inv1 = sample_site["inverter_id"]
    weather_id = sample_site["weather_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    # 25 kW * (800 / 1000) * 0.95 = 19.0 kW (healthy simulated output).
    ingest_readings(
        db_conn, weather_id, [Reading(ts=ts, metric="irradiance_wm2", value=800.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn,
        inv1,
        [Reading(ts=ts, metric="ac_power_kw", value=25.0 * 0.8 * HEALTHY_RATIO)],
        now=CHECK_TIME,
    )

    assert find_low_output_inverters(db_conn, at=CHECK_TIME) == []

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    assert capsys.readouterr().out.strip() == "No alarms"


def test_low_output_both_inverters_at_half_power_both_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inv1 = sample_site["inverter_id"]
    inv2 = _add_second_inverter(db_conn, sample_site["site_id"])
    weather_id = sample_site["weather_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    # Expected healthy output for each 25 kW inverter at 800 W/m^2 is 19.0 kW.
    # Both produce half power (9.5 kW), so peer comparison misses it,
    # while low-output-vs-sunlight catches both.
    ingest_readings(
        db_conn, weather_id, [Reading(ts=ts, metric="irradiance_wm2", value=800.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=9.5)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv2, [Reading(ts=ts, metric="ac_power_kw", value=9.5)], now=CHECK_TIME
    )

    assert find_underperforming_inverters(db_conn, at=CHECK_TIME) == []

    alarms = find_low_output_inverters(db_conn, at=CHECK_TIME)
    assert len(alarms) == 2
    assert [a.device_name for a in alarms] == ["Inverter 1", "Inverter 2"]
    for alarm in alarms:
        assert alarm.power_kw == pytest.approx(9.5)
        assert alarm.expected_kw == pytest.approx(19.0)
        assert alarm.irradiance_wm2 == pytest.approx(800.0)

    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)
    assert cli.main(["alarms", "--at", CHECK_TIME.isoformat()]) == 0
    out = capsys.readouterr().out
    assert "Low Output vs Sunlight" in out
    assert "Inverter 1" in out
    assert "Inverter 2" in out
    assert "9.50 kW" in out
    assert "19.00 kW" in out
    assert "800.0 W/m2" in out
    assert "50.0%" in out
    assert "No alarms" not in out


def test_low_output_irradiance_below_200_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    weather_id = sample_site["weather_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    ingest_readings(
        db_conn, weather_id, [Reading(ts=ts, metric="irradiance_wm2", value=199.9)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=0.0)], now=CHECK_TIME
    )

    assert find_low_output_inverters(db_conn, at=CHECK_TIME) == []


def test_low_output_no_weather_reading_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=0.0)], now=CHECK_TIME
    )

    assert find_low_output_inverters(db_conn, at=CHECK_TIME) == []


def test_low_output_exactly_70_percent_no_alarm(
    db_conn: psycopg.Connection,
    sample_site: dict,
) -> None:
    inv1 = sample_site["inverter_id"]
    weather_id = sample_site["weather_id"]
    ts = CHECK_TIME - timedelta(minutes=5)

    # expected_kw = 25.0 * (800 / 1000) * 0.95 = 19.0 kW; 70% is 13.3 kW.
    ingest_readings(
        db_conn, weather_id, [Reading(ts=ts, metric="irradiance_wm2", value=800.0)], now=CHECK_TIME
    )
    ingest_readings(
        db_conn, inv1, [Reading(ts=ts, metric="ac_power_kw", value=13.3)], now=CHECK_TIME
    )

    assert find_low_output_inverters(db_conn, at=CHECK_TIME) == []
