-- contract: pipeline_run (run_id, pipeline, batch_day, status, started_at, finished_at, rows_in, rows_out)
SELECT run_id,
       pipeline_name AS pipeline,
       batch_date    AS batch_day,
       CASE status WHEN 'success' THEN 'succeeded'
                   WHEN 'failed'  THEN 'failed'
                   ELSE 'running' END AS status,
       started_at,
       finished_at,
       rows_read    AS rows_in,
       rows_written AS rows_out
FROM retailco.pipeline_runs
WHERE batch_date BETWEEN :start_day AND :end_day
  AND started_at <= :as_of
ORDER BY started_at
