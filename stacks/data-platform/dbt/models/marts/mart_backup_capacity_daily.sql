WITH ranked AS (
    SELECT
        (started_at AT TIME ZONE 'Asia/Tokyo')::date AS backup_date_jst,
        run_file,
        started_at,
        mode,
        status,
        ROUND(duration_sec::numeric, 1) AS duration_sec,
        db_count,
        total_dump_mib,
        zabbix_mib,
        authentik_mib,
        fleet_mib,
        infra_dwh_mib,
        netbox_mib,
        GREATEST(
            0::numeric,
            ROUND(
                (total_dump_mib - (zabbix_mib + netbox_mib + authentik_mib + fleet_mib + infra_dwh_mib))::numeric,
                2
            )
        ) AS other_dbs_mib,
        ROW_NUMBER() OVER (
            PARTITION BY (started_at AT TIME ZONE 'Asia/Tokyo')::date
            ORDER BY
                CASE WHEN mode = 'backup' AND status = 'ok' THEN 0
                     WHEN mode = 'backup' THEN 1
                     ELSE 2 END,
                started_at DESC
        ) AS rn
    FROM {{ ref("stg_backup_runs") }}
    WHERE total_dump_bytes > 0
),
daily AS (
    SELECT
        backup_date_jst,
        run_file,
        started_at,
        mode,
        status,
        duration_sec,
        db_count,
        total_dump_mib,
        zabbix_mib,
        authentik_mib,
        fleet_mib,
        infra_dwh_mib,
        netbox_mib,
        other_dbs_mib,
        ROUND((zabbix_mib / NULLIF(total_dump_mib, 0) * 100.0)::numeric, 1) AS zabbix_share_pct,
        ROUND((total_dump_mib - LAG(total_dump_mib) OVER (ORDER BY backup_date_jst))::numeric, 2) AS total_delta_mib,
        ROUND((zabbix_mib - LAG(zabbix_mib) OVER (ORDER BY backup_date_jst))::numeric, 2) AS zabbix_delta_mib
    FROM ranked
    WHERE rn = 1
),
with_growth AS (
    SELECT
        *,
        ROUND(
            AVG(total_delta_mib) OVER (
                ORDER BY backup_date_jst
                ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
            )::numeric,
            2
        ) AS avg_7d_delta_mib
    FROM daily
)
SELECT
    backup_date_jst,
    run_file,
    started_at,
    mode,
    status,
    duration_sec,
    db_count,
    total_dump_mib,
    zabbix_mib,
    authentik_mib,
    fleet_mib,
    infra_dwh_mib,
    netbox_mib,
    other_dbs_mib,
    zabbix_share_pct,
    total_delta_mib,
    zabbix_delta_mib,
    avg_7d_delta_mib,
    CASE
        WHEN total_dump_mib >= 1024.0 THEN 0
        WHEN avg_7d_delta_mib IS NULL OR avg_7d_delta_mib <= 0 THEN NULL
        ELSE CEIL((1024.0 - total_dump_mib) / avg_7d_delta_mib)::int
    END AS est_days_to_1gib,
    (backup_date_jst = MAX(backup_date_jst) OVER ()) AS is_latest
FROM with_growth
ORDER BY backup_date_jst DESC
