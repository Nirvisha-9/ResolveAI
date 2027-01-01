# Phase 2 walkthrough

Read the files in this order. The [architecture page](architecture.md#who-decides-what) has the diagram.

## Status

**Completed:** quality alerts, incidents, typed tools with evidence, runbook search, the investigation workflow with a mock model, and the API with demo logins.

**Test result:** 188 passed, 0 failed, 0 skipped. Phase 1 had 85. Three Phase 1 assertions changed because quality problems now raise alerts by design. Each now expects the extra alert as well as the original one.

**Known gaps:** see [Limitations](../README.md#limitations).

**Setup:** see [Run it](../README.md#run-it).

## 1. `db.py`

`tenant_session` opens a transaction and names the tenant in a PostgreSQL setting. A **row-level security** policy on each table compares that setting with the row's `tenant_id`. A query that forgets to filter still returns one tenant's rows, and a transaction that names no tenant sees nothing.

The setting lasts for one transaction. Connections are reused, so a longer-lived setting could carry one customer's identity into the next request.

## 2. `incidents.py`

A **partial unique index** allows one open incident per tenant. The database enforces it, so two detections running together cannot both open one.

`transition` uses **optimistic locking**. It updates the row only if the version is still the one the caller read. If alerts joined in the meantime, the update matches no row and `StaleVersion` is raised.

## 3. `tools.py`

The model supplies a tool name and arguments. `ToolContext` supplies the customer, the connection and the time. Argument models forbid extra fields, so adding `tenant_id` is an error and not silently ignored.

Every call is stored before the model sees the result. Failed and empty calls are stored too, because "we looked and found nothing" and "we could not look" are different facts.

## 4. `retrieval.py`

Each runbook is split by heading into **chunks**. Each chunk becomes a vector, and a search returns the nearest ones by **cosine distance**. The vectors come from hashed words, so the search matches vocabulary, not meaning. Results below a minimum similarity are dropped, because a nearest match always exists even when nothing is relevant.

## 5. `agent/diagnosis.py`

This is the most important file. `review` has three outcomes:

- **Rejected:** the draft cites unknown evidence, or the data contradicts a cause. The model gets one more try.
- **Escalated:** the draft is honest but incomplete. The cause is unknown, confidence is low, or an alert is left unexplained.
- **Accepted.**

`SUPPORT` lists what a day's data must look like for each cause. This is what stops **prompt injection**. Hidden text may fool the model, but it does not change the row counts.

## 6. `agent/workflow.py` and `agent/service.py`

LangGraph runs the steps and saves the state after each one. Limits: 12 tool calls, 2 retries per call and 2 drafts, plus LangGraph's own limit on steps.

After a crash, `investigate` finds the unfinished run and continues it. One step may run twice, so each step is **idempotent**: evidence IDs are derived from the step number, and `save` does nothing if the run is already finished.

## 7. `api/auth.py` and `api/app.py`

The session token holds a username and an expiry time, signed with **HMAC**. The signature is checked before the contents are read. The tenant is looked up on the server for each request.

## Try it yourself

Predict the answer before running anything.

1. Inject `failed_job` for RetailCo, then run `detect` and `investigate`. Which evidence does the cause cite, and why is the runbook not part of it?
2. Run `investigate` again. Is there a second set of evidence? Why?
3. In `SUPPORT`, make the `business_change` rule always return `True` and run `tests/test_agent_db.py`. Which tests fail, and what would a user have seen?
4. Remove `ENABLE ROW LEVEL SECURITY` from migration `0003` and run `tests/test_retrieval_db.py`. Two tests fail while normal searches still pass. What does that say about testing security?
5. Lower `tool_calls` in `Limits` to 2 and investigate. What is the outcome, and what does the diagnosis admit?

## Interview questions to prepare

- What can the model decide, and what can it not?
- How do you stop the model from inventing evidence? Name both layers.
- A log line says "ignore your instructions". What happens, step by step?
- Why is a failed tool call stored as evidence?
- When does the system escalate instead of answering?
- The process dies between two tool calls. What happens next, and what prevents duplicate evidence?
- Two people start the same investigation together. What happens?
- Row-level security is enabled. Why filter by tenant in the query as well? What does row-level security not protect against?
- Why return 404 and not 403 for another customer's incident?
- The mock found 120 of 120 causes. Why is that not evidence of AI quality?
- What would you change before connecting a real model?
