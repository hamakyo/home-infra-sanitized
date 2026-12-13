-- Room environment sensor (Arduino UNO R3 + DHT11) real-time DWH table and BI views.
-- Owned by etl_writer; read-only views in mart.* exposed to bi_reader and rag_reader.

CREATE TABLE IF NOT EXISTS raw.room_env_readings (
    recorded_at TIMESTAMPTZ PRIMARY KEY,
    host TEXT NOT NULL DEFAULT 'ubuntu-desktop',
    ok BOOLEAN NOT NULL,
    temp_c NUMERIC(4,1),
    humidity_pct NUMERIC(4,1),
    samples INTEGER,
    message TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_room_env_readings_recorded_at
    ON raw.room_env_readings (recorded_at DESC);

CREATE OR REPLACE VIEW mart.mart_room_env_readings AS
SELECT
    recorded_at,
    (recorded_at AT TIME ZONE 'Asia/Tokyo') AS recorded_at_jst,
    host,
    ok,
    CASE WHEN ok THEN 1 ELSE 0 END AS status_num,
    temp_c::double precision AS temp_c,
    humidity_pct::double precision AS humidity_pct,
    CASE
        WHEN ok AND temp_c IS NOT NULL AND humidity_pct IS NOT NULL THEN
            ROUND((0.81 * temp_c + 0.01 * humidity_pct * (0.99 * temp_c - 14.3) + 46.3)::numeric, 1)::double precision
        ELSE NULL
    END AS discomfort_index,
    CASE
        WHEN ok AND temp_c IS NOT NULL AND humidity_pct IS NOT NULL AND humidity_pct > 0 THEN
            ROUND((
                243.12 * (LN(humidity_pct::double precision / 100.0) + (17.62 * temp_c::double precision) / (243.12 + temp_c::double precision))
                / (17.62 - (LN(humidity_pct::double precision / 100.0) + (17.62 * temp_c::double precision) / (243.12 + temp_c::double precision)))
            )::numeric, 1)::double precision
        ELSE NULL
    END AS dew_point_c,
    CASE
        WHEN NOT ok THEN 'ERROR'
        WHEN temp_c >= 36.0 THEN 'HOT!'
        WHEN temp_c >= 32.0 THEN 'WARN'
        WHEN humidity_pct >= 80.0 THEN 'HUM!'
        ELSE 'OK'
    END AS status_label,
    samples,
    message
FROM raw.room_env_readings;

CREATE OR REPLACE VIEW mart.mart_room_env_daily AS
SELECT
    DATE(recorded_at AT TIME ZONE 'Asia/Tokyo') AS day_jst,
    COUNT(*) AS readings_total,
    COUNT(*) FILTER (WHERE ok) AS readings_ok,
    ROUND((100.0 * COUNT(*) FILTER (WHERE ok) / NULLIF(COUNT(*), 0))::numeric, 1)::double precision AS uptime_pct,
    MIN(temp_c) FILTER (WHERE ok) AS temp_min_c,
    ROUND(AVG(temp_c) FILTER (WHERE ok)::numeric, 1)::double precision AS temp_avg_c,
    MAX(temp_c) FILTER (WHERE ok) AS temp_max_c,
    MIN(humidity_pct) FILTER (WHERE ok) AS humidity_min_pct,
    ROUND(AVG(humidity_pct) FILTER (WHERE ok)::numeric, 1)::double precision AS humidity_avg_pct,
    MAX(humidity_pct) FILTER (WHERE ok) AS humidity_max_pct,
    MAX(discomfort_index) FILTER (WHERE ok) AS discomfort_max
FROM mart.mart_room_env_readings
GROUP BY DATE(recorded_at AT TIME ZONE 'Asia/Tokyo');

GRANT SELECT ON mart.mart_room_env_readings TO bi_reader, rag_reader;
GRANT SELECT ON mart.mart_room_env_daily TO bi_reader, rag_reader;
