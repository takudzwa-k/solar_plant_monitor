"""Deterministic solar plant telemetry simulator with fault injection."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional, Union
from zoneinfo import ZoneInfo

from app.validation import Reading


@dataclass(frozen=True)
class DeviceSpec:
    """Minimal device description needed by the simulator."""

    id: int
    name: str
    kind: str
    rated_kw: Optional[float] = None


@dataclass(frozen=True)
class Fault:
    """A simulated fault applied to a specific device over [start, end)."""

    device: Union[str, int]
    start: datetime
    end: datetime
    kind: str  # "offline" or "underperform"
    factor: float = 1.0

    def __post_init__(self) -> None:
        if self.kind not in ("offline", "underperform"):
            raise ValueError(
                f"Fault kind must be 'offline' or 'underperform', got {self.kind!r}"
            )
        if self.start.tzinfo is None or self.start.utcoffset() is None:
            raise ValueError("Fault start timestamp must include a timezone")
        if self.end.tzinfo is None or self.end.utcoffset() is None:
            raise ValueError("Fault end timestamp must include a timezone")
        if self.kind == "underperform" and self.factor < 0.0:
            raise ValueError("Underperform fault factor must be non-negative")


def _active_faults(
    faults: list[Fault],
    device: DeviceSpec,
    ts_utc: datetime,
) -> list[Fault]:
    """Return faults active for `device` at `ts_utc`."""
    matched: list[Fault] = []
    for fault in faults:
        if fault.device != device.id and fault.device != device.name:
            continue
        if fault.start.astimezone(timezone.utc) <= ts_utc < fault.end.astimezone(timezone.utc):
            matched.append(fault)
    return matched


def simulate_readings(
    devices: Iterable[DeviceSpec],
    start: datetime,
    end: datetime,
    *,
    site_timezone: str = "Africa/Harare",
    step: timedelta = timedelta(minutes=5),
    seed: int = 42,
    faults: Optional[Iterable[Fault]] = None,
) -> dict[int, list[Reading]]:
    """Generate deterministic readings for all devices over [start, end].

    Returns a dictionary mapping device_id -> list of Reading objects.
    """
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("Simulation start must include a timezone")
    if end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("Simulation end must include a timezone")
    if step <= timedelta(0):
        raise ValueError("Simulation step must be positive")

    device_list = list(devices)
    fault_list = list(faults) if faults is not None else []
    tz = ZoneInfo(site_timezone)
    rng = random.Random(seed)

    result: dict[int, list[Reading]] = {d.id: [] for d in device_list}

    # Start with a realistic clear-to-partly-cloudy sky factor in [0.6, 1.0].
    cloud_factor = rng.uniform(0.75, 0.95)

    ts_utc = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)

    while ts_utc <= end_utc:
        local_dt = ts_utc.astimezone(tz)
        local_hour = (
            local_dt.hour
            + local_dt.minute / 60.0
            + local_dt.second / 3600.0
        )

        # Slowly vary cloud cover using a bounded random walk between 0.6 and 1.0
        # so passing clouds feel smooth rather than jumping wildly every 5 minutes.
        cloud_factor = max(0.6, min(1.0, cloud_factor + rng.uniform(-0.03, 0.03)))

        # Smooth solar bell curve between 06:00 sunrise and 18:00 sunset in site
        # local time, peaking at 1.0 at solar noon (12:00) and 0.0 overnight.
        if 6.0 <= local_hour <= 18.0:
            solar_curve = math.sin(math.pi * (local_hour - 6.0) / 12.0)
        else:
            solar_curve = 0.0

        # Weather station irradiance peaks around 1000 W/m^2 at clear noon,
        # scaled by the cloud factor, and is always 0 at night.
        irradiance_wm2 = (
            max(0.0, min(1500.0, 1000.0 * solar_curve * cloud_factor))
            if solar_curve > 0.0
            else 0.0
        )

        for device in device_list:
            device_faults = _active_faults(fault_list, device, ts_utc)
            is_offline = any(f.kind == "offline" for f in device_faults)

            if device.kind == "weather_station":
                if is_offline:
                    continue
                result[device.id].append(
                    Reading(
                        ts=ts_utc,
                        metric="irradiance_wm2",
                        value=round(irradiance_wm2, 3),
                    )
                )
            elif device.kind == "inverter":
                if device.rated_kw is None or device.rated_kw <= 0:
                    raise ValueError(
                        f"Inverter '{device.name}' must have a positive rated_kw"
                    )

                # Always draw per-device noise before checking offline faults so
                # injecting a fault on one device never shifts other devices' RNG.
                voltage_jitter = rng.uniform(-10.0, 10.0)
                temp_jitter = rng.uniform(-0.5, 0.5)

                if is_offline:
                    continue

                # Inverter AC power scales linearly with irradiance at 95% system
                # efficiency, is capped at rated_kw, and drops to 0 at night.
                if irradiance_wm2 > 0.0:
                    ac_power_kw = min(
                        device.rated_kw,
                        device.rated_kw * (irradiance_wm2 / 1000.0) * 0.95,
                    )
                else:
                    ac_power_kw = 0.0

                # Apply any active underperformance fault multipliers.
                for fault in device_faults:
                    if fault.kind == "underperform":
                        ac_power_kw = max(
                            0.0, min(device.rated_kw, ac_power_kw * fault.factor)
                        )

                # DC bus voltage hovers near 600 V while the inverter is producing
                # power, and falls to 0 V at night when generation stops.
                dc_voltage_v = (
                    max(0.0, min(1000.0, 600.0 + voltage_jitter))
                    if ac_power_kw > 0.0
                    else 0.0
                )

                # Inverter temperature starts around 20 C at idle and rises by up to
                # 30 C in proportion to the fraction of rated power being produced.
                load_ratio = ac_power_kw / device.rated_kw
                temperature_c = max(
                    -20.0, min(120.0, 20.0 + 30.0 * load_ratio + temp_jitter)
                )

                result[device.id].extend(
                    [
                        Reading(
                            ts=ts_utc,
                            metric="ac_power_kw",
                            value=round(ac_power_kw, 4),
                        ),
                        Reading(
                            ts=ts_utc,
                            metric="dc_voltage_v",
                            value=round(dc_voltage_v, 2),
                        ),
                        Reading(
                            ts=ts_utc,
                            metric="temperature_c",
                            value=round(temperature_c, 2),
                        ),
                    ]
                )

        ts_utc += step

    return result
