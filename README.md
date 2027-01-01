# ResolveAI

An agent that investigates data incidents, backs its diagnosis with evidence, and proposes repairs that a human must approve. Two fictional customers share one engine and differ only in configuration and SQL.

This is a demonstration on synthetic data. It has no real customers and is not deployed anywhere.

**Status: Phase 4 of 6.** Working today: seeded data, incident injection, alerts grouped into incidents, a bounded investigation workflow, runbook search, approved and verified repairs, an HTTP API with demo logins, and a web dashboard. Not built yet: a real language model and the evaluation. The workflow runs on a mock model, which is a set of fixed rules behind the interface a real model would use. See the [phase plan](docs/architecture.md#phase-plan).

![The dashboard after a failed load: the chart, the diagnosis and the proposed repair](docs/dashboard.png)

## Run it

You need Docker, [uv](https://docs.astral.sh/uv/), make, and Node.js 22.13 or newer for the dashboard.

```bash
cp .env.example .env
make up setup seed index
make detect          # healthy data, so 0 alerts
```

`make setup` clears the synthetic customer data. Run it again after pulling a new version, because it also applies migrations. If your `.env` is from an earlier phase, add the variables it lacks from `.env.example`.

Inject an incident and investigate it:

```bash
cd backend
uv run resolveai-sim inject --tenant retailco --scenario failed_job
uv run resolveai detect      --tenant retailco    # the symptoms, as one incident
uv run resolveai investigate --tenant retailco    # the diagnosis and its evidence
```

For the same flow in the browser:

```bash
make ui      # builds the dashboard; repeat after changing it
make api     # http://127.0.0.1:8000
```

Everyone's password is the value of `DEMO_LOGIN_PASSWORD`.

| | Analyst: investigates and proposes | Reviewer: approves or rejects |
|---|---|---|
| RetailCo | `dana.retail` | `rosa.retail` |
| FleetCo | `farid.fleet` | `femi.fleet` |

Sign in as the analyst, run the checks, investigate and propose. Then sign in as the reviewer to approve. The API can also be used directly at http://127.0.0.1:8000/docs.

Scenarios: `healthy`, `stale_data`, `failed_job`, `duplicate_rows`, `schema_mismatch`, `missing_partition`, `business_change`. Options: `--seed`, `--as-of`, `--severity`. The same options always produce the same data.

`make test` runs the 231 backend tests in a separate `resolveai_test` database. `make e2e` runs 10 component tests and 3 browser tests. The browser tests need Google Chrome and use their own database.

## The idea behind Phase 1

An alert states a symptom and never a cause. These two incidents both raise critical revenue alerts:

| | Revenue alert | Source rows | Loaded rows | Conclusion |
|---|---|---|---|---|
| `business_change` | yes | 213 | 213 | The data is right. Sales fell. |
| `schema_mismatch` | yes | 378 | 378, of which 261 have no amount | The data is wrong. |

Comparing what the source sent with what reporting contains is what tells them apart.

## The idea behind Phase 2

The model proposes and ordinary code decides. The model can only name a tool and its arguments. The backend supplies the customer, the SQL and the time. Before a diagnosis is saved, code checks that every cited evidence ID exists and that the stored data for each day supports the claimed cause. If it does not, the incident goes to a person. The tests include a model that obeys instructions hidden in a log or a runbook, and it still cannot read another customer's data or save a false cause.

## The idea behind Phase 3

The model has no part in repairs. Code derives one action from the reviewed diagnosis and performs it as a dry run, which is rolled back. The reviewer sees the real effect and approves exactly that. The repair runs in one transaction and is rolled back if the data still does not match the source. Then every alert check runs again, and the incident closes only if they pass.

## Measured

Generated data, PostgreSQL 16, default incident sizes. These figures describe fixed rules, not an AI system.

| Check | Result |
|---|---|
| Healthy datasets that raised an alert | 0 of 120 (60 seeds for each customer) |
| Incident datasets that raised an alert | 120 of 120 (6 types, 10 seeds, 2 customers) |
| Incident datasets where the mock model found the expected cause | 120 of 120 |

The last row shows that the workflow runs correctly. It says nothing about how well a language model would do, because the mock's rules were written with these six incident types in mind.

Large incidents are easy to alert on. Small ones barely move a business metric. With seeds 1 to 8, datasets that raised a metric alert:

| Share of rows affected | 5% | 10% | 20% | 30% |
|---|---|---|---|---|
| RetailCo duplicates | 0/8 | 0/8 | 2/8 | 4/8 |
| RetailCo schema drift | 0/8 | 1/8 | 6/8 | 8/8 |
| FleetCo duplicates | 0/8 | 0/8 | 1/8 | 8/8 |
| FleetCo schema drift | 0/8 | 1/8 | 1/8 | 8/8 |

The data-quality check raised a warning for all 128 of these datasets, which is why it now feeds alerting.

## Limitations

- The dashboard does not update by itself. It reloads after each action, and someone else's change appears after the next one.
- The session token is kept in the browser tab's storage, where a script injected into the page could read it. A content security policy blocks scripts from other sites, and all data is inserted as text.
- The simulator and the rules were written together, so these numbers say nothing about real customer data.
- The mock model is not a language model. No real provider has been connected or tested.
- The review checks causes against stored data. It does not check that the wording of a fact matches the evidence it cites.
- Only six causes can be confirmed. Anything else goes to a person.
- Runbook search matches shared words, not meaning.
- An investigation runs inside the HTTP request. That suits the mock, but a slow model needs a background worker.
- There is one kind of repair: load whole days again from the landing table. A renamed field has no automatic repair and goes to a person.
- An escalated incident can be investigated again, but nobody can close it by hand. A new investigation and an approved action are the only way.
- A repair marks its rows as loaded at the incident's detection time, because the demonstration runs on a fixed date.
- The demo login uses one shared password and has no rate limit. It is not production authentication.
- The simulator creates one incident per dataset. Overlapping incidents exist only in the tests.

## More

- [Architecture, contracts and phase plan](docs/architecture.md)
- [Phase 1 walkthrough and interview questions](docs/phase-1-walkthrough.md)
- [Phase 2 walkthrough and interview questions](docs/phase-2-walkthrough.md)
- [Phase 3 walkthrough and interview questions](docs/phase-3-walkthrough.md)
