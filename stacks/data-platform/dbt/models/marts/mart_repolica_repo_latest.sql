WITH parsed AS (
    SELECT
        run_file,
        NULLIF((started_at_jst)::text, '')::timestamptz AS checked_at,
        repository,
        target,
        state,
        COALESCE(source_refs, 0)::int AS source_refs,
        COALESCE(target_refs, 0)::int AS target_refs,
        COALESCE(ref_diff, 0)::int AS ref_diff
    FROM {{ source("raw", "repolica_repo_states") }}
    WHERE NULLIF((started_at_jst)::text, '') IS NOT NULL
),
latest AS (
    SELECT MAX(checked_at) AS max_ts FROM parsed
)
SELECT
    p.repository || ':' || p.target AS repo_target_key,
    p.repository,
    p.target,
    p.state,
    p.source_refs,
    p.target_refs,
    p.ref_diff,
    p.checked_at,
    p.run_file
FROM parsed p
INNER JOIN latest l ON p.checked_at = l.max_ts
ORDER BY p.repository ASC, p.target ASC
