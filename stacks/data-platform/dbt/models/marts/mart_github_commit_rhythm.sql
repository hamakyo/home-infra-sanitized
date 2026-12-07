WITH base AS (
    SELECT
        EXTRACT(ISODOW FROM (committed_at AT TIME ZONE 'Asia/Tokyo'))::int AS weekday_iso,
        EXTRACT(HOUR FROM (committed_at AT TIME ZONE 'Asia/Tokyo'))::int AS hour_jst
    FROM {{ source("raw", "github_commits") }}
    WHERE committed_at IS NOT NULL
),
agg AS (
    SELECT
        weekday_iso,
        hour_jst,
        COUNT(*)::int AS commits_count
    FROM base
    GROUP BY weekday_iso, hour_jst
)
SELECT
    weekday_iso::text || ':' || LPAD(hour_jst::text, 2, '0') AS rhythm_key,
    weekday_iso,
    CASE weekday_iso
        WHEN 1 THEN '1:Mon'
        WHEN 2 THEN '2:Tue'
        WHEN 3 THEN '3:Wed'
        WHEN 4 THEN '4:Thu'
        WHEN 5 THEN '5:Fri'
        WHEN 6 THEN '6:Sat'
        WHEN 7 THEN '7:Sun'
    END AS weekday_label,
    hour_jst,
    LPAD(hour_jst::text, 2, '0') || ':00' AS hour_label,
    commits_count
FROM agg
ORDER BY weekday_iso ASC, hour_jst ASC
