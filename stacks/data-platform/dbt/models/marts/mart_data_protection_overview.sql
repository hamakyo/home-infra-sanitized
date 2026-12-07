WITH ops AS (
    SELECT
        *,
        ROW_NUMBER() OVER (PARTITION BY system_key ORDER BY started_at DESC) AS rn_latest,
        ROW_NUMBER() OVER (
            PARTITION BY system_key
            ORDER BY CASE WHEN status = 'ok' THEN 0 ELSE 1 END, started_at DESC
        ) AS rn_latest_ok
    FROM {{ ref("mart_data_protection_runs") }}
    WHERE mode IN ('backup', 'sync')
),
agg AS (
    SELECT
        system_key,
        MAX(system_label) AS system_label,
        COUNT(*)::int AS total_runs,
        COUNT(*) FILTER (WHERE status = 'ok')::int AS ok_runs,
        ROUND(
            (100.0 * COUNT(*) FILTER (WHERE status = 'ok') / NULLIF(COUNT(*), 0))::numeric,
            1
        ) AS success_rate_pct,
        MAX(started_at) FILTER (WHERE rn_latest = 1) AS latest_run_at,
        MAX(status) FILTER (WHERE rn_latest = 1) AS latest_status,
        MAX(duration_sec) FILTER (WHERE rn_latest = 1) AS latest_duration_sec,
        MAX(started_at) FILTER (WHERE status = 'ok' AND rn_latest_ok = 1) AS latest_ok_at,
        MAX(volume_gib) FILTER (WHERE status = 'ok' AND rn_latest_ok = 1) AS latest_volume_gib,
        MAX(item_count) FILTER (WHERE status = 'ok' AND rn_latest_ok = 1) AS latest_item_count,
        MAX(message) FILTER (WHERE rn_latest = 1) AS latest_message
    FROM ops
    GROUP BY system_key
)
SELECT
    system_key,
    system_label,
    total_runs,
    ok_runs,
    success_rate_pct,
    latest_run_at,
    latest_status,
    latest_duration_sec,
    latest_ok_at,
    ROUND(EXTRACT(EPOCH FROM (NOW() - latest_ok_at)) / 3600.0, 2) AS hours_since_last_ok,
    latest_volume_gib,
    latest_item_count,
    latest_message,
    CASE
        WHEN latest_status <> 'ok' THEN 'error'
        WHEN latest_ok_at IS NULL OR EXTRACT(EPOCH FROM (NOW() - latest_ok_at)) / 3600.0 > 30 THEN 'stale'
        ELSE 'healthy'
    END AS health_status
FROM agg
ORDER BY system_key ASC
