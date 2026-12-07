WITH latest_date AS (
    SELECT MAX(snapshot_date::date) AS d
    FROM {{ source("raw", "github_issues_prs") }}
),
prs AS (
    SELECT
        p.repo_name,
        p.number::int AS pr_number,
        p.title,
        p.created_at::timestamptz AS created_at,
        p.merged_at::timestamptz AS merged_at,
        (p.merged_at::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS merged_date_jst,
        ROUND(
            GREATEST(0::numeric, (EXTRACT(EPOCH FROM (p.merged_at::timestamptz - p.created_at::timestamptz)) / 3600.0)::numeric),
            2
        ) AS lead_time_hours,
        p.html_url
    FROM {{ source("raw", "github_issues_prs") }} p
    INNER JOIN latest_date l ON p.snapshot_date::date = l.d
    WHERE p.item_type = 'pr'
      AND COALESCE(p.is_merged, FALSE) IS TRUE
      AND p.created_at IS NOT NULL
      AND p.merged_at IS NOT NULL
)
SELECT
    repo_name || '#' || pr_number::text AS pr_key,
    repo_name,
    pr_number,
    title,
    created_at,
    merged_at,
    merged_date_jst,
    lead_time_hours,
    CASE
        WHEN lead_time_hours < 1 THEN '< 1h'
        WHEN lead_time_hours < 6 THEN '1-6h'
        WHEN lead_time_hours < 24 THEN '6-24h'
        WHEN lead_time_hours < 168 THEN '1-7d'
        ELSE '7d+'
    END AS lead_time_bucket,
    html_url
FROM prs
ORDER BY merged_at DESC
