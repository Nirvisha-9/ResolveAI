-- contract: freshness (last_loaded_at, last_event_at)
SELECT MAX(loaded_at) AS last_loaded_at,
       MAX(order_ts)  AS last_event_at
FROM retailco.orders
WHERE loaded_at <= :as_of
