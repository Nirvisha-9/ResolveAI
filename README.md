# ResolveAI

An agent that investigates data incidents, backs its diagnosis with evidence, and proposes repairs a human must approve. Two fictional customers share one engine and differ only in configuration and SQL.

This is a demonstration on synthetic data. It has no real customers and is not deployed anywhere.

**Status: Phase 1 of 6.** Working today: seeded data, incident injection, SQL checks, and alerting. Not built yet: the agent, retrieval, repairs, API, and dashboard. See the [phase plan](docs/architecture.md#phase-plan).

## Run it

You need Docker, [uv](https://docs.astral.sh/uv/) and make.

```bash
cp .env.example .env
make up setup seed
make detect          # healthy data, so 0 alerts
```

Inject an incident and look at it:

```bash
cd backend
uv run resolveai-sim inject --tenant retailco --scenario failed_job
uv run resolveai detect  --tenant retailco    # the symptoms
uv run resolveai quality --tenant retailco    # the evidence
```

Scenarios: `healthy`, `stale_data`, `failed_job`, `duplicate_rows`, `schema_mismatch`, `missing_partition`, `business_change`. Options: `--seed`, `--as-of`, `--severity`. The same options always produce the same data.

`make test` runs the tests in a separate `resolveai_test` database.

## The idea behind Phase 1

An alert states a symptom and never a cause. These two incidents both raise critical revenue alerts:

| | Revenue alert | Source rows | Loaded rows | Conclusion |
|---|---|---|---|---|
| `business_change` | yes | 213 | 213 | The data is right. Sales fell. |
| `schema_mismatch` | yes | 378 | 378, of which 261 have no amount | The data is wrong. |

Comparing what the source sent with what reporting contains is what tells them apart.

## Measured in Phase 1

Generated data, PostgreSQL 16, default incident sizes. These figures describe the alert rules only, not an AI system.

| Check | Result |
|---|---|
| Healthy datasets that raised an alert | 0 of 120 (60 seeds for each customer) |
| Incident datasets that raised an alert | 120 of 120 (6 types, 10 seeds, 2 customers) |

The second row is easy to achieve because the default incidents are large. Smaller ones are missed. With 8 seeds each, datasets that raised an alert:

| Share of rows affected | 5% | 10% | 20% | 30% |
|---|---|---|---|---|
| RetailCo duplicates | 0/8 | 0/8 | 2/8 | 5/8 |
| RetailCo schema drift | 0/8 | 1/8 | 5/8 | 8/8 |
| FleetCo duplicates | 0/8 | 0/8 | 1/8 | 7/8 |
| FleetCo schema drift | 0/8 | 0/8 | 1/8 | 8/8 |

The data-quality checks flagged all 128 of these datasets. They are not connected to alerting yet; see [open decisions](docs/architecture.md#open-decisions).

## Limitations

- The simulator and the rules were written together, so these numbers say nothing about real customer data.
- Each dataset contains one incident. Overlapping incidents are not simulated.
- `docker-compose.yml` was validated for syntax, but the container was not started in the environment where Phase 1 was built. The tests ran against a native PostgreSQL 16. The GitHub Actions workflow has not run yet either.

## More

- [Architecture, contracts and phase plan](docs/architecture.md)
- [Phase 1 walkthrough and interview questions](docs/phase-1-walkthrough.md)
