"""Safe, transactional telemetry ingestion with audit trail for rejected readings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Optional, Union

import psycopg

from app.validation import Reading, validate_reading

ReadingInput = Union[Reading, Mapping[str, Any]]


@dataclass(frozen=True)
class IngestResult:
    """Summary counts from one ingest_readings() call."""

    inserted: int
    duplicates: int
    rejected: int


def _extract_fields(item: ReadingInput) -> tuple[Any, Any, Any]:
    """Extract (ts, metric, value) from a Reading dataclass or dict."""
    if isinstance(item, Reading):
        return item.ts, item.metric, item.value
    if isinstance(item, Mapping):
        return item.get("ts"), item.get("metric"), item.get("value")
    raise TypeError(f"Unsupported reading object: {type(item).__name__}")


def ingest_readings(
    conn: psycopg.Connection,
    device_id: int,
    readings: Iterable[ReadingInput],
    now: Optional[datetime] = None,
) -> IngestResult:
    """Validate and ingest a batch of readings for one device in a single transaction.

    - Valid new readings are inserted into `readings`.
    - Duplicate readings (same device_id, ts, metric, and value) are ignored safely.
    - Conflicting readings (same device_id, ts, metric, but different value) keep
      the stored value and are recorded in `rejected_readings`.
    - Invalid readings are recorded in `rejected_readings` with a clear reason.
    - Unknown device_id raises ValueError.
    """
    reference_now = now if now is not None else datetime.now(timezone.utc)
    if reference_now.tzinfo is None or reference_now.utcoffset() is None:
        raise ValueError("Clock parameter 'now' must include a timezone")

    inserted = 0
    duplicates = 0
    rejected = 0

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                "SELECT kind, rated_kw FROM devices WHERE id = %s",
                (device_id,),
            )
            device_row = cur.fetchone()
            if device_row is None:
                raise ValueError(f"Unknown device_id: {device_id}")

            device_kind, rated_kw = device_row

            for item in readings:
                ts, metric, value = _extract_fields(item)
                check = validate_reading(
                    metric,
                    value,
                    device_kind,
                    ts=ts,
                    rated_kw=rated_kw,
                    now=reference_now,
                )

                if check.is_valid:
                    ts_utc = ts.astimezone(timezone.utc)
                    num_value = float(value)
                    cur.execute(
                        """
                        INSERT INTO readings (device_id, ts, metric, value)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (device_id, ts, metric) DO NOTHING
                        """,
                        (
                            device_id,
                            ts_utc,
                            metric,
                            num_value,
                        ),
                    )
                    if cur.rowcount == 1:
                        inserted += 1
                    else:
                        cur.execute(
                            """
                            SELECT value
                            FROM readings
                            WHERE device_id = %s AND ts = %s AND metric = %s
                            """,
                            (device_id, ts_utc, metric),
                        )
                        existing = cur.fetchone()
                        if existing is not None and existing[0] == num_value:
                            duplicates += 1
                        else:
                            cur.execute(
                                """
                                INSERT INTO rejected_readings
                                    (device_id, ts, metric, value, reason)
                                VALUES (%s, %s, %s, %s, %s)
                                """,
                                (
                                    device_id,
                                    ts_utc,
                                    metric,
                                    num_value,
                                    "conflicts with stored value",
                                ),
                            )
                            rejected += 1
                else:
                    db_ts = ts if isinstance(ts, datetime) else None
                    db_metric = (
                        metric
                        if isinstance(metric, str)
                        else (None if metric is None else str(metric))
                    )
                    db_value = (
                        float(value)
                        if (
                            isinstance(value, (int, float))
                            and not isinstance(value, bool)
                        )
                        else None
                    )
                    cur.execute(
                        """
                        INSERT INTO rejected_readings
                            (device_id, ts, metric, value, reason)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            device_id,
                            db_ts,
                            db_metric,
                            db_value,
                            check.reason or "Invalid reading",
                        ),
                    )
                    rejected += 1

    return IngestResult(
        inserted=inserted,
        duplicates=duplicates,
        rejected=rejected,
    )
