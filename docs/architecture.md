# Architecture

Items marked **(P5)** or **(P6)** are planned for that phase and do not exist yet.

## Overview

```mermaid
flowchart TB
    UI["React dashboard"] --> API["FastAPI: identity and tenant checks"]
    API --> WF["Agent workflow, LangGraph"]
    API --> REP["Repair service: preview, approve, run, verify"]
    DET["Detection: freshness, metric and quality rules"] --> PLAT[("platform schema")]
    DET --> CON["Tenant connector: approved SQL only"]
    WF --> LLM["LLM provider: mock only so far"]
    WF --> CON
    WF --> RAG["Retrieval, pgvector"]
    WF --> PLAT
    WF --> CP[("agent_state schema: saved progress")]
    REP --> PLAT
    REP --> RCON["Repair connector: approved SQL, one table"]
    RCON --> R
    RCON --> F
    CON --> R[("retailco schema")]
    CON --> F[("fleetco schema")]
    SIM["Simulator, owner login"] --> R
    SIM --> F
    SIM --> KEY[("eval_private: answer key")]
    EVAL["Evaluation runner (P5)"] --> KEY
```

One Python application, one database, several database logins. The login decides what can be read:

| Login | Can access |
|---|---|
| `retailco_reader`, `fleetco_reader` | `SELECT` on that customer's schema only |
| `retailco_repair`, `fleetco_repair` | `SELECT` on that customer's schema, `INSERT` and `DELETE` on its one reporting table, `INSERT` on its repair marker table. It cannot change what the source sent |
| `resolveai_app` | `platform` tables, limited to the tenant named in the transaction, and `agent_state`. No direct access to customer schemas or the answer key. It cannot change or delete evidence and diagnoses |
| `resolveai_eval` | `SELECT` on the answer key |
| `resolveai_owner` | Everything. Used by migrations and the simulator only |

## Who decides what

```text
signed session -> tenant -> ToolContext (tenant, read-only connector, time)
                                 |
open -> plan -> act -> plan ... -> diagnose -> review -> save
        model   code    model       model       code      code
```

| Decision | Made by |
|---|---|
| Customer, SQL, point in time | Backend. The model has no field to put them in |
| Which tool to call next, with which arguments | Model, at most 12 calls |
| Draft diagnosis | Model, at most 2 drafts |
| Whether the draft is accepted, rejected or escalated | Code, by comparing it with stored evidence |

**Tenant separation** has three layers: the session decides the tenant, queries filter by it, and PostgreSQL row-level security hides every other tenant's rows even if a query forgets the filter. Row-level security protects against a forgotten filter. It would not stop an attacker who can already run SQL as `resolveai_app`, because that login chooses the setting. The tables in `agent_state` belong to LangGraph and have no tenant column. They are only ever read by investigation ID.

**Restart.** LangGraph saves its state after each step, and the investigation ID is the thread ID. Evidence IDs are derived from the investigation and the step number, so a step that runs again finds its first result. A PostgreSQL advisory lock allows one worker per incident and is released if the process dies.

**New alerts during a run.** The incident's version number changes, so the finished run cannot mark the incident as diagnosed. Its result is kept, and the incident returns to `detected`.

## Incident sequence

```mermaid
sequenceDiagram
    participant D as Detection
    participant A as Agent
    participant T as Typed tools
    participant H as Reviewer
    participant R as Repair service
    D->>A: Alert (symptom only)
    loop Until enough evidence or budget spent
        A->>T: Tool call with typed arguments
        T-->>A: Rows, source, timestamp, evidence ID
    end
    alt Evidence is insufficient
        A->>H: Escalate with what is known
    else Diagnosis supported
        A->>R: Propose a predefined action
        R-->>H: Dry-run preview
        H->>R: Approve this exact action
        R->>R: Repair in one transaction
        R->>T: Re-check quality and metric
        R-->>H: Resolved, or rolled back and escalated
    end
```

## Folders

```text
tenants/<id>/tenant.yaml      metric definitions, thresholds, timezone
tenants/<id>/queries/*.sql    approved queries, mapped to shared column names
tenants/<id>/repairs/*.sql    approved write statements
tenants/<id>/runbooks/*.md    searchable guides; one per customer is outdated on purpose
tenants/demo_users.yaml       demo logins and the customer each belongs to
backend/src/resolveai/        the engine; no customer names appear here
    connectors/               contracts, the read-only query runner, the repair runner
    detection/                rules (pure), quality facts, storage
    incidents.py              grouping alerts, state changes, version check
    tools.py                  typed tools and evidence records
    retrieval.py              runbook indexing and search
    llm/                      provider interface and the mock
    agent/                    workflow, diagnosis review, saved progress
    remediation/              propose, approve, repair, verify
    api/                      routes and signed sessions
backend/src/resolveai_sim/    simulated customers, faults, answer key
backend/migrations/           platform schema only
backend/tests/
docs/

frontend/                     React dashboard, built to static files that the API serves

Added later: evaluation/ (P5)
```

