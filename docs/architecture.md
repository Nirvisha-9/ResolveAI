# Architecture

Items marked **(P2)** to **(P6)** are planned for that phase and do not exist yet.

## Overview

```mermaid
flowchart TB
    UI["React dashboard (P4)"] --> API["FastAPI: identity, tenant and role checks (P2)"]
    API --> WF["Agent workflow, LangGraph (P2)"]
    API --> REP["Repair service: preview, approve, run, verify (P3)"]
    DET["Detection: freshness and metric rules"] --> PLAT[("platform schema")]
    DET --> CON["Tenant connector: approved SQL only"]
    WF --> LLM["LLM provider: mock or real (P2)"]
    WF --> CON
    WF --> RAG["Retrieval, pgvector (P2)"]
    WF --> PLAT
    REP --> PLAT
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
| `resolveai_app` | Its own `platform` tables. No customer data, no answer key, no `DELETE` on alerts |
| `resolveai_eval` | `SELECT` on the answer key |
| `resolveai_owner` | Everything. Used by migrations and the simulator only |

## Planned incident sequence (P2 and P3)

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
backend/src/resolveai/        the engine; no customer names appear here
    connectors/               contracts and the read-only query runner
    detection/                rules (pure), quality facts, storage
backend/src/resolveai_sim/    simulated customers, faults, answer key
backend/migrations/           platform schema only
backend/tests/
docs/

Added later: resolveai/{agent,retrieval,llm,tools,api} (P2), remediation (P3),
frontend/ (P4), evaluation/ (P5), tenants/<id>/runbooks/ (P2)
```

## Data model

**Built.** `platform.alerts` has one row per distinct problem, identified by a fingerprint of tenant, check, kind and subject. Each customer also has a landing table (what the source sent), a reporting table (what people read), pipeline runs and logs, under different table and column names.

**Planned in `platform`:**

| Table | Phase | Main columns |
|---|---|---|
| `incidents` | P2 | tenant, state, severity, version (rejects conflicting updates) |
| `incident_alerts` | P2 | groups many alerts into one incident |
| `evidence` | P2 | evidence ID, incident, tool, arguments, result, source, time |
| `diagnoses` | P2 | cause, confidence, facts, hypotheses, cited evidence IDs |
| `documents`, `chunks` | P2 | tenant, text, metadata, embedding |
| `actions` | P3 | type, parameters, parameter hash, preview, status, idempotency key |
| `approvals` | P3 | action ID, parameter hash, reviewer, decision, expiry |
| `audit_log` | P3 | who, what, when, correlation ID; insert only |

## Tool contracts

Inputs are Pydantic models and results are canonical rows. In P2 each result is wrapped as `{evidence_id, source, retrieved_at, rows}`. The tenant is never an argument: it comes from the authenticated session, so the model cannot ask for another customer.

| Tool | Arguments | Returns | Status |
|---|---|---|---|
| `get_metric_history` | metric ID, start, end | day, value, sample size | query built |
| `get_pipeline_runs` | start, end | run ID, status, times, rows in and out | query built |
| `get_pipeline_logs` | run ID | time, level, message (untrusted text) | query built |
| `check_data_quality` | start, end | source, loaded, unloaded, duplicate and incomplete rows | query built |
| `search_runbooks` | query text | passages with citations | P2 |

Limits: 500 rows, 120 days and 5 seconds per query. Going over the row limit raises an error, because a truncated result would be wrong evidence.

## API routes (P2 to P5)

```text
POST /auth/demo-login                      GET  /me
GET  /metrics/{metric_id}/history
GET  /alerts                               POST /detection-runs
GET  /incidents                            GET  /incidents/{id}
POST /incidents/{id}/investigate           GET  /incidents/{id}/evidence
POST /incidents/{id}/actions               GET  /actions/{id}/preview
POST /actions/{id}/approve                 POST /actions/{id}/reject
GET  /incidents/{id}/report                GET  /evaluations/latest
```

There is no tenant in any path. It is read from the session, so changing a URL cannot change the customer.

## Incident states

```mermaid
stateDiagram-v2
    [*] --> detected
    detected --> investigating
    investigating --> diagnosed
    investigating --> escalated: not enough evidence
    diagnosed --> awaiting_approval: repair exists
    diagnosed --> resolved: genuine business change, reviewer confirms
    diagnosed --> escalated: no safe repair
    awaiting_approval --> remediating: approved
    awaiting_approval --> escalated: rejected or expired
    remediating --> verifying
    remediating --> escalated: repair error
    verifying --> resolved
    verifying --> escalated: checks still fail
```

## Tradeoffs

| Choice | Alternative | Why | What it costs |
|---|---|---|---|
| One database, a schema and login per customer | A `tenant_id` column with row filters | A forgotten filter cannot leak data, and customers really do have different schemas | A connection pool per customer; a database each would isolate more |
| SQL and YAML per customer | A Python adapter class per customer | A new customer is reviewable configuration, and diagnosis logic cannot creep in | Unusual sources, such as an API, will need a connector class |
| Alerts carry no cause | Rules that classify directly | A real decline and a broken load look identical at this level | An investigation has to run before anyone knows the cause |
| Median of comparable days | Mean, or a forecasting model | Easy to explain, and one bad day barely moves it | Ignores growth and holidays |
| `as_of` passed in everywhere | Reading the current time | Any run can be replayed exactly | Every caller must supply it |
| Rebuild a customer's data to inject an incident | Alter rows in place | Reproducible, with no leftovers from earlier incidents | About one second per injection |
| Modular monolith | Microservices | One deployment and one transaction for approval plus repair | Modules cannot scale separately |

## Phase plan

| Phase | Done when |
|---|---|
| 1. Data and alerts (**done**) | Same seed gives same data. Healthy data raises no alerts. Every incident type alerts for both customers. The database refuses cross-customer reads |
| 2. Agent and retrieval | One incident per customer is diagnosed with valid evidence IDs. Tool budget is enforced. Missing evidence leads to escalation. Instructions hidden in a document or log are ignored. State survives a restart |
| 3. Repairs | A failed load is previewed, approved, repaired and verified. Approving twice repairs once. Changed parameters void an approval. A failed verification rolls back or escalates |
| 4. Dashboard | The full flow works in a browser for both customers. An unauthorized user is refused by the backend |
| 5. Evaluation | At least 30 labeled cases with a held-out set, agent compared with rules, raw results saved |
| 6. Docs and AWS guide | A clean machine can run it from the README. Nothing paid is created without approval |

## Open decisions

1. **Should data-quality checks raise alerts?** Today only freshness and business metrics do, as the brief specifies. Duplicates affecting 5 to 10% of rows therefore go unnoticed. Alerting on quality catches them, but adds noise and gives away the cause for some incidents.
2. **How are alerts grouped into incidents?** One stale FleetCo load raises five alerts. Proposal: one open incident per customer, joined by any alert whose day falls within the evaluation window. Simple, but it would merge two unrelated problems.
3. **How hard should evaluation be?** Today's evidence patterns are distinct, so fixed rules could classify them perfectly and the agent could only tie. The Phase 5 cases need overlapping incidents, missing logs and conflicting runbooks for the comparison to mean anything.
