"""Command-line interface for the solar plant monitor.

Run with: python -m app.cli <command>
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

from app.alarms import (
    find_low_output_inverters,
    find_quiet_inverters,
    find_underperforming_inverters,
)
from app.db import get_connection, reset_schema
from app.energy import energy_kwh
from app.ingest import ingest_readings
from app.simulator import DeviceSpec, simulate_readings


def _floor_to_hour(dt: datetime) -> datetime:
    """Round a UTC datetime down to the top of the current hour."""
    dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.replace(minute=0, second=0, microsecond=0)


def cmd_seed() -> int:
    """Reset the database schema after confirmation and insert the demo site."""
    answer = input(
        "This will reset the database schema and erase existing data. "
        "Type 'yes' to continue: "
    )
    if answer.strip() != "yes":
        print("Aborted. Database was not modified.")
        return 1

    with get_connection() as conn:
        reset_schema(conn, allow_non_test=True)
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sites (name, capacity_kw, timezone)
                    VALUES (%s, %s, %s)
                    RETURNING id
                    """,
                    ("Demo Solar Farm", 50.0, "Africa/Harare"),
                )
                site_id = cur.fetchone()[0]

                cur.execute(
                    """
                    INSERT INTO devices (site_id, kind, name, rated_kw)
                    VALUES
                        (%s, 'inverter', 'Inverter 1', 25.0),
                        (%s, 'inverter', 'Inverter 2', 25.0),
                        (%s, 'weather_station', 'Weather 1', NULL)
                    """,
                    (site_id, site_id, site_id),
                )

    print(
        "Seeded 'Demo Solar Farm' (50 kW, Africa/Harare) with "
        "Inverter 1 (25 kW), Inverter 2 (25 kW), and Weather 1."
    )
    return 0


def cmd_simulate(
    days: int,
    seed: int = 42,
    *,
    now: Optional[datetime] = None,
) -> int:
    """Simulate the last N full days up to now for all devices and ingest readings."""
    if days <= 0:
        print("Error: --days must be a positive integer.", file=sys.stderr)
        return 1

    reference_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    end_utc = _floor_to_hour(reference_now)
    start_utc = end_utc - timedelta(days=days)

    total_inserted = 0
    total_duplicates = 0
    total_rejected = 0

    with get_connection() as conn:
        site_devices: list[tuple[str, list[DeviceSpec]]] = []
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SELECT id, name, timezone FROM sites ORDER BY id")
                sites = cur.fetchall()

                if not sites:
                    print("No sites found. Run 'seed' first.")
                    return 1

                for site_id, _site_name, site_tz in sites:
                    cur.execute(
                        """
                        SELECT id, name, kind, rated_kw
                        FROM devices
                        WHERE site_id = %s
                        ORDER BY id
                        """,
                        (site_id,),
                    )
                    device_rows = cur.fetchall()
                    devices = [
                        DeviceSpec(id=r[0], name=r[1], kind=r[2], rated_kw=r[3])
                        for r in device_rows
                    ]
                    if devices:
                        site_devices.append((site_tz, devices))

        for site_tz, devices in site_devices:
            batch_by_device = simulate_readings(
                devices,
                start_utc,
                end_utc,
                site_timezone=site_tz,
                seed=seed,
            )

            for device in devices:
                res = ingest_readings(
                    conn,
                    device.id,
                    batch_by_device[device.id],
                    now=reference_now,
                )
                total_inserted += res.inserted
                total_duplicates += res.duplicates
                total_rejected += res.rejected

    print(
        f"Simulated {days} day(s) (seed={seed}): "
        f"inserted={total_inserted}, duplicates={total_duplicates}, "
        f"rejected={total_rejected}"
    )
    return 0


def cmd_status(*, now: Optional[datetime] = None) -> int:
    """Print a compact status table for every device."""
    reference_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT d.id, d.name, d.kind, s.timezone
                FROM devices d
                JOIN sites s ON s.id = d.site_id
                ORDER BY s.id, d.id
                """
            )
            devices = cur.fetchall()

        if not devices:
            print("No devices found. Run 'seed' first.")
            return 0

        rows_out: list[tuple[str, str, str, str]] = []
        for device_id, name, kind, site_tz in devices:
            primary_metric = (
                "ac_power_kw" if kind == "inverter" else "irradiance_wm2"
            )
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT ts, value
                    FROM readings
                    WHERE device_id = %s AND metric = %s
                    ORDER BY ts DESC
                    LIMIT 1
                    """,
                    (device_id, primary_metric),
                )
                latest = cur.fetchone()

            if latest is None:
                rows_out.append((name, "no data", "no data", "no data"))
                continue

            latest_ts, latest_val = latest
            tz = ZoneInfo(site_tz)
            local_latest = latest_ts.astimezone(tz)
            ts_str = local_latest.strftime("%Y-%m-%d %H:%M %Z")

            if kind == "inverter":
                val_str = f"{latest_val:.2f} kW"
                local_now = reference_now.astimezone(tz)
                day_start_utc = local_now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ).astimezone(timezone.utc)
                kwh = energy_kwh(conn, device_id, day_start_utc, reference_now)
                energy_str = f"{kwh:.2f} kWh"
            else:
                val_str = f"{latest_val:.1f} W/m2"
                energy_str = "-"

            rows_out.append((name, ts_str, val_str, energy_str))

    headers = ("Device", "Latest Reading", "Latest Value", "Today Energy")
    widths = [
        max(len(headers[i]), *(len(r[i]) for r in rows_out))
        for i in range(4)
    ]

    header_line = "  ".join(headers[i].ljust(widths[i]) for i in range(4))
    sep_line = "  ".join("-" * widths[i] for i in range(4))
    print(header_line)
    print(sep_line)
    for row in rows_out:
        print("  ".join(row[i].ljust(widths[i]) for i in range(4)))

    return 0


