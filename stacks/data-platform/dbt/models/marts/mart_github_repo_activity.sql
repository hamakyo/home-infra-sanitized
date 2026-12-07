WITH commits_agg AS (
    SELECT
        repo_name,
        COUNT(*) FILTER (WHERE NULLIF((committed_at)::text, '')::timestamptz >= NOW() - INTERVAL '7 days')::bigint AS commits_7d,
        COUNT(*) FILTER (WHERE NULLIF((committed_at)::text, '')::timestamptz >= NOW() - INTERVAL '30 days')::bigint AS commits_30d
    FROM {{ source('raw', 'github_commits') }}
    GROUP BY repo_name
),
merged_prs_dedup AS (
    SELECT DISTINCT ON (repo_name, number)
        repo_name,
        number,
        NULLIF((merged_at)::text, '')::timestamptz AS merged_at
    FROM {{ source('raw', 'github_issues_prs') }}
    WHERE COALESCE(is_merged, FALSE)
      AND NULLIF((merged_at)::text, '') IS NOT NULL
    ORDER BY repo_name, number, snapshot_date DESC
),
prs_agg AS (
    SELECT
        repo_name,
        COUNT(*) FILTER (WHERE merged_at >= NOW() - INTERVAL '30 days')::bigint AS merged_prs_30d
    FROM merged_prs_dedup
    GROUP BY repo_name
),
open_agg AS (
    SELECT
        repo_name,
        COUNT(*) FILTER (WHERE item_type = 'issue')::bigint AS open_issues,
        COUNT(*) FILTER (WHERE item_type = 'pr')::bigint AS open_prs
    FROM {{ ref('mart_github_open_items') }}
    GROUP BY repo_name
),
ci_agg AS (
    SELECT
        repo_name,
        COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days' AND status = 'completed')::bigint AS ci_runs_30d,
        COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days' AND is_success)::bigint AS ci_success_30d,
        ROUND(AVG(duration_sec) FILTER (WHERE created_at >= NOW() - INTERVAL '30 days' AND status = 'completed')::numeric, 1) AS ci_avg_duration_sec_30d
    FROM {{ ref('mart_github_ci_runs') }}
    GROUP BY repo_name
),
traffic_agg AS (
    SELECT
        repo_name,
        COALESCE(SUM(views_count) FILTER (WHERE metric_date >= (NOW() AT TIME ZONE 'Asia/Tokyo')::date - 14), 0)::bigint AS views_14d,
        COALESCE(SUM(clones_count) FILTER (WHERE metric_date >= (NOW() AT TIME ZONE 'Asia/Tokyo')::date - 14), 0)::bigint AS clones_14d
    FROM {{ ref('mart_github_traffic_daily') }}
    GROUP BY repo_name
)
SELECT
    r.repo_name,
    r.visibility,
    r.primary_language,
    r.activity_status,
    r.days_since_push,
    r.stargazers_count,
    r.forks_count,
    COALESCE(c.commits_7d, 0)::bigint AS commits_7d,
    COALESCE(c.commits_30d, 0)::bigint AS commits_30d,
    COALESCE(p.merged_prs_30d, 0)::bigint AS merged_prs_30d,
    COALESCE(o.open_issues, 0)::bigint AS open_issues,
    COALESCE(o.open_prs, 0)::bigint AS open_prs,
    COALESCE(ci.ci_runs_30d, 0)::bigint AS ci_runs_30d,
    CASE
        WHEN COALESCE(ci.ci_runs_30d, 0) = 0 THEN NULL
        ELSE ROUND((ci.ci_success_30d::numeric / ci.ci_runs_30d::numeric) * 100.0, 1)
    END AS ci_success_rate_pct,
    ci.ci_avg_duration_sec_30d,
    COALESCE(t.views_14d, 0)::bigint AS views_14d,
    COALESCE(t.clones_14d, 0)::bigint AS clones_14d,
    r.html_url
FROM {{ ref('mart_github_repos') }} r
LEFT JOIN commits_agg c ON r.repo_name = c.repo_name
LEFT JOIN prs_agg p ON r.repo_name = p.repo_name
LEFT JOIN open_agg o ON r.repo_name = o.repo_name
LEFT JOIN ci_agg ci ON r.repo_name = ci.repo_name
LEFT JOIN traffic_agg t ON r.repo_name = t.repo_name
ORDER BY COALESCE(c.commits_30d, 0) DESC, r.days_since_push ASC, r.repo_name
