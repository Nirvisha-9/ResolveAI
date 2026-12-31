-- Answer key. Only the owner and resolveai_eval can read it.
CREATE SCHEMA IF NOT EXISTS eval_private;

CREATE TABLE IF NOT EXISTS eval_private.scenario_labels (
    tenant_id     text PRIMARY KEY,  -- one active scenario per tenant
    scenario      text        NOT NULL,
    seed          integer     NOT NULL,
    severity      double precision NOT NULL,
    affected_days date[]      NOT NULL,
    as_of         timestamptz NOT NULL
);

GRANT USAGE ON SCHEMA eval_private TO resolveai_eval;
GRANT SELECT ON eval_private.scenario_labels TO resolveai_eval;
