WITH recent_dates AS (
    SELECT DISTINCT snapshot_date::date AS d
    FROM {{ source("raw", "fleet_vulnerable_software") }}
    ORDER BY d DESC
    LIMIT 2
),
bounds AS (
    SELECT
        MAX(d) AS latest_date,
        CASE WHEN COUNT(*) >= 2 THEN MIN(d) ELSE NULL END AS prev_date
    FROM recent_dates
),
latest AS (
    SELECT
        s.snapshot_date::date AS snapshot_date,
        s.software_id::bigint AS software_id,
        s.name AS software_name,
        s.version AS software_version,
        s.source AS package_source,
        s.hosts_count::int AS hosts_count,
        s.vuln_count::int AS vuln_count,
        s.top_cve
    FROM {{ source("raw", "fleet_vulnerable_software") }} s
    INNER JOIN bounds b ON s.snapshot_date::date = b.latest_date
),
prev AS (
    SELECT
        s.software_id::bigint AS software_id,
        s.hosts_count::int AS hosts_count,
        s.vuln_count::int AS vuln_count
    FROM {{ source("raw", "fleet_vulnerable_software") }} s
    INNER JOIN bounds b ON b.prev_date IS NOT NULL AND s.snapshot_date::date = b.prev_date
)
SELECT
    l.snapshot_date,
    b.prev_date AS prev_snapshot_date,
    l.software_id,
    l.software_name,
    l.software_version,
    l.package_source,
    l.hosts_count,
    COALESCE(p.hosts_count, 0) AS prev_hosts_count,
    l.hosts_count - COALESCE(p.hosts_count, 0) AS hosts_delta,
    l.vuln_count,
    COALESCE(p.vuln_count, 0) AS prev_vuln_count,
    l.vuln_count - COALESCE(p.vuln_count, 0) AS vuln_delta,
    l.top_cve,
    CASE
        WHEN b.prev_date IS NULL THEN 'baseline'
        WHEN p.software_id IS NULL THEN 'new'
        WHEN l.vuln_count > p.vuln_count OR l.hosts_count > p.hosts_count THEN 'worsened'
        ELSE 'unchanged'
    END AS delta_status,
    CASE
        WHEN b.prev_date IS NOT NULL
         AND (p.software_id IS NULL OR l.vuln_count > p.vuln_count OR l.hosts_count > p.hosts_count)
        THEN TRUE
        ELSE FALSE
    END AS is_actionable_delta
FROM latest l
CROSS JOIN bounds b
LEFT JOIN prev p ON l.software_id = p.software_id
ORDER BY
    is_actionable_delta DESC,
    l.hosts_count DESC,
    l.vuln_count DESC,
    l.software_name
