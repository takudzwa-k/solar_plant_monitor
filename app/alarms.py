"""Quiet, underperforming, and low-output-vs-sunlight inverter alarm detection."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import psycopg

QUIET_THRESHOLD = timedelta(minutes=15)
UNDERPERFORM_RATIO = 0.7
UNDERPERFORM_MIN_PEER_AVG_KW = 5.0
LOW_OUTPUT_RATIO = 0.7
MIN_IRRADIANCE_WM2 = 200.0
# Measured from simulator.py (ac_power_kw = rated_kw * (irradiance / 1000) * 0.95)
# and verified across 714 healthy simulated readings with irradiance >= 200 W/m^2
# (min=0.94999, avg=0.95000, max=0.95001). Because alarms trigger strictly below
# 0.7 * expected_kw (effective ratio 0.665), healthy simulated inverters never alarm.
HEALTHY_RATIO = 0.95


@dataclass(frozen=True)
class QuietInverterAlarm:
    """An inverter that has not reported within the quiet threshold."""

    device_id: int
    device_name: str
    site_timezone: str
    last_reading_ts: Optional[datetime]


@dataclass(frozen=True)
class UnderperformingInverterAlarm:
    """An inverter producing below the threshold relative to its site peers."""

    device_id: int
    device_name: str
    site_timezone: str
    reading_ts: datetime
    power_kw: float
    peer_avg_kw: float


@dataclass(frozen=True)
class LowOutputAlarm:
    """An inverter producing well below expected power for the site's sunlight."""

    device_id: int
    device_name: str
    site_timezone: str
    reading_ts: datetime
    power_kw: float
    expected_kw: float
    irradiance_wm2: float


def find_quiet_inverters(
    conn: psycopg.Connection,
    *,
    at: Optional[datetime] = None,
) -> list[QuietInverterAlarm]:
    """Return all inverters with no reading in the 15 minutes before `at`.

    - An inverter whose latest reading at or before `at` is strictly older than
      15 minutes (`last_ts < at - 15 min`) is quiet.
    - A reading that is exactly 15 minutes old (`last_ts == at - 15 min`) is
      NOT quiet.
    - An inverter that has never reported (at or before `at`) is quiet.
    """
    check_time = at if at is not None else datetime.now(timezone.utc)
    if check_time.tzinfo is None or check_time.utcoffset() is None:
        raise ValueError("Check time 'at' must include a timezone")

    at_utc = check_time.astimezone(timezone.utc)
    cutoff_utc = at_utc - QUIET_THRESHOLD

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.id, d.name, s.timezone, MAX(r.ts) AS last_ts
            FROM devices d
            JOIN sites s ON s.id = d.site_id
            LEFT JOIN readings r
                ON r.device_id = d.id AND r.ts <= %s
            WHERE d.kind = 'inverter'
            GROUP BY s.id, d.id, d.name, s.timezone
            ORDER BY s.id, d.id
            """,
            (at_utc,),
        )
        rows = cur.fetchall()

    alarms: list[QuietInverterAlarm] = []
    for device_id, device_name, site_tz, last_ts in rows:
        if last_ts is None or last_ts < cutoff_utc:
            alarms.append(
                QuietInverterAlarm(
                    device_id=device_id,
                    device_name=device_name,
                    site_timezone=site_tz,
                    last_reading_ts=last_ts,
                )
            )

    return alarms


def find_underperforming_inverters(
    conn: psycopg.Connection,
    *,
    at: Optional[datetime] = None,
) -> list[UnderperformingInverterAlarm]:
    """Return inverters producing below 70% of their site peers' average power.

    Uses each inverter's latest `ac_power_kw` reading in `[at - 15 min, at]`.
    Skips inverters without a reading in that window and skips sites with fewer
    than two reporting inverters. Only alarms when the peer average is at least
    `UNDERPERFORM_MIN_PEER_AVG_KW` (5.0 kW) and power is strictly below
    `UNDERPERFORM_RATIO` (0.7) of that peer average.
    """
    check_time = at if at is not None else datetime.now(timezone.utc)
    if check_time.tzinfo is None or check_time.utcoffset() is None:
        raise ValueError("Check time 'at' must include a timezone")

    at_utc = check_time.astimezone(timezone.utc)
    cutoff_utc = at_utc - QUIET_THRESHOLD

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (d.id)
                d.site_id,
                d.id,
                d.name,
                s.timezone,
                r.ts,
                r.value
            FROM devices d
            JOIN sites s ON s.id = d.site_id
            JOIN readings r
                ON r.device_id = d.id
               AND r.metric = 'ac_power_kw'
               AND r.ts >= %s
               AND r.ts <= %s
            WHERE d.kind = 'inverter'
            ORDER BY d.id, r.ts DESC
            """,
            (cutoff_utc, at_utc),
        )
        rows = cur.fetchall()

    by_site: dict[int, list[tuple[int, str, str, datetime, float]]] = {}
    for site_id, device_id, device_name, site_tz, reading_ts, power_kw in rows:
        by_site.setdefault(site_id, []).append(
            (device_id, device_name, site_tz, reading_ts, power_kw)
        )

    alarms: list[UnderperformingInverterAlarm] = []
    for site_id in sorted(by_site):
        inverters = sorted(by_site[site_id], key=lambda item: item[0])
        if len(inverters) < 2:
            continue

        for device_id, device_name, site_tz, reading_ts, power_kw in inverters:
            peer_powers = [
                other_power
                for other_id, _, _, _, other_power in inverters
                if other_id != device_id
            ]
            peer_avg_kw = sum(peer_powers) / len(peer_powers)

            if peer_avg_kw < UNDERPERFORM_MIN_PEER_AVG_KW:
                continue

            threshold_kw = peer_avg_kw * UNDERPERFORM_RATIO
            if power_kw < threshold_kw and not math.isclose(
                power_kw, threshold_kw, rel_tol=1e-9, abs_tol=1e-12
            ):
                alarms.append(
                    UnderperformingInverterAlarm(
                        device_id=device_id,
                        device_name=device_name,
                        site_timezone=site_tz,
                        reading_ts=reading_ts,
                        power_kw=power_kw,
                        peer_avg_kw=peer_avg_kw,
                    )
                )

    return alarms


