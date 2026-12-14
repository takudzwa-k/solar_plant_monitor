"""Tests for CLI commands (seed, simulate, status) against solar_test."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app import cli
from app.db import TEST_DB_NAME


def test_cli_simulate_and_status_and_idempotency(
    db_conn, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Point CLI database connections at the isolated test database.
    monkeypatch.setenv("POSTGRES_DB", TEST_DB_NAME)

    # Seed the demo site via the CLI seed command (answering "yes").
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    assert cli.cmd_seed() == 0
    seed_out = capsys.readouterr().out
    assert "Demo Solar Farm" in seed_out

    # Status before simulation should show "no data" for all three devices.
    fixed_now = datetime(2026, 12, 14, 12, 30, tzinfo=timezone.utc)
    assert cli.cmd_status(now=fixed_now) == 0
    empty_status = capsys.readouterr().out
    assert "Inverter 1" in empty_status
    assert "Inverter 2" in empty_status
    assert "Weather 1" in empty_status
    assert "no data" in empty_status

    # First simulate run should insert readings.
    assert cli.cmd_simulate(days=1, seed=42, now=fixed_now) == 0
    sim1_out = capsys.readouterr().out
    assert "inserted=" in sim1_out
    assert "inserted=0" not in sim1_out
    assert "rejected=0" in sim1_out

    # Second simulate run with the same seed must insert 0 and count all as duplicates.
    assert cli.cmd_simulate(days=1, seed=42, now=fixed_now) == 0
    sim2_out = capsys.readouterr().out
    assert "inserted=0" in sim2_out
    assert "rejected=0" in sim2_out

    # Status after simulation should show all three devices with real values.
    assert cli.cmd_status(now=fixed_now) == 0
    status_out = capsys.readouterr().out
    assert "Inverter 1" in status_out
    assert "Inverter 2" in status_out
    assert "Weather 1" in status_out
    assert "kW" in status_out
    assert "kWh" in status_out
    assert "W/m2" in status_out
    assert "no data" not in status_out
