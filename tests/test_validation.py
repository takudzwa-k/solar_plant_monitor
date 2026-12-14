"""Unit tests for telemetry reading validation rules."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from app.validation import validate_reading

FIXED_NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("metric", "value", "kind", "rated_kw", "expected_valid"),
    [
        # ac_power_kw: [0, rated_kw * 1.1] for rated_kw=25.0 -> [0, 27.5]
        ("ac_power_kw", 0.0, "inverter", 25.0, True),
        ("ac_power_kw", 27.5, "inverter", 25.0, True),
        ("ac_power_kw", -0.01, "inverter", 25.0, False),
        ("ac_power_kw", 27.51, "inverter", 25.0, False),
        # dc_voltage_v: [0, 1000]
        ("dc_voltage_v", 0.0, "inverter", 25.0, True),
        ("dc_voltage_v", 1000.0, "inverter", 25.0, True),
        ("dc_voltage_v", -0.01, "inverter", 25.0, False),
        ("dc_voltage_v", 1000.01, "inverter", 25.0, False),
        # temperature_c: [-20, 120]
        ("temperature_c", -20.0, "inverter", 25.0, True),
        ("temperature_c", 120.0, "inverter", 25.0, True),
        ("temperature_c", -20.01, "inverter", 25.0, False),
        ("temperature_c", 120.01, "inverter", 25.0, False),
        # irradiance_wm2: [0, 1500]
        ("irradiance_wm2", 0.0, "weather_station", None, True),
        ("irradiance_wm2", 1500.0, "weather_station", None, True),
        ("irradiance_wm2", -0.01, "weather_station", None, False),
        ("irradiance_wm2", 1500.01, "weather_station", None, False),
    ],
)
def test_range_boundaries(
    metric: str,
    value: float,
    kind: str,
    rated_kw: float | None,
    expected_valid: bool,
) -> None:
    result = validate_reading(
        metric,
        value,
        kind,
        ts=FIXED_NOW,
        rated_kw=rated_kw,
        now=FIXED_NOW,
    )
    assert result.is_valid is expected_valid
    if not expected_valid:
        assert result.reason


@pytest.mark.parametrize("bad_value", [math.nan, math.inf, -math.inf])
def test_non_finite_values_rejected(bad_value: float) -> None:
    result = validate_reading(
        "ac_power_kw",
        bad_value,
        "inverter",
        ts=FIXED_NOW,
        rated_kw=25.0,
        now=FIXED_NOW,
    )
    assert result.is_valid is False
    assert "finite" in (result.reason or "").lower()


@pytest.mark.parametrize(
    ("metric", "kind", "rated_kw"),
    [
        ("irradiance_wm2", "inverter", 25.0),
        ("ac_power_kw", "weather_station", None),
        ("dc_voltage_v", "weather_station", None),
        ("temperature_c", "weather_station", None),
    ],
)
def test_wrong_metric_for_device_kind_rejected(
    metric: str, kind: str, rated_kw: float | None
) -> None:
    result = validate_reading(
        metric,
        10.0,
        kind,
        ts=FIXED_NOW,
        rated_kw=rated_kw,
        now=FIXED_NOW,
    )
    assert result.is_valid is False
    assert "not valid for device kind" in (result.reason or "")


def test_naive_timestamp_rejected() -> None:
    naive_ts = datetime(2026, 12, 14, 12, 0)
    result = validate_reading(
        "ac_power_kw",
        10.0,
        "inverter",
        ts=naive_ts,
        rated_kw=25.0,
        now=FIXED_NOW,
    )
    assert result.is_valid is False
    assert "timezone" in (result.reason or "").lower()


def test_future_timestamp_10_minutes_rejected() -> None:
    future_ts = FIXED_NOW + timedelta(minutes=10)
    result = validate_reading(
        "ac_power_kw",
        10.0,
        "inverter",
        ts=future_ts,
        rated_kw=25.0,
        now=FIXED_NOW,
    )
    assert result.is_valid is False
    assert "future" in (result.reason or "").lower()


def test_future_timestamp_1_minute_accepted() -> None:
    near_future_ts = FIXED_NOW + timedelta(minutes=1)
    result = validate_reading(
        "ac_power_kw",
        10.0,
        "inverter",
        ts=near_future_ts,
        rated_kw=25.0,
        now=FIXED_NOW,
    )
    assert result.is_valid is True
    assert result.reason is None
