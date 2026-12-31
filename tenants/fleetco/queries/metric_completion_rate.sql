-- contract: metric_point (day, value, sample_size)
SELECT d.day,
       CAST(COUNT(*) FILTER (WHERE e.event_type = 'delivered') AS double precision)
         / NULLIF(COUNT(*) FILTER (WHERE e.event_type = 'dispatched'), 0) AS value,
       COUNT(e.row_id) AS sample_size
FROM (
    SELECT CAST(g AS date) AS day
    FROM generate_series(CAST(:start_day AS timestamp), CAST(:end_day AS timestamp), INTERVAL '1 day') AS g
) AS d
LEFT JOIN fleetco.delivery_events AS e ON e.partition_day = d.day
GROUP BY d.day
ORDER BY d.day
