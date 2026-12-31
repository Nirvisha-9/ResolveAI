-- contract: reconciliation (day, source_rows, loaded_rows, distinct_keys, missing_required)
-- Compares what the source sent (landing) with what reporting reads (orders).
WITH days AS (
    SELECT CAST(g AS date) AS day
    FROM generate_series(CAST(:start_day AS timestamp), CAST(:end_day AS timestamp), INTERVAL '1 day') AS g
),
src AS (
    SELECT batch_date AS day, COUNT(*) AS source_rows
    FROM retailco.orders_landing
    WHERE batch_date BETWEEN :start_day AND :end_day
    GROUP BY batch_date
),
loaded AS (
    SELECT CAST(order_ts AT TIME ZONE :tz AS date) AS day,
           COUNT(*) AS loaded_rows,
           COUNT(DISTINCT order_id) AS distinct_keys,
           COUNT(*) FILTER (WHERE amount_cents IS NULL) AS missing_required
    FROM retailco.orders
    WHERE order_ts >= (CAST(:start_day AS timestamp) AT TIME ZONE :tz)
      AND order_ts <  ((CAST(:end_day AS timestamp) + INTERVAL '1 day') AT TIME ZONE :tz)
    GROUP BY 1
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
