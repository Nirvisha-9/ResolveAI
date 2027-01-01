# Phase 3 walkthrough

Read the files in this order. The [architecture page](architecture.md#repairs) lists each risk and what prevents it.

## Status

**Completed:** proposals with a dry run, approval by a second person, repair in one transaction, verification, and an audit log.

**Test result:** 226 passed, 0 failed, 0 skipped. Phase 2 had 188. No earlier check was weakened.

**Known gaps:** see [Limitations](../README.md#limitations).

**Setup:** see [Run it](../README.md#run-it).

## 1. `tenants/retailco/repairs/`

There are three statements: claim the action, delete the day, insert the day from landing. Loading a whole day again is **idempotent**: the result is the same whether the day was missing, partial or duplicated. One repair therefore covers four causes.

## 2. `connectors/repair.py`

`preview` performs the real repair and rolls it back, so the preview is a measurement and not an estimate.

`apply` does the same work and commits only if two checks pass: the data is as it was in the preview, and the result matches the source. **REPEATABLE READ** gives the transaction one fixed view of the data.

## 3. `remediation/service.py`

- `propose` derives the action from the diagnosis. If nothing safe exists, it escalates.
- `approve` checks the hash, the reviewer and the expiry time, then repairs and verifies.
- `_carry_out` runs every alert check again. Right data is not enough: if sales also fell that day, the metric still fails and a person has to look.

**Why not one transaction?** The application login cannot write customer data, and the repair login cannot read the approval. That separation is worth keeping, so there are two transactions. The repair writes its action ID into the customer's database together with the data. After a crash, that row shows whether the repair happened.

## 4. Migration `0004_repairs.py`

The application login may update only `status` and `result` of an action. PostgreSQL itself refuses a change to the parameters.

## Try it yourself

Predict the answer before running anything.

1. Inject `failed_job`, investigate, propose, and approve as the same user. What stops you, and which two rules apply?
2. Inject `schema_mismatch` and propose. Why is loading the day again not offered?
3. Approve the same action twice. What does `retailco.resolveai_repairs` contain?
4. In `RepairConnector.apply`, remove the `is_clean` check and run `tests/test_repairs_db.py`. What would have reached the finance report?
5. Confirm a `business_change`, then run `detect` again. Why does no new incident open?

## Interview questions to prepare

- How do you make sure that approving twice repairs once? What if the process dies in between?
- What exactly does the approval cover, and how would you notice a change?
- Why does the model not choose the repair?
- Why is the preview a real run with a rollback, and not a calculation? What does that cost?
- The repair succeeded, but revenue is still low. What does the system do?
- Why two database logins, and what problem does that create?
- Why does a renamed field have no automatic repair?
- What is the difference between the audit log and the approvals table?
- What would you change before letting this write to a real customer's database?
