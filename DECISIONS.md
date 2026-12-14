# Architecture Decisions

## 1. Timestamps stored in UTC, days computed in the site timezone
All readings are stored in PostgreSQL as `TIMESTAMPTZ` in UTC so there is a single unambiguous timeline without daylight-saving or offset confusion. When calculating daily energy or simulating sunrise and sunset, timestamps are converted to the site's configured timezone (such as `Africa/Harare`). This ensures "today's energy" always reflects the local solar day at the plant.

## 2. Bad data is rejected, never silently dropped
When an incoming reading fails validation (for example, out-of-range values, `NaN`, missing timezone, or wrong metric for a device), it is kept out of `readings` and written to `rejected_readings` with a clear reason. Silently discarding bad data hides sensor failures, misconfigured gateways, and firmware bugs. Keeping an audit trail makes troubleshooting straightforward while keeping the rest of the batch flowing.

## 3. Duplicate readings are ignored so devices can safely resend
The `readings` table enforces a primary key on `(device_id, ts, metric)` and ingestion uses `ON CONFLICT DO NOTHING`. Field devices and gateways frequently retry uploads after network timeouts, so resending the same batch must be idempotent. Counting and ignoring duplicates avoids crashes and prevents double-counting without overwriting already-stored telemetry.

## 4. Energy is not interpolated across gaps longer than 15 minutes
Energy in kWh is computed from `ac_power_kw` readings using the trapezoid rule between consecutive points, but any interval longer than 15 minutes contributes 0 kWh. If an inverter goes offline or stops reporting for an hour, drawing a straight line between the last reading before the outage and the first reading after it would invent energy that may never have been generated. Skipping large gaps keeps energy totals conservative and honest when data is missing.

## 5. Tests use a separate `solar_test` database and reset refuses non-test databases
Automated tests automatically create and use a dedicated `solar_test` database with a fresh schema for every test so test runs never corrupt local development data. As an extra safeguard, `reset_schema()` checks `current_database()` and refuses to run if the database name does not end with `_test`, unless an explicit override flag is passed. Only the interactive `seed` CLI command passes that flag, and only after the user types `yes`.

## 6. The plant is simulated so tests are repeatable and need no hardware
Real inverters and weather stations are expensive and produce unpredictable data that is hard to reproduce in automated tests. Using a seeded, deterministic simulator lets us generate realistic daily solar curves, cloud cover, and faults (offline gaps and underperformance) on demand. With the same seed, every test run produces identical readings and makes regressions immediately obvious.
