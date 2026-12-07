SELECT
    snapshot_date,
    repo_name,
    COUNT(*)::int AS open_alerts,
    COUNT(*) FILTER (WHERE severity = 'critical')::int AS critical_count,
    COUNT(*) FILTER (WHERE severity = 'high')::int AS high_count,
    COUNT(*) FILTER (WHERE severity = 'medium')::int AS medium_count,
    COUNT(*) FILTER (WHERE severity = 'low')::int AS low_count,
    COUNT(*) FILTER (WHERE is_actionable_delta)::int AS new_critical_high_count,
    STRING_AGG(DISTINCT package_ecosystem, ', ' ORDER BY package_ecosystem) AS ecosystems
FROM {{ ref("mart_github_dependabot_delta") }}
GROUP BY snapshot_date, repo_name
ORDER BY critical_count DESC, high_count DESC, open_alerts DESC, repo_name
