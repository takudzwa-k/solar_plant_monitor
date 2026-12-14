-- 001_init.sql: Core schema for the solar plant monitor.
-- All timestamps are stored as TIMESTAMPTZ (UTC).

CREATE TABLE sites (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    capacity_kw DOUBLE PRECISION NOT NULL CHECK (capacity_kw > 0),
    timezone TEXT NOT NULL DEFAULT 'Africa/Harare'
);

CREATE TABLE devices (
    id SERIAL PRIMARY KEY,
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('inverter', 'weather_station')),
    name TEXT NOT NULL,
    rated_kw DOUBLE PRECISION,
    CONSTRAINT devices_rated_kw_check CHECK (
        (kind = 'inverter' AND rated_kw IS NOT NULL AND rated_kw > 0)
        OR (kind = 'weather_station' AND rated_kw IS NULL)
    ),
    CONSTRAINT devices_site_name_unique UNIQUE (site_id, name)
);

CREATE TABLE readings (
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    ts TIMESTAMPTZ NOT NULL,
    metric TEXT NOT NULL CHECK (
        metric IN ('ac_power_kw', 'dc_voltage_v', 'temperature_c', 'irradiance_wm2')
    ),
    value DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (device_id, ts, metric)
);

CREATE INDEX idx_readings_device_metric_ts
    ON readings (device_id, metric, ts DESC);

CREATE TABLE rejected_readings (
    id BIGSERIAL PRIMARY KEY,
    device_id INTEGER,
    ts TIMESTAMPTZ,
    metric TEXT,
    value DOUBLE PRECISION,
    reason TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
