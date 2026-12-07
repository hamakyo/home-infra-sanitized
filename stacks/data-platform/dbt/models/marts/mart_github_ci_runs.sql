SELECT
    run_id,
    repo_name,
    COALESCE(NULLIF(workflow_name, ''), 'workflow') AS workflow_name,
    COALESCE(event, '') AS event,
    COALESCE(status, '') AS status,
    COALESCE(NULLIF(conclusion, ''), status, 'unknown') AS conclusion,
    (COALESCE(conclusion, '') = 'success') AS is_success,
    (COALESCE(conclusion, '') IN ('failure', 'timed_out', 'startup_failure')) AS is_failure,
    COALESCE(head_branch, '') AS head_branch,
    NULLIF((created_at)::text, '')::timestamptz AS created_at,
    (NULLIF((created_at)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo') AS created_at_jst,
    COALESCE(duration_sec, 0.0)::double precision AS duration_sec,
    html_url
FROM {{ source('raw', 'github_workflow_runs') }}
ORDER BY created_at DESC NULLS LAST, run_id DESC
