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
kev_ids AS (
    SELECT DISTINCT UPPER(TRIM(cve_id)) AS cve_norm
    FROM {{ source("raw", "cisa_kev_catalog") }}
),
latest_epss AS (
    SELECT DISTINCT ON (UPPER(TRIM(cve)))
        UPPER(TRIM(cve)) AS cve_norm,
        epss_probability::double precision AS epss_probability,
        epss_percentile::double precision AS epss_percentile
    FROM {{ source("raw", "epss_scores") }}
    ORDER BY UPPER(TRIM(cve)), snapshot_date::date DESC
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
        (k.cve_norm IS NOT NULL) AS cisa_known_exploit,
        e.epss_probability,
        e.epss_percentile,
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
    LEFT JOIN kev_ids k
      ON NULLIF(UPPER(TRIM(COALESCE(a.cve_id, ''))), '') = k.cve_norm
    LEFT JOIN latest_epss e
      ON NULLIF(UPPER(TRIM(COALESCE(a.cve_id, ''))), '') = e.cve_norm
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
    l.cisa_known_exploit,
    l.epss_probability,
    l.epss_percentile,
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
         AND (
             l.severity IN ('critical', 'high')
             OR l.cisa_known_exploit
             OR COALESCE(l.epss_probability, 0) >= 0.20
         )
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
    l.cisa_known_exploit DESC,
    l.epss_probability DESC NULLS LAST,
    CASE l.severity
        WHEN 'critical' THEN 1
        WHEN 'high' THEN 2
        WHEN 'medium' THEN 3
        ELSE 4
    END,
    l.cvss_score DESC NULLS LAST,
    l.repo_name,
    l.alert_number
