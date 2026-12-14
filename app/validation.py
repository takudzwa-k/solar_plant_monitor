"""Validation rules for incoming solar plant telemetry readings."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

INVERTER_METRICS = frozenset({"ac_power_kw", "dc_voltage_v", "temperature_c"})
WEATHER_METRICS = frozenset({"irradiance_wm2"})
ALLOWED_METRICS = INVERTER_METRICS | WEATHER_METRICS

MAX_FUTURE_SKEW = timedelta(minutes=5)


@dataclass(frozen=True)
class Reading:
    """A single telemetry reading for a device."""

    ts: datetime
    metric: str
    value: float


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating one reading."""

    is_valid: bool
    reason: Optional[str] = None


def validate_reading(
    metric: Any,
    value: Any,
    device_kind: str,
    *,
    ts: Any,
    rated_kw: Optional[float] = None,
    now: Optional[datetime] = None,
) -> ValidationResult:
    """Validate one reading against metric, device kind, range, and timestamp rules."""
    # 1. Timestamp must be a timezone-aware datetime and not too far in the future.
    if not isinstance(ts, datetime):
        return ValidationResult(False, "Timestamp must be a datetime object")
    if ts.tzinfo is None or ts.utcoffset() is None:
        return ValidationResult(False, "Timestamp must include a timezone")

    reference_now = now if now is not None else datetime.now(timezone.utc)
    if reference_now.tzinfo is None or reference_now.utcoffset() is None:
        raise ValueError("Clock parameter 'now' must include a timezone")

    ts_utc = ts.astimezone(timezone.utc)
    now_utc = reference_now.astimezone(timezone.utc)
    if ts_utc > now_utc + MAX_FUTURE_SKEW:
        return ValidationResult(
            False, "Timestamp is more than 5 minutes in the future"
        )

    # 2. Metric must be known and valid for this device kind.
    if not isinstance(metric, str) or metric not in ALLOWED_METRICS:
        return ValidationResult(False, f"Unknown metric: {metric!r}")

    if device_kind == "inverter":
        if metric not in INVERTER_METRICS:
            return ValidationResult(
                False, f"Metric '{metric}' is not valid for device kind 'inverter'"
            )
    elif device_kind == "weather_station":
        if metric not in WEATHER_METRICS:
            return ValidationResult(
                False,
                f"Metric '{metric}' is not valid for device kind 'weather_station'",
            )
    else:
        return ValidationResult(False, f"Unknown device kind: {device_kind!r}")

    # 3. Value must be a finite real number (reject booleans, NaN, and infinity).
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ValidationResult(False, f"Value must be a finite number, got {value!r}")

    val = float(value)
    if math.isnan(val):
        return ValidationResult(False, "Value must be finite (got NaN)")
    if math.isinf(val):
        return ValidationResult(False, "Value must be finite (got infinity)")

    # 4. Physical range checks per metric.
    if metric == "ac_power_kw":
        if rated_kw is None or rated_kw <= 0:
            return ValidationResult(False, "Inverter rated_kw must be positive")
        max_power = rated_kw * 1.1
        if val < 0.0 or val > max_power:
            return ValidationResult(
                False,
                f"ac_power_kw value {val} out of range [0, {max_power:.4g}]",
            )
    elif metric == "dc_voltage_v":
        if val < 0.0 or val > 1000.0:
            return ValidationResult(
                False, f"dc_voltage_v value {val} out of range [0, 1000]"
            )
    elif metric == "temperature_c":
        if val < -20.0 or val > 120.0:
            return ValidationResult(
                False, f"temperature_c value {val} out of range [-20, 120]"
            )
    elif metric == "irradiance_wm2":
        if val < 0.0 or val > 1500.0:
            return ValidationResult(
                False, f"irradiance_wm2 value {val} out of range [0, 1500]"
            )

    return ValidationResult(True)
