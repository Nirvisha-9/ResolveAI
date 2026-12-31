-- contract: log_line (logged_at, level, message)
SELECT logged_at, LOWER(level) AS level, message
FROM retailco.pipeline_logs
WHERE run_id = :run_id
ORDER BY logged_at, log_id
