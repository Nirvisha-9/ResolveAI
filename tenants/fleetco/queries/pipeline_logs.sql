-- contract: log_line (logged_at, level, message)
SELECT ts AS logged_at, LOWER(severity) AS level, body AS message
FROM fleetco.ingest_job_logs
WHERE CAST(job_id AS text) = :run_id
ORDER BY ts, entry_id
