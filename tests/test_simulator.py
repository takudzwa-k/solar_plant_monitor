"""Tests for the deterministic solar plant simulator and fault injection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.simulator import DeviceSpec, Fault, simulate_readings

HARARE = ZoneInfo("Africa/Harare")


def _demo_devices() -> list[DeviceSpec]:
    return [
        DeviceSpec(id=1, name="Inverter 1", kind="inverter", rated_kw=25.0),
        DeviceSpec(id=2, name="Weather 1", kind="weather_station", rated_kw=None),
    ]


def test_same_seed_identical_and_different_seed_differs() -> None:
    devices = _demo_devices()
    start = datetime(2026, 12, 14, 0, 0, tzinfo=HARARE)
    end = datetime(2026, 12, 14, 23, 55, tzinfo=HARARE)

    run_a = simulate_readings(devices, start, end, seed=101)
    run_b = simulate_readings(devices, start, end, seed=101)
    run_c = simulate_readings(devices, start, end, seed=202)

    assert run_a == run_b
    assert run_a != run_c


def test_daily_solar_curve_night_zero_noon_peak_and_bounds() -> None:
    devices = _demo_devices()
    start = datetime(2026, 12, 14, 0, 0, tzinfo=HARARE)
    end = datetime(2026, 12, 14, 23, 55, tzinfo=HARARE)

    out = simulate_readings(devices, start, end, site_timezone="Africa/Harare", seed=42)

    inv_power = {
        r.ts.astimezone(HARARE): r.value
        for r in out[1]
        if r.metric == "ac_power_kw"
    }
    weather_irr = {
        r.ts.astimezone(HARARE): r.value
        for r in out[2]
        if r.metric == "irradiance_wm2"
    }

    # Check night hours (before 06:00 and after 18:00 local time) are 0.
    for local_ts, power in inv_power.items():
        assert 0.0 <= power <= 25.0
        if local_ts.hour < 6 or local_ts.hour > 18 or (local_ts.hour == 18 and local_ts.minute > 0):
            assert power == 0.0

    for local_ts, irr in weather_irr.items():
        assert 0.0 <= irr <= 1500.0
        if local_ts.hour < 6 or local_ts.hour > 18 or (local_ts.hour == 18 and local_ts.minute > 0):
            assert irr == 0.0

    # Peak power should occur near solar noon (between 11:00 and 13:00 local time).
    peak_ts = max(inv_power, key=inv_power.get)
    assert 11 <= peak_ts.hour <= 13
    assert inv_power[peak_ts] > 10.0


def test_offline_fault_leaves_gap_with_no_readings() -> None:
    devices = _demo_devices()
    start = datetime(2026, 12, 14, 8, 0, tzinfo=HARARE)
    end = datetime(2026, 12, 14, 15, 0, tzinfo=HARARE)
    fault_start = datetime(2026, 12, 14, 10, 0, tzinfo=HARARE)
    fault_end = datetime(2026, 12, 14, 12, 0, tzinfo=HARARE)

    fault = Fault(device="Inverter 1", start=fault_start, end=fault_end, kind="offline")
    out = simulate_readings(devices, start, end, seed=42, faults=[fault])

    inv_timestamps = {r.ts for r in out[1]}
    assert any(ts < fault_start.astimezone(timezone.utc) for ts in inv_timestamps)
    assert any(ts >= fault_end.astimezone(timezone.utc) for ts in inv_timestamps)
    assert not any(
        fault_start.astimezone(timezone.utc) <= ts < fault_end.astimezone(timezone.utc)
        for ts in inv_timestamps
    )

    # Weather station should still have readings during the inverter's outage.
    weather_in_gap = [
        r for r in out[2]
        if fault_start.astimezone(timezone.utc) <= r.ts < fault_end.astimezone(timezone.utc)
    ]
    assert len(weather_in_gap) > 0


def test_underperform_fault_halves_power() -> None:
    devices = _demo_devices()
    start = datetime(2026, 12, 14, 9, 0, tzinfo=HARARE)
    end = datetime(2026, 12, 14, 14, 0, tzinfo=HARARE)
    fault_start = datetime(2026, 12, 14, 11, 0, tzinfo=HARARE)
    fault_end = datetime(2026, 12, 14, 13, 0, tzinfo=HARARE)

    baseline = simulate_readings(devices, start, end, seed=42)
    faulted = simulate_readings(
        devices,
        start,
        end,
        seed=42,
        faults=[
            Fault(
                device="Inverter 1",
                start=fault_start,
                end=fault_end,
                kind="underperform",
                factor=0.5,
            )
        ],
    )

    base_power = {r.ts: r.value for r in baseline[1] if r.metric == "ac_power_kw"}
    fault_power = {r.ts: r.value for r in faulted[1] if r.metric == "ac_power_kw"}

    checked_fault_points = 0
    for ts, base_val in base_power.items():
        if fault_start.astimezone(timezone.utc) <= ts < fault_end.astimezone(timezone.utc):
            assert base_val > 0.0
            assert fault_power[ts] == pytest.approx(base_val * 0.5, abs=1e-3)
            checked_fault_points += 1
        else:
            assert fault_power[ts] == pytest.approx(base_val, abs=1e-4)

    assert checked_fault_points > 0
