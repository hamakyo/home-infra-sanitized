WITH ordered AS (
    SELECT
        snapshot_date,
        canonical_hostname,
        hostname,
        platform,
        os_version,
        osquery_version,
        status,
        seen_time,
        ROUND(disk_free_gb::numeric, 1) AS disk_free_gb,
        ROUND(disk_free_pct::numeric, 1) AS disk_free_pct,
        is_latest,
        LAG(ROUND(disk_free_gb::numeric, 1)) OVER (
            PARTITION BY canonical_hostname
            ORDER BY snapshot_date
        ) AS prev_disk_free_gb
    FROM {{ ref("stg_fleet_hosts") }}
)
SELECT
    snapshot_date::text || ':' || canonical_hostname AS endpoint_day_key,
    snapshot_date,
    canonical_hostname,
    hostname,
    platform,
    os_version,
    osquery_version,
    status,
    seen_time,
    ROUND(EXTRACT(EPOCH FROM (NOW() - seen_time)) / 3600.0, 1) AS hours_since_seen,
    disk_free_gb,
    disk_free_pct,
    ROUND((disk_free_gb - prev_disk_free_gb)::numeric, 1) AS disk_free_delta_gb,
    is_latest
FROM ordered
ORDER BY snapshot_date DESC, canonical_hostname ASC
