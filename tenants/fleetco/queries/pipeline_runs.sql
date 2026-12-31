-- contract: pipeline_run (run_id, pipeline, batch_day, status, started_at, finished_at, rows_in, rows_out)
SELECT CAST(job_id AS text) AS run_id,
       job_name      AS pipeline,
       partition_day AS batch_day,
       CASE state WHEN 'SUCCEEDED' THEN 'succeeded'
                  WHEN 'FAILED'    THEN 'failed'
                  ELSE 'running' END AS status,
       start_ts    AS started_at,
       end_ts      AS finished_at,
       records_in  AS rows_in,
       records_out AS rows_out
FROM fleetco.ingest_jobs
WHERE partition_day BETWEEN :start_day AND :end_day
  AND start_ts <= :as_of
ORDER BY start_ts
