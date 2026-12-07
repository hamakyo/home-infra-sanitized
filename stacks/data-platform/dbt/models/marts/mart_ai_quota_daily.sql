WITH oc_daily AS (
    SELECT
        run_date_jst AS metric_date_jst,
        COUNT(*)::int AS opencode_runs,
        COUNT(*) FILTER (WHERE ok)::int AS opencode_ok_runs,
        COUNT(*) FILTER (WHERE used_fallback)::int AS opencode_fallback_runs,
        COALESCE(SUM(sakura_attempts_count), 0)::int AS opencode_sakura_calls,
        COALESCE(SUM(tokens_total), 0)::bigint AS opencode_tokens_total,
        COALESCE(SUM(tokens_input), 0)::bigint AS opencode_tokens_input,
        COALESCE(SUM(tokens_output), 0)::bigint AS opencode_tokens_output,
        COALESCE(SUM(tokens_reasoning), 0)::bigint AS opencode_tokens_reasoning,
        ROUND(AVG(duration_sec)::numeric, 2) AS opencode_avg_duration_sec
    FROM {{ ref("mart_ai_llm_runs") }}
    GROUP BY run_date_jst
),
dwh_src AS (
    SELECT
        run_file,
        NULLIF((started_at_jst)::text, '')::timestamptz AS started_at,
        (NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date AS metric_date_jst,
        status,
        COALESCE(duration_sec, 0)::double precision AS duration_sec,
        COALESCE(dbt_pass, 0)::int AS dbt_pass,
        COALESCE(dbt_warn, 0)::int AS dbt_warn,
        COALESCE(dbt_fail, 0)::int AS dbt_fail,
        COALESCE(rag_embedded_new, 0)::int AS rag_embedded_new,
        COALESCE(rag_skipped_cached, 0)::int AS rag_skipped_cached,
        COALESCE(rag_embedding_api_calls, 0)::int AS rag_embedding_api_calls,
        COALESCE(rag_redactions_applied, 0)::int AS rag_redactions_applied,
        ROW_NUMBER() OVER (
            PARTITION BY (NULLIF((started_at_jst)::text, '')::timestamptz AT TIME ZONE 'Asia/Tokyo')::date
            ORDER BY NULLIF((started_at_jst)::text, '')::timestamptz DESC
        ) AS rn_day
    FROM {{ source("raw", "dwh_pipeline_runs") }}
    WHERE NULLIF((started_at_jst)::text, '') IS NOT NULL
),
dwh_daily AS (
    SELECT
        metric_date_jst,
        COUNT(*)::int AS dwh_runs,
        ROUND(AVG(duration_sec)::numeric, 2) AS dwh_avg_duration_sec,
        COALESCE(SUM(rag_embedding_api_calls), 0)::int AS rag_embedding_api_calls,
        COALESCE(SUM(rag_embedded_new), 0)::int AS rag_embedded_new,
        COALESCE(SUM(rag_skipped_cached), 0)::int AS rag_skipped_cached,
        COALESCE(SUM(rag_redactions_applied), 0)::int AS rag_redactions_applied,
        MAX(dbt_pass) FILTER (WHERE rn_day = 1)::int AS dbt_pass_latest,
        MAX(dbt_warn) FILTER (WHERE rn_day = 1)::int AS dbt_warn_latest,
        MAX(dbt_fail) FILTER (WHERE rn_day = 1)::int AS dbt_fail_latest
    FROM dwh_src
    GROUP BY metric_date_jst
),
joined AS (
    SELECT
        COALESCE(o.metric_date_jst, d.metric_date_jst) AS metric_date_jst,
        TO_CHAR(COALESCE(o.metric_date_jst, d.metric_date_jst), 'YYYY-MM') AS month_jst,
        COALESCE(o.opencode_runs, 0) AS opencode_runs,
        COALESCE(o.opencode_ok_runs, 0) AS opencode_ok_runs,
        COALESCE(o.opencode_fallback_runs, 0) AS opencode_fallback_runs,
        COALESCE(o.opencode_sakura_calls, 0) AS opencode_sakura_calls,
        COALESCE(o.opencode_tokens_total, 0) AS opencode_tokens_total,
        COALESCE(o.opencode_tokens_input, 0) AS opencode_tokens_input,
        COALESCE(o.opencode_tokens_output, 0) AS opencode_tokens_output,
        COALESCE(o.opencode_tokens_reasoning, 0) AS opencode_tokens_reasoning,
        o.opencode_avg_duration_sec,
        COALESCE(d.dwh_runs, 0) AS dwh_runs,
        d.dwh_avg_duration_sec,
        COALESCE(d.rag_embedding_api_calls, 0) AS rag_embedding_api_calls,
        COALESCE(d.rag_embedded_new, 0) AS rag_embedded_new,
        COALESCE(d.rag_skipped_cached, 0) AS rag_skipped_cached,
        CASE
            WHEN (COALESCE(d.rag_embedded_new, 0) + COALESCE(d.rag_skipped_cached, 0)) > 0
            THEN ROUND(
                (COALESCE(d.rag_skipped_cached, 0)::numeric
                 / (COALESCE(d.rag_embedded_new, 0) + COALESCE(d.rag_skipped_cached, 0)) * 100.0),
                1
            )
            ELSE NULL
        END AS rag_cache_hit_pct,
        COALESCE(d.rag_redactions_applied, 0) AS rag_redactions_applied,
        d.dbt_pass_latest,
        d.dbt_warn_latest,
        d.dbt_fail_latest,
        (COALESCE(o.opencode_sakura_calls, 0) + COALESCE(d.rag_embedding_api_calls, 0))::int AS total_sakura_api_calls
    FROM oc_daily o
    FULL OUTER JOIN dwh_daily d
        ON o.metric_date_jst = d.metric_date_jst
),
with_mtd AS (
    SELECT
        *,
        SUM(total_sakura_api_calls) OVER (
            PARTITION BY month_jst
            ORDER BY metric_date_jst
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        )::int AS mtd_sakura_api_calls
    FROM joined
)
SELECT
    metric_date_jst,
    month_jst,
    opencode_runs,
    opencode_ok_runs,
    opencode_fallback_runs,
    opencode_sakura_calls,
    opencode_tokens_total,
    opencode_tokens_input,
    opencode_tokens_output,
    opencode_tokens_reasoning,
    opencode_avg_duration_sec,
    dwh_runs,
    dwh_avg_duration_sec,
    rag_embedding_api_calls,
    rag_embedded_new,
    rag_skipped_cached,
    rag_cache_hit_pct,
    rag_redactions_applied,
    dbt_pass_latest,
    dbt_warn_latest,
    dbt_fail_latest,
    total_sakura_api_calls,
    mtd_sakura_api_calls,
    ROUND((mtd_sakura_api_calls::numeric / 3000.0 * 100.0), 2) AS mtd_sakura_quota_pct,
    (metric_date_jst = MAX(metric_date_jst) OVER ()) AS is_latest
FROM with_mtd
ORDER BY metric_date_jst DESC
