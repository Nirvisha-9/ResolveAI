-- Loads the day again from exactly what the source sent.
INSERT INTO retailco.orders (order_id, customer_ref, order_ts, status, amount_cents, run_id, loaded_at)
SELECT payload ->> 'order_id',
       payload ->> 'customer_ref',
       CAST(payload ->> 'order_ts' AS timestamptz),
       payload ->> 'status',
       CAST(payload ->> 'amount_cents' AS integer),
       'repair-' || CAST(:repair_no AS text),
       :loaded_at
FROM retailco.orders_landing
WHERE batch_date = :day
