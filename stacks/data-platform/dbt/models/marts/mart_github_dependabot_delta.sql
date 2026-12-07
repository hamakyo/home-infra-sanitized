WITH recent_dates AS (
    SELECT DISTINCT snapshot_date::date AS d
    FROM {{ source("raw", "github_dependabot_alerts") }}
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
        a.snapshot_date::date AS snapshot_date,
        a.repo_name,
        a.alert_number::int AS alert_number,
        a.repo_name || '#' || a.alert_number::text AS alert_key,
        LOWER(COALESCE(NULLIF(a.severity, ''), 'low')) AS severity,
        a.cvss_score::double precision AS cvss_score,
        a.ghsa_id,
        a.cve_id,
        a.package_ecosystem,
        a.package_name,
        a.manifest_path,
        a.vulnerable_version_range,
        a.first_patched_version,
        a.summary,
        a.html_url,
        NULLIF((a.created_at)::text, '')::timestamptz AS created_at
    FROM {{ source("raw", "github_dependabot_alerts") }} a
    INNER JOIN bounds b ON a.snapshot_date::date = b.latest_date
    WHERE LOWER(COALESCE(a.state, 'open')) = 'open'
),
prev AS (
    SELECT
        a.repo_name,
        a.alert_number::int AS alert_number
    FROM {{ source("raw", "github_dependabot_alerts") }} a
    INNER JOIN bounds b ON b.prev_date IS NOT NULL AND a.snapshot_date::date = b.prev_date
    WHERE LOWER(COALESCE(a.state, 'open')) = 'open'
)
SELECT
    l.snapshot_date,
    b.prev_date AS prev_snapshot_date,
    l.alert_key,
    l.repo_name,
    l.alert_number,
    l.severity,
    l.cvss_score,
    l.ghsa_id,
    l.cve_id,
    l.package_ecosystem,
    l.package_name,
    l.manifest_path,
    l.vulnerable_version_range,
    l.first_patched_version,
    l.summary,
    l.html_url,
    l.created_at,
    CASE
        WHEN b.prev_date IS NULL THEN 'baseline'
        WHEN p.alert_number IS NULL THEN 'new'
        ELSE 'unchanged'
    END AS delta_status,
    CASE
        WHEN b.prev_date IS NOT NULL
         AND p.alert_number IS NULL
         AND l.severity IN ('critical', 'high')
        THEN TRUE
        ELSE FALSE
    END AS is_actionable_delta
FROM latest l
CROSS JOIN bounds b
LEFT JOIN prev p
  ON l.repo_name = p.repo_name
 AND l.alert_number = p.alert_number
ORDER BY
    is_actionable_delta DESC,
    CASE l.severity
        WHEN 'critical' THEN 1
        WHEN 'high' THEN 2
        WHEN 'medium' THEN 3
        ELSE 4
    END,
    l.cvss_score DESC NULLS LAST,
    l.repo_name,
    l.alert_number
