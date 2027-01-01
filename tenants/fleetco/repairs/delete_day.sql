-- Removes one partition day from reporting. The landing table is not touched.
DELETE FROM fleetco.delivery_events
WHERE partition_day = :day
