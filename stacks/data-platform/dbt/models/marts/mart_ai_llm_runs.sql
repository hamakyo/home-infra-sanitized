SELECT
    run_file,
    job_name,
    NULLIF((started_at_jst)::text, '')::timestamptz AS started_at,
    (NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS run_date_jst,
    TO_CHAR(NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo', 'YYYY-MM') AS month_jst,
    COALESCE(ok, FALSE) AS ok,
    COALESCE(model_used, 'unknown') AS model_used,
    COALESCE(is_sakura_primary, FALSE) AS is_sakura_primary,
    COALESCE(used_fallback, FALSE) AS used_fallback,
    COALESCE(attempts_count, 1)::int AS attempts_count,
    COALESCE(sakura_attempts_count, 0)::int AS sakura_attempts_count,
    ROUND(COALESCE(duration_sec, 0)::numeric, 2) AS duration_sec,
    COALESCE(tokens_total, 0)::bigint AS tokens_total,
    COALESCE(tokens_input, 0)::bigint AS tokens_input,
    COALESCE(tokens_output, 0)::bigint AS tokens_output,
    COALESCE(tokens_reasoning, 0)::bigint AS tokens_reasoning,
    COALESCE(cost_usd, 0)::double precision AS cost_usd,
    COALESCE(discord_status, '') AS discord_status
FROM {{ source("raw", "opencode_job_runs") }}
WHERE NULLIF((started_at_jst)::text, '') IS NOT NULL
ORDER BY started_at DESC
