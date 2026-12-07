WITH latest AS (
    SELECT MAX(snapshot_date) AS snapshot_date
    FROM {{ source('raw', 'github_repos') }}
),
base AS (
    SELECT
        r.snapshot_date,
        r.repo_name,
        r.full_name,
        COALESCE(r.is_private, FALSE) AS is_private,
        CASE WHEN COALESCE(r.is_private, FALSE) THEN 'private' ELSE 'public' END AS visibility,
        COALESCE(r.is_archived, FALSE) AS is_archived,
        COALESCE(r.is_fork, FALSE) AS is_fork,
        COALESCE(NULLIF(r.default_branch, ''), 'main') AS default_branch,
        COALESCE(NULLIF(r.primary_language, ''), 'None') AS primary_language,
        COALESCE(r.stargazers_count, 0)::integer AS stargazers_count,
        COALESCE(r.forks_count, 0)::integer AS forks_count,
        COALESCE(r.open_issues_count, 0)::integer AS open_issues_count,
        COALESCE(r.size_kb, 0)::integer AS size_kb,
        NULLIF((r.created_at)::text, '')::timestamptz AS created_at,
        NULLIF((r.updated_at)::text, '')::timestamptz AS updated_at,
        NULLIF((r.pushed_at)::text, '')::timestamptz AS pushed_at,
        r.html_url
    FROM {{ source('raw', 'github_repos') }} r
    INNER JOIN latest l ON r.snapshot_date = l.snapshot_date
)
SELECT
    snapshot_date,
    repo_name,
    full_name,
    is_private,
    visibility,
    is_archived,
    is_fork,
    default_branch,
    primary_language,
    stargazers_count,
    forks_count,
    open_issues_count,
    size_kb,
    created_at,
    updated_at,
    pushed_at,
    ROUND(
        GREATEST(0.0, EXTRACT(EPOCH FROM (NOW() - COALESCE(pushed_at, updated_at, NOW()))) / 86400.0)::numeric,
        1
    ) AS days_since_push,
    CASE
        WHEN is_archived THEN 'archived'
        WHEN pushed_at >= NOW() - INTERVAL '7 days' THEN 'active_7d'
        WHEN pushed_at >= NOW() - INTERVAL '30 days' THEN 'active_30d'
        WHEN pushed_at >= NOW() - INTERVAL '90 days' THEN 'stale_90d'
        ELSE 'dormant'
    END AS activity_status,
    html_url
FROM base
ORDER BY pushed_at DESC NULLS LAST, repo_name
