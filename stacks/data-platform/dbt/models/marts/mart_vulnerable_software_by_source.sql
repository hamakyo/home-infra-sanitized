WITH agg AS (
    SELECT
        snapshot_date::date AS snapshot_date,
        COALESCE(NULLIF(TRIM(source), ''), 'unknown') AS package_source,
        COUNT(*)::int AS package_count,
        COALESCE(SUM(vuln_count), 0)::int AS total_vulns,
        COUNT(*) FILTER (WHERE hosts_count >= 2)::int AS multi_host_packages
    FROM {{ source("raw", "fleet_vulnerable_software") }}
    GROUP BY snapshot_date::date, COALESCE(NULLIF(TRIM(source), ''), 'unknown')
)
SELECT
    snapshot_date::text || ':' || package_source AS source_day_key,
    snapshot_date,
    package_source,
    package_count,
    total_vulns,
    multi_host_packages,
    (snapshot_date = MAX(snapshot_date) OVER ()) AS is_latest
FROM agg
ORDER BY snapshot_date DESC, total_vulns DESC, package_source ASC
