WITH all_dates AS (
    SELECT
        d,
        LEAD(d) OVER (ORDER BY d) AS next_snapshot_date
    FROM (
        SELECT DISTINCT snapshot_date::date AS d
        FROM {{ source("raw", "fleet_vulnerabilities") }}
    ) s
),
global_bounds AS (
    SELECT MAX(d) AS latest_snapshot_date
    FROM all_dates
),
latest_epss AS (
    SELECT DISTINCT ON (UPPER(TRIM(cve)))
        UPPER(TRIM(cve)) AS cve_norm,
        epss_probability::double precision AS epss_probability,
        epss_percentile::double precision AS epss_percentile
    FROM {{ source("raw", "epss_scores") }}
    ORDER BY UPPER(TRIM(cve)), snapshot_date::date DESC
),
kev_ids AS (
    SELECT DISTINCT UPPER(TRIM(cve_id)) AS cve_norm
    FROM {{ source("raw", "cisa_kev_catalog") }}
),
per_cve AS (
    SELECT
        v.cve,
        MIN(v.snapshot_date::date) AS first_seen_date,
        MAX(v.snapshot_date::date) AS last_seen_date,
        COUNT(DISTINCT v.snapshot_date::date)::int AS observed_days,
        MAX(v.hosts_count)::int AS max_hosts_count,
        MAX(v.cvss_score::double precision) AS cvss_score,
        MAX(v.epss_probability::double precision) AS fleet_epss_probability,
        BOOL_OR(COALESCE(v.cisa_known_exploit, FALSE)) AS fleet_cisa_known_exploit
    FROM {{ source("raw", "fleet_vulnerabilities") }} v
    GROUP BY v.cve
),
enriched AS (
    SELECT
        gb.latest_snapshot_date AS snapshot_date,
        p.cve,
        p.first_seen_date,
        p.last_seen_date,
        p.observed_days,
        (p.last_seen_date < gb.latest_snapshot_date) AS is_resolved,
        CASE
            WHEN p.last_seen_date < gb.latest_snapshot_date THEN ad.next_snapshot_date
            ELSE NULL
        END AS resolved_date,
        CASE
            WHEN p.last_seen_date < gb.latest_snapshot_date THEN (ad.next_snapshot_date - p.first_seen_date)::int
            ELSE NULL
        END AS mttr_days,
        CASE
            WHEN p.last_seen_date < gb.latest_snapshot_date THEN NULL
            ELSE (gb.latest_snapshot_date - p.first_seen_date)::int
        END AS open_age_days,
        p.max_hosts_count,
        p.cvss_score,
        COALESCE(p.fleet_epss_probability, e.epss_probability) AS epss_probability,
        e.epss_percentile,
        (COALESCE(p.fleet_cisa_known_exploit, FALSE) OR k.cve_norm IS NOT NULL) AS cisa_known_exploit
    FROM per_cve p
    CROSS JOIN global_bounds gb
    LEFT JOIN all_dates ad ON p.last_seen_date = ad.d
    LEFT JOIN kev_ids k ON UPPER(TRIM(p.cve)) = k.cve_norm
    LEFT JOIN latest_epss e ON UPPER(TRIM(p.cve)) = e.cve_norm
)
SELECT
    snapshot_date,
    cve,
    first_seen_date,
    last_seen_date,
    observed_days,
    is_resolved,
    CASE WHEN is_resolved THEN 'resolved' ELSE 'open' END AS lifecycle_status,
    resolved_date,
    mttr_days,
    open_age_days,
    cisa_known_exploit,
    epss_probability,
    epss_percentile,
    cvss_score,
    CASE
        WHEN cisa_known_exploit THEN 'kev'
        WHEN COALESCE(epss_probability, 0) >= 0.20 THEN 'high_epss'
        WHEN cvss_score >= 9.0 THEN 'critical'
        WHEN cvss_score >= 7.0 THEN 'high'
        WHEN max_hosts_count >= 2 THEN 'multi_host'
        ELSE 'standard'
    END AS priority_tier,
    max_hosts_count
FROM enriched
ORDER BY
    is_resolved ASC,
    cisa_known_exploit DESC,
    epss_probability DESC NULLS LAST,
    max_hosts_count DESC,
    cve
