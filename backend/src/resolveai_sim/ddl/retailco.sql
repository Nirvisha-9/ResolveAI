DROP SCHEMA IF EXISTS retailco CASCADE;
CREATE SCHEMA retailco;

-- What the shop system sent. Kept exactly as received, so it can be replayed.
CREATE TABLE retailco.orders_landing (
    landing_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_date  date        NOT NULL,
    payload     jsonb       NOT NULL,
    received_at timestamptz NOT NULL
);
CREATE INDEX ON retailco.orders_landing (batch_date);

CREATE TABLE retailco.pipeline_runs (
    run_id        text PRIMARY KEY,
    pipeline_name text        NOT NULL,
    batch_date    date        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('success', 'failed', 'running')),
    started_at    timestamptz NOT NULL,
    finished_at   timestamptz,
    rows_read     integer,
    rows_written  integer
);
CREATE INDEX ON retailco.pipeline_runs (batch_date);

CREATE TABLE retailco.pipeline_logs (
    log_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id    text        NOT NULL REFERENCES retailco.pipeline_runs,
    logged_at timestamptz NOT NULL,
    level     text        NOT NULL,
    message   text        NOT NULL
);
CREATE INDEX ON retailco.pipeline_logs (run_id);

-- What finance reads. order_id is deliberately not UNIQUE and amount_cents is
-- nullable: analytics tables often do not enforce either, which is how
-- duplicates and schema drift reach a report.
CREATE TABLE retailco.orders (
    row_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id     text        NOT NULL,
    customer_ref text        NOT NULL,
    order_ts     timestamptz NOT NULL,
    status       text        NOT NULL,
    amount_cents integer,
    run_id       text        NOT NULL,
    loaded_at    timestamptz NOT NULL
);
CREATE INDEX ON retailco.orders (order_ts);
CREATE INDEX ON retailco.orders (loaded_at);

-- One row per repair that was applied. The primary key makes a repeat impossible.
CREATE TABLE retailco.resolveai_repairs (
    action_id  uuid PRIMARY KEY,
    repair_no  bigint GENERATED ALWAYS AS IDENTITY,
    applied_at timestamptz NOT NULL
);
