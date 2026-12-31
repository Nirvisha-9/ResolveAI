-- contract: freshness (last_loaded_at, last_event_at)
SELECT MAX(ingested_at) AS last_loaded_at,
       MAX(occurred_at) AS last_event_at
FROM fleetco.delivery_events
WHERE ingested_at <= :as_of
