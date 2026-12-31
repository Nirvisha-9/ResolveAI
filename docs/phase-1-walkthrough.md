# Phase 1 walkthrough

Read the files in this order. Each section says what the code does, why, and what to be ready to answer.

## 1. `tenants/retailco/queries/metric_daily_revenue.sql`

`generate_series` produces one row per day, and orders are joined onto it with a `LEFT JOIN`.

**Why.** `GROUP BY day` returns only days that have rows. A day whose load failed would be absent from the result, and code looping over the result would never see a problem. Starting from a list of days makes the gap a visible row with a `NULL` value. As a second safeguard, `check_metric` loops over the days it expects, not the rows it received.

**`NULL` is not zero.** Zero revenue means nobody bought anything. `NULL` means we do not know. They lead to different investigations, so `MetricPoint.value` is `float | None`.

**Timezone.** RetailCo's day is a New York day. The query converts each day's boundaries to UTC and compares the raw `order_ts` column with them. Converting the column instead would stop PostgreSQL using the index on `order_ts`.

## 2. `connectors/contracts.py`

RetailCo says `status = 'success'`; FleetCo says `state = 'SUCCEEDED'`. Both queries return `status = 'succeeded'`, and `PipelineRun` accepts nothing else. Everything above this layer is written once.

The models forbid unknown columns. If a new customer's SQL misnames a column, it fails on the first call.

## 3. `connectors/postgres.py`

No method accepts SQL text. Three layers protect reads:

1. Only query files in the repository run, with bound parameters.
2. Every transaction is read-only and has a time limit.
3. The database login has `SELECT` on one schema.

**Why three.** The first two are our code, and our code can have bugs. The third is enforced by PostgreSQL. `test_isolation_db.py` skips our code and attacks the database directly.

## 4. `detection/rules.py`

Pure functions: no database and no clock, so tests need neither.

The expected value is the **median** of comparable earlier days. For `100, 100, 5, 100, 100` the mean is 81 and the median is 100. With the mean, one past incident would lower expectations and hide the next one.

RetailCo compares with the **same weekday** because weekends sell more. FleetCo's completion rate does not depend on the weekday, so it uses the last 14 days.

If there is too little history, the function returns a `skipped` note. "Not checked" must not look like "healthy".

## 5. `detection/service.py`

The **fingerprint** hashes what the problem is about: tenant, check, kind and day. It leaves out severity and values, because those change while the problem stays the same. A unique constraint on it plus `ON CONFLICT DO UPDATE` makes detection **idempotent**: running it twice gives the same alerts as running it once. Phase 3 uses the same technique so that approving twice repairs once.

## 6. `resolveai_sim/pipeline.py`

Each fault breaks a specific step. `business_change` alters the source, so everything after it agrees. Every other fault leaves the source correct and breaks a later step, so source and reporting disagree.

About 5% of healthy days contain a failed run whose retry worked. Without them, "a run failed" would always mean an incident, and the task would be unrealistically easy.

## Try it yourself

Predict the answer before running anything.

1. Inject `duplicate_rows` for FleetCo. Which of its two metrics alerts, and why does the other stay quiet?
2. Inject `missing_partition` for RetailCo. Freshness does not alert. Why not?
3. Run `inject --tenant retailco --scenario duplicate_rows --severity 0.05`, then `detect` and `quality`. What did the alerts miss? What would you change, and what would that cost?
4. In `metric_daily_revenue.sql`, replace `LEFT JOIN` with `JOIN`, then run the tests. Only one test fails, and the missing-day alerts still fire. Find the line in `check_metric` that saves them. Why is it still worth having both safeguards?
5. Change FleetCo's `drop.warning` for `completion_rate` to `0.01` and run `detect` on healthy data with seeds 1 to 6. What does that show about choosing thresholds?

## Interview questions to prepare

- How do you stop one customer from seeing another customer's data?
- How does the system tell a real sales drop from a broken pipeline?
- Why not let the model write SQL?
- What happens if detection runs twice?
- What does your detection miss, and how do you know?
- What would you change to support 500 customers? (Start with the connection pools.)
