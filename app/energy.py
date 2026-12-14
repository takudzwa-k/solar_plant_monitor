"""Energy integration over ac_power_kw readings using the trapezoid rule."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import psycopg

MAX_INTERPOLATION_GAP = timedelta(minutes=15)


def energy_kwh(
    conn: psycopg.Connection,
    device_id: int,
    start: datetime,
    end: datetime,
) -> float:
    """Compute total energy (kWh) for a device over [start, end].

    Uses the trapezoid rule across consecutive ac_power_kw readings.
    If the gap between two consecutive readings exceeds 15 minutes, that
    interval is skipped (counts 0 kWh) instead of interpolating across missing data.
    """
    if start.tzinfo is None or start.utcoffset() is None:
        raise ValueError("start timestamp must include a timezone")
    if end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("end timestamp must include a timezone")

    start_utc = start.astimezone(timezone.utc)
    end_utc = end.astimezone(timezone.utc)
    if end_utc <= start_utc:
        return 0.0

    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ts, value
            FROM readings
            WHERE device_id = %s
              AND metric = 'ac_power_kw'
              AND ts >= %s
              AND ts <= %s
            ORDER BY ts ASC
            """,
            (device_id, start_utc, end_utc),
        )
        rows = cur.fetchall()

    if len(rows) < 2:
        return 0.0

    total_kwh = 0.0
    max_gap_seconds = MAX_INTERPOLATION_GAP.total_seconds()

    for (t0, p0), (t1, p1) in zip(rows, rows[1:]):
        dt_seconds = (t1 - t0).total_seconds()
        if dt_seconds <= 0.0 or dt_seconds > max_gap_seconds:
            continue
        avg_power_kw = (p0 + p1) / 2.0
        total_kwh += avg_power_kw * (dt_seconds / 3600.0)

    return total_kwh