def _parse_aware_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string and require a timezone offset."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid ISO-8601 timestamp for --at: {value!r}"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError(
            "Timestamp for --at must include a timezone "
            "(e.g. 2026-12-15T12:00:00+02:00 or 2026-12-15T10:00:00Z)"
        )
    return parsed


def cmd_alarms(*, at: Optional[datetime] = None) -> int:
    """Print quiet, underperforming, and low-output inverter alarms, or 'No alarms'."""
    check_time = at if at is not None else datetime.now(timezone.utc)
    if check_time.tzinfo is None or check_time.utcoffset() is None:
        raise ValueError("Check time 'at' must include a timezone")

    with get_connection() as conn:
        quiet_alarms = find_quiet_inverters(conn, at=check_time)
        underperforming_alarms = find_underperforming_inverters(conn, at=check_time)
        low_output_alarms = find_low_output_inverters(conn, at=check_time)

    if not quiet_alarms and not underperforming_alarms and not low_output_alarms:
        print("No alarms")
        return 0

    printed_any = False

    if quiet_alarms:
        rows_out: list[tuple[str, str]] = []
        for alarm in quiet_alarms:
            if alarm.last_reading_ts is None:
                last_str = "never"
            else:
                local_ts = alarm.last_reading_ts.astimezone(
                    ZoneInfo(alarm.site_timezone)
                )
                last_str = local_ts.strftime("%Y-%m-%d %H:%M:%S %Z")
            rows_out.append((alarm.device_name, last_str))

        headers = ("Quiet Inverter", "Last Reading")
        widths = [
            max(len(headers[i]), *(len(r[i]) for r in rows_out))
            for i in range(2)
        ]

        print("  ".join(headers[i].ljust(widths[i]) for i in range(2)))
        print("  ".join("-" * widths[i] for i in range(2)))
        for row in rows_out:
            print("  ".join(row[i].ljust(widths[i]) for i in range(2)))
        printed_any = True

    if underperforming_alarms:
        if printed_any:
            print()
        print("Underperforming Inverters")
        under_rows: list[tuple[str, str, str, str]] = []
        for alarm in underperforming_alarms:
            ratio_pct = (alarm.power_kw / alarm.peer_avg_kw) * 100.0
            under_rows.append(
                (
                    alarm.device_name,
                    f"{alarm.power_kw:.2f} kW",
                    f"{alarm.peer_avg_kw:.2f} kW",
                    f"{ratio_pct:.1f}%",
                )
            )

        under_headers = ("Device", "Power", "Peer Avg", "Ratio")
        under_widths = [
            max(len(under_headers[i]), *(len(r[i]) for r in under_rows))
            for i in range(4)
        ]

        print("  ".join(under_headers[i].ljust(under_widths[i]) for i in range(4)))
        print("  ".join("-" * under_widths[i] for i in range(4)))
        for row in under_rows:
            print("  ".join(row[i].ljust(under_widths[i]) for i in range(4)))
        printed_any = True

    if low_output_alarms:
        if printed_any:
            print()
        print("Low Output vs Sunlight")
        low_rows: list[tuple[str, str, str, str, str]] = []
        for alarm in low_output_alarms:
            ratio_pct = (alarm.power_kw / alarm.expected_kw) * 100.0
            low_rows.append(
                (
                    alarm.device_name,
                    f"{alarm.power_kw:.2f} kW",
                    f"{alarm.expected_kw:.2f} kW",
                    f"{alarm.irradiance_wm2:.1f} W/m2",
                    f"{ratio_pct:.1f}%",
                )
            )

        low_headers = ("Device", "Power", "Expected", "Irradiance", "Ratio")
        low_widths = [
            max(len(low_headers[i]), *(len(r[i]) for r in low_rows))
            for i in range(5)
        ]

        print("  ".join(low_headers[i].ljust(low_widths[i]) for i in range(5)))
        print("  ".join("-" * low_widths[i] for i in range(5)))
        for row in low_rows:
            print("  ".join(row[i].ljust(low_widths[i]) for i in range(5)))

    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Solar Plant Monitor CLI",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "seed",
        help="Reset the schema (with confirmation) and seed the demo solar site.",
    )

    sim_parser = subparsers.add_parser(
        "simulate",
        help="Simulate the last N full days of readings for all devices.",
    )
    sim_parser.add_argument(
        "--days",
        type=int,
        required=True,
        help="Number of full days to simulate up to now.",
    )
    sim_parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for deterministic simulation (default: 42).",
    )

    subparsers.add_parser(
        "status",
        help="Show latest readings and today's energy per device.",
    )

    alarms_parser = subparsers.add_parser(
        "alarms",
        help="Show quiet and underperforming inverter alarms.",
    )
    alarms_parser.add_argument(
        "--at",
        type=_parse_aware_datetime,
        default=None,
        help=(
            "Check time as an ISO-8601 timestamp with timezone "
            "(e.g. 2026-12-15T12:00:00+02:00). Defaults to now."
        ),
    )

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point for the CLI."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "seed":
        return cmd_seed()
    if args.command == "simulate":
        return cmd_simulate(days=args.days, seed=args.seed)
    if args.command == "status":
        return cmd_status()
    if args.command == "alarms":
        return cmd_alarms(at=args.at)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