## Data model

**Built.** `platform.alerts` has one row per distinct problem, identified by a fingerprint of tenant, check, kind and subject. Each customer also has a landing table (what the source sent), a reporting table (what people read), pipeline runs and logs, under different table and column names.

| Table in `platform` | Phase | Main columns |
|---|---|---|
| `incidents` | built | tenant, state, severity, version. A partial unique index allows one open incident per tenant |
| `incident_alerts` | built | alert, incident. An alert belongs to at most one incident |
| `investigations` | built | one run of the agent: incident, its version at the start, point in time, provider |
| `evidence` | built | evidence ID, tool, arguments, source, trusted or not, status, rows, time. Insert only |
| `diagnoses` | built | outcome, causes, facts, hypotheses, uncertainty, escalation reasons. Insert only |
| `diagnosis_citations` | built | diagnosis, evidence ID. A foreign key refuses evidence that does not exist |
| `documents`, `chunks` | built | tenant, path, section, text, embedding (512 numbers) |
| `actions` | built | type, parameters, preview, hash of all three, status, expiry. Only status and result can be updated |
| `approvals` | built | action ID (the key, so one decision each), parameter hash, reviewer, decision. Insert only |
| `audit_log` | built | who, what, when, incident, action. Insert only. Covers repairs, not investigations |

## Tool contracts

Inputs are Pydantic models and results are canonical rows. Each result is stored and returned as an evidence record with `evidence_id`, `source`, `retrieved_at`, `status` (`ok`, `empty` or `error`) and `rows`. The tenant is never an argument: it comes from the authenticated session, so the model cannot ask for another customer.

| Tool | Arguments | Returns | Status |
|---|---|---|---|
| `get_metric_history` | metric ID, start, end | day, value, sample size | built |
| `get_pipeline_runs` | start, end | run ID, status, times, rows in and out | built |
| `get_pipeline_logs` | run ID | time, level, message (untrusted text) | built |
| `check_data_quality` | start, end | source, loaded, unloaded, duplicate and incomplete rows | built |
| `search_runbooks` | query text | passages with citations (untrusted text) | built |

Limits: 500 rows, 120 days and 5 seconds per query. Going over the row limit raises an error, because a truncated result would be wrong evidence.

Each call gets up to two retries, only for a timeout or lost connection. An invalid call is recorded as an error and counts against the budget.

## API routes

```text
Built
POST /auth/demo-login                      GET  /me
GET  /alerts                               GET  /incidents
GET  /incidents/{id}                       POST /incidents/{id}/investigate
GET  /incidents/{id}/evidence              GET  /incidents/{id}/audit
GET  /incidents/{id}/actions               POST /incidents/{id}/actions
GET  /actions/{id}                         POST /actions/{id}/approve  (reviewer)
                                           POST /actions/{id}/reject   (reviewer)
GET  /metrics                              GET  /metrics/{id}/history
POST /detection-runs

Planned (P5)
GET  /incidents/{id}/report                GET  /evaluations/latest
```

There is no tenant in any path. It is read from the session, so changing a URL cannot change the customer. Another customer's incident returns the same 404 as one that does not exist.

## Incident states

A new alert moves a diagnosed, escalated or waiting incident back to `detected`, which also withdraws the waiting action.

```mermaid
stateDiagram-v2
    [*] --> detected
    detected --> investigating
    investigating --> diagnosed
    investigating --> escalated: not enough evidence
    investigating --> detected: alerts joined during the run
    diagnosed --> detected: new alert
    escalated --> detected: new alert
    diagnosed --> awaiting_approval: repair, or business change to confirm
    diagnosed --> escalated: no safe repair
    awaiting_approval --> remediating: approved
    awaiting_approval --> escalated: rejected or expired
    awaiting_approval --> detected: new alert
    remediating --> verifying
    remediating --> escalated: repair rolled back
    verifying --> resolved
    verifying --> escalated: checks still fail
```

## Dashboard

The browser holds no rules. It shows what the API returns, and hides buttons that the API would refuse anyway. A browser test signs in as an analyst, sends the approval request directly, and gets 403.

Approving sends the `parameter_hash` of the action on screen. If the action has changed since the page loaded, the API refuses.