def find_low_output_inverters(
    conn: psycopg.Connection,
    *,
    at: Optional[datetime] = None,
) -> list[LowOutputAlarm]:
    """Return inverters producing strictly below 70% of expected output for sunlight.

    Uses each inverter's latest `ac_power_kw` reading and the site weather
    station's latest `irradiance_wm2` reading in `[at - 15 min, at]`.
    Skips sites/inverters when irradiance is below `MIN_IRRADIANCE_WM2` (200 W/m^2),
    when there is no weather reading in the window, or when the inverter has no
    reading in the window.
    """
    check_time = at if at is not None else datetime.now(timezone.utc)
    if check_time.tzinfo is None or check_time.utcoffset() is None:
        raise ValueError("Check time 'at' must include a timezone")

    at_utc = check_time.astimezone(timezone.utc)
    cutoff_utc = at_utc - QUIET_THRESHOLD

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (d.site_id)
                d.site_id,
                r.value
            FROM devices d
            JOIN readings r
                ON r.device_id = d.id
               AND r.metric = 'irradiance_wm2'
               AND r.ts >= %s
               AND r.ts <= %s
            WHERE d.kind = 'weather_station'
            ORDER BY d.site_id, r.ts DESC, d.id ASC
            """,
            (cutoff_utc, at_utc),
        )
        site_irradiance: dict[int, float] = {
            site_id: irradiance for site_id, irradiance in cur.fetchall()
        }

        cur.execute(
            """
            SELECT DISTINCT ON (d.id)
                d.site_id,
                d.id,
                d.name,
                d.rated_kw,
                s.timezone,
                r.ts,
                r.value
            FROM devices d
            JOIN sites s ON s.id = d.site_id
            JOIN readings r
                ON r.device_id = d.id
               AND r.metric = 'ac_power_kw'
               AND r.ts >= %s
               AND r.ts <= %s
            WHERE d.kind = 'inverter'
            ORDER BY d.id, r.ts DESC
            """,
            (cutoff_utc, at_utc),
        )
        inverter_rows = cur.fetchall()

    inverter_rows.sort(key=lambda row: (row[0], row[1]))

    alarms: list[LowOutputAlarm] = []
    for site_id, device_id, device_name, rated_kw, site_tz, reading_ts, power_kw in inverter_rows:
        irradiance_wm2 = site_irradiance.get(site_id)
        if irradiance_wm2 is None or irradiance_wm2 < MIN_IRRADIANCE_WM2:
            continue

        expected_kw = rated_kw * (irradiance_wm2 / 1000.0) * HEALTHY_RATIO
        threshold_kw = expected_kw * LOW_OUTPUT_RATIO
        if power_kw < threshold_kw and not math.isclose(
            power_kw, threshold_kw, rel_tol=1e-9, abs_tol=1e-12
        ):
            alarms.append(
                LowOutputAlarm(
                    device_id=device_id,
                    device_name=device_name,
                    site_timezone=site_tz,
                    reading_ts=reading_ts,
                    power_kw=power_kw,
                    expected_kw=expected_kw,
                    irradiance_wm2=irradiance_wm2,
                )
            )

    return alarms
