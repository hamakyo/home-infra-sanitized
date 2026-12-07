SELECT
    NULLIF(metric_date, '')::date AS metric_date,
    repo_name,
    COALESCE(views_count, 0)::integer AS views_count,
    COALESCE(views_uniques, 0)::integer AS views_uniques,
    COALESCE(clones_count, 0)::integer AS clones_count,
    COALESCE(clones_uniques, 0)::integer AS clones_uniques
FROM {{ source('raw', 'github_traffic_daily') }}
WHERE NULLIF(metric_date, '') IS NOT NULL
ORDER BY metric_date DESC, views_count DESC, repo_name
