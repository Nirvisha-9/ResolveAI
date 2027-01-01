-- Loads the partition again from exactly what the source sent.
-- A negative job_id marks rows written by a repair.
INSERT INTO fleetco.delivery_events
    (event_key, delivery_ref, depot, event_type, occurred_at, partition_day, job_id, ingested_at)
SELECT payload ->> 'event_key',
       payload ->> 'delivery_ref',
       payload ->> 'depot',
       payload ->> 'event_type',
       CAST(payload ->> 'occurred_at' AS timestamptz),
       partition_day,
       -CAST(:repair_no AS bigint),
       :loaded_at
FROM fleetco.event_landing
WHERE partition_day = :day
