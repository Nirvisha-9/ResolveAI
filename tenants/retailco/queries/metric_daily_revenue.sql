-- contract: metric_point (day, value, sample_size)
-- generate_series makes a day with no rows visible. A plain GROUP BY would
-- silently omit it, which is exactly the case we need to detect.
SELECT d.day,
       CAST(SUM(o.amount_cents) FILTER (WHERE o.status = 'completed') AS double precision) / 100 AS value,
       COUNT(o.row_id) AS sample_size
FROM (
    SELECT CAST(g AS date) AS day
    FROM generate_series(CAST(:start_day AS timestamp), CAST(:end_day AS timestamp), INTERVAL '1 day') AS g
) AS d
LEFT JOIN retailco.orders AS o
       ON o.order_ts >= (CAST(d.day AS timestamp) AT TIME ZONE :tz)
      AND o.order_ts <  (CAST(d.day + 1 AS timestamp) AT TIME ZONE :tz)
GROUP BY d.day
ORDER BY d.day
