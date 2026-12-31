-- contract: reconciliation (day, source_rows, loaded_rows, distinct_keys, missing_required)
WITH days AS (
    SELECT CAST(g AS date) AS day
    FROM generate_series(CAST(:start_day AS timestamp), CAST(:end_day AS timestamp), INTERVAL '1 day') AS g
),
src AS (
    SELECT partition_day AS day, COUNT(*) AS source_rows
    FROM fleetco.event_landing
    WHERE partition_day BETWEEN :start_day AND :end_day
    GROUP BY partition_day
),
loaded AS (
    SELECT partition_day AS day,
           COUNT(*) AS loaded_rows,
           COUNT(DISTINCT event_key) AS distinct_keys,
           COUNT(*) FILTER (WHERE event_type IS NULL) AS missing_required
    FROM fleetco.delivery_events
    WHERE partition_day BETWEEN :start_day AND :end_day
    GROUP BY partition_day
)
SELECT days.day,
       COALESCE(src.source_rows, 0)         AS source_rows,
       COALESCE(loaded.loaded_rows, 0)      AS loaded_rows,
       COALESCE(loaded.distinct_keys, 0)    AS distinct_keys,
       COALESCE(loaded.missing_required, 0) AS missing_required
FROM days
LEFT JOIN src    ON src.day = days.day
LEFT JOIN loaded ON loaded.day = days.day
ORDER BY days.day
