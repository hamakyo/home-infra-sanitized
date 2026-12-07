WITH commits_daily AS (
    SELECT
        NULLIF(commit_date_jst, '')::date AS activity_date_jst,
        COUNT(*)::bigint AS commits_count,
        COUNT(DISTINCT repo_name)::bigint AS active_repos_count
    FROM {{ source('raw', 'github_commits') }}
    WHERE NULLIF(commit_date_jst, '') IS NOT NULL
    GROUP BY 1
),
merged_prs_dedup AS (
    SELECT DISTINCT ON (repo_name, number)
        repo_name,
        number,
        (NULLIF((merged_at)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS merged_date_jst
    FROM {{ source('raw', 'github_issues_prs') }}
    WHERE COALESCE(is_merged, FALSE)
      AND NULLIF((merged_at)::text, '') IS NOT NULL
    ORDER BY repo_name, number, snapshot_date DESC
),
prs_daily AS (
    SELECT
        merged_date_jst AS activity_date_jst,
        COUNT(*)::bigint AS merged_prs_count
    FROM merged_prs_dedup
    WHERE merged_date_jst IS NOT NULL
    GROUP BY 1
),
dates AS (
    SELECT activity_date_jst FROM commits_daily
    UNION
    SELECT activity_date_jst FROM prs_daily
)
SELECT
    d.activity_date_jst,
    COALESCE(c.commits_count, 0)::bigint AS commits_count,
    COALESCE(c.active_repos_count, 0)::bigint AS active_repos_count,
    COALESCE(p.merged_prs_count, 0)::bigint AS merged_prs_count
FROM dates d
LEFT JOIN commits_daily c ON d.activity_date_jst = c.activity_date_jst
LEFT JOIN prs_daily p ON d.activity_date_jst = p.activity_date_jst
ORDER BY d.activity_date_jst DESC
