-- Removes one New York business day from reporting. The landing table is not touched.
DELETE FROM retailco.orders
WHERE order_ts >= (CAST(:day AS timestamp) AT TIME ZONE :tz)
  AND order_ts <  ((CAST(:day AS timestamp) + INTERVAL '1 day') AT TIME ZONE :tz)
