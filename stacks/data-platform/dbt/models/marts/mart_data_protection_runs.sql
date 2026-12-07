WITH db_runs AS (
    SELECT
        'b2_infra_db'::text AS system_key,
        'DB B2 (restic)'::text AS system_label,
        run_file,
        started_at,
        (started_at AT TIME ZONE 'Asia/Tokyo')::date AS run_date_jst,
        mode,
        status,
        ROUND(COALESCE(duration_sec, 0)::numeric, 1) AS duration_sec,
        ROUND((COALESCE(total_dump_bytes, 0)::numeric / 1073741824.0), 3) AS volume_gib,
        COALESCE(db_count, 0)::bigint AS item_count,
        COALESCE(error_message, snapshot_id, '') AS message
    FROM {{ ref("stg_backup_runs") }}
    WHERE started_at IS NOT NULL
),
fs_runs AS (
    SELECT
        'b2_fileserver_important'::text AS system_key,
        'Fileserver B2 (restic)'::text AS system_label,
        run_file,
        NULLIF((started_at_jst)::text, '')::timestamptz AS started_at,
        (NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS run_date_jst,
        mode,
        status,
        ROUND(COALESCE(duration_sec, 0)::numeric, 1) AS duration_sec,
        ROUND((COALESCE(source_bytes, 0)::numeric / 1073741824.0), 3) AS volume_gib,
        COALESCE(file_count, 0)::bigint AS item_count,
        COALESCE(message, snapshot_id, '') AS message
    FROM {{ source("raw", "fileserver_backup_runs") }}
    WHERE NULLIF((started_at_jst)::text, '') IS NOT NULL
),
rep_runs AS (
    SELECT
        'repolica_gitlab_mirror'::text AS system_key,
        'Repolica (GitHub->GitLab)'::text AS system_label,
        run_file,
        NULLIF((started_at_jst)::text, '')::timestamptz AS started_at,
        (NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS run_date_jst,
        mode,
        status,
        ROUND(COALESCE(duration_sec, 0)::numeric, 1) AS duration_sec,
        0::numeric AS volume_gib,
        COALESCE(healthy_repos, 0)::bigint AS item_count,
        COALESCE(message, '') AS message
    FROM {{ source("raw", "repolica_runs") }}
    WHERE NULLIF((started_at_jst)::text, '') IS NOT NULL
)
SELECT
    system_key || ':' || run_file AS protection_run_key,
    system_key,
    system_label,
    run_file,
    started_at,
    run_date_jst,
    mode,
    status,
    duration_sec,
    volume_gib,
    item_count,
    message
FROM (
    SELECT * FROM db_runs
    UNION ALL
    SELECT * FROM fs_runs
    UNION ALL
    SELECT * FROM rep_runs
) u
ORDER BY started_at DESC