`DEMO_AS_OF` fixes the API's "now" to the last day of the demo data. Without it, the API uses the real time.

## Repairs

| Risk | What prevents it |
|---|---|
| The model triggers a write | It has no tool for it. Code derives the action from the reviewed diagnosis |
| Approving something other than what was shown | The approval carries a hash of the parameters and the preview. The hash is computed again before the repair |
| One person does everything | Only a reviewer can approve, and never their own proposal |
| The data changed since the preview | The repair compares the state before it starts with the preview, and rolls back if they differ |
| Repairing twice | The action ID is a primary key in the customer's database, written in the repair's own transaction |
| A crash between repair and bookkeeping | Approving again finds the action ID, skips the repair and continues with verification |
| The repair does not help | It rolls back if the data does not match the source, and escalates if any alert check still fails |

`load_not_started`, `load_failed`, `loaded_rows_missing` and `duplicate_load` are repaired by loading the day again from landing. `missing_required_values` is not, because landing holds the renamed field. `business_change` needs no repair, so the reviewer confirms it.

After an incident is resolved, its cleared alerts get a new fingerprint. If the problem returns, it raises a new alert and a new incident. A confirmed business change keeps its fingerprint and stays quiet.

## Tradeoffs

| Choice | Alternative | Why | What it costs |
|---|---|---|---|
| One database, a schema and login per customer | A `tenant_id` column with row filters | A forgotten filter cannot leak data, and customers really do have different schemas | A connection pool per customer; a database each would isolate more |
| SQL and YAML per customer | A Python adapter class per customer | A new customer is reviewable configuration, and diagnosis logic cannot creep in | Unusual sources, such as an API, will need a connector class |
| Alerts carry no cause | Rules that classify directly | A real decline and a broken load look identical at this level | An investigation has to run before anyone knows the cause |
| Median of comparable days | Mean, or a forecasting model | Easy to explain, and one bad day barely moves it | Ignores growth and holidays |
| `as_of` passed in everywhere | Reading the current time | Any run can be replayed exactly | Every caller must supply it |
| Rebuild a customer's data to inject an incident | Alter rows in place | Reproducible, with no leftovers from earlier incidents | About one second per injection |
| Code checks each cause against stored data | Trust a cited diagnosis, or ask a second model | A model that was fooled cannot save a false cause | Only known causes can be confirmed, so new kinds always go to a person |
| Hashed word vectors | An embedding model | Offline, free and repeatable | Misses synonyms |
| No vector index | HNSW | A few dozen chunks are searched exactly and fast | Needs an index once there are many thousands |
| Separate logins for records and repairs | One login and one transaction | A bug in the application login cannot write customer data | Two transactions, joined by the action ID marker |
| The API serves the built dashboard | A separate web server | One address, so no cross-origin rules and no second process | A dashboard change needs a new release of the API |
| Modular monolith | Microservices | One deployment, and plain function calls between modules | Modules cannot scale separately |

## Phase plan

| Phase | Done when |
|---|---|
| 1. Data and alerts (**done**) | Same seed gives same data. Healthy data raises no alerts. Every incident type alerts for both customers. The database refuses cross-customer reads |
| 2. Agent and retrieval (**done, with a mock model**) | One incident per customer is diagnosed with valid evidence IDs. Tool budget is enforced. Missing evidence leads to escalation. Instructions hidden in a document or log are ignored. State survives a restart |
| 3. Repairs (**done**) | A failed load is previewed, approved, repaired and verified. Approving twice repairs once. Changed parameters void an approval. A failed verification rolls back or escalates |
| 4. Dashboard (**done**) | The full flow works in a browser for both customers. An unauthorized user is refused by the backend |
| 5. Evaluation | At least 30 labeled cases with a held-out set, agent compared with rules, raw results saved |
| 6. Docs and AWS guide | A clean machine can run it from the README. Nothing paid is created without approval |

## Open decisions

1. **How hard should evaluation be?** Today's evidence patterns are distinct, so fixed rules classify them perfectly and a real model could only tie. The Phase 5 cases need overlapping incidents, missing logs and conflicting runbooks for the comparison to mean anything.
2. **Which real model, if any?** The interface is ready. Connecting one costs money per call and needs approval first.

## Settled in Phase 2

- **Data-quality problems raise alerts**, always at warning level. They catch small faults that no metric shows. The cost is more alerts per incident, and the alert already hints at the kind of problem.
- **One open incident per customer**, and new alerts join it. Two unrelated problems are therefore merged, so a diagnosis can hold several causes, and any alert it leaves unexplained forces escalation.
