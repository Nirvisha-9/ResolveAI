DROP SCHEMA IF EXISTS fleetco CASCADE;
CREATE SCHEMA fleetco;

CREATE TABLE fleetco.event_landing (
    landing_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    partition_day date        NOT NULL,
    payload       jsonb       NOT NULL,
    received_at   timestamptz NOT NULL
);
CREATE INDEX ON fleetco.event_landing (partition_day);

CREATE TABLE fleetco.ingest_jobs (
    job_id        bigint PRIMARY KEY,
    job_name      text        NOT NULL,
    partition_day date        NOT NULL,
    state         text        NOT NULL CHECK (state IN ('SUCCEEDED', 'FAILED', 'RUNNING')),
    start_ts      timestamptz NOT NULL,
    end_ts        timestamptz,
    records_in    integer,
    records_out   integer
);
CREATE INDEX ON fleetco.ingest_jobs (partition_day);

CREATE TABLE fleetco.ingest_job_logs (
    entry_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id   bigint      NOT NULL REFERENCES fleetco.ingest_jobs,
    ts       timestamptz NOT NULL,
    severity text        NOT NULL,
    body     text        NOT NULL
);
CREATE INDEX ON fleetco.ingest_job_logs (job_id);

-- One row per event, not per delivery: a delivery has a dispatched event and
-- then either a delivered or an attempt_failed event.
CREATE TABLE fleetco.delivery_events (
    row_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_key     text        NOT NULL,
    delivery_ref  text        NOT NULL,
    depot         text        NOT NULL,
    event_type    text,
    occurred_at   timestamptz NOT NULL,
    partition_day date        NOT NULL,
    job_id        bigint      NOT NULL,
    ingested_at   timestamptz NOT NULL
);
CREATE INDEX ON fleetco.delivery_events (partition_day);
CREATE INDEX ON fleetco.delivery_events (ingested_at);

-- One row per repair that was applied. The primary key makes a repeat impossible.
CREATE TABLE fleetco.resolveai_repairs (
    action_id  uuid PRIMARY KEY,
    repair_no  bigint GENERATED ALWAYS AS IDENTITY,
    applied_at timestamptz NOT NULL
);
