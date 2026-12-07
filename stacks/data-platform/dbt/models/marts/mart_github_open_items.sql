WITH latest AS (
    SELECT MAX(snapshot_date) AS snapshot_date
    FROM {{ source('raw', 'github_issues_prs') }}
)
SELECT
    i.snapshot_date,
    i.repo_name,
    i.number,
    i.repo_name || '#' || i.number::text AS item_key,
    COALESCE(i.item_type, 'issue') AS item_type,
    i.title,
    COALESCE(i.labels_csv, '') AS labels_csv,
    NULLIF((i.created_at)::text, '')::timestamptz AS created_at,
    NULLIF((i.updated_at)::text, '')::timestamptz AS updated_at,
    ROUND(
        GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - COALESCE(NULLIF((i.created_at)::text, '')::timestamptz, NOW()))) / 86400.0)::numeric,
        1
    ) AS days_open,
    i.html_url
FROM {{ source('raw', 'github_issues_prs') }} i
INNER JOIN latest l ON i.snapshot_date = l.snapshot_date
WHERE i.state = 'open'
ORDER BY days_open DESC, i.repo_name, i.number
