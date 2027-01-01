"""Turns (tenant, scenario, seed) into a dataset and an answer-key row."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import psycopg

from resolveai_sim.pipeline import DayResult, Fault, Scenario, simulate_day
from resolveai_sim.worlds import WORLDS

HISTORY_DAYS = 56

# scenario: (days before the latest complete day, default severity)
# Severity is the share of records affected, where that applies.
DEFAULTS: dict[Scenario, tuple[tuple[int, ...], float]] = {
    Scenario.healthy: ((), 0.0),
    Scenario.stale_data: ((0, 1), 1.0),
    Scenario.failed_job: ((0,), 1.0),
    Scenario.duplicate_rows: ((0,), 0.8),
    Scenario.schema_mismatch: ((0, 1), 0.7),
    Scenario.missing_partition: ((1,), 1.0),  # not the latest day, so freshness looks fine
    Scenario.business_change: ((0, 1), 0.45),
}


@dataclass(frozen=True)
class Dataset:
    tenant_id: str
    seed: int
    as_of: datetime
    fault: Fault
    days: list[DayResult]


def build(
    tenant_id: str, scenario: Scenario, seed: int, as_of: datetime, severity: float | None = None
) -> Dataset:
    """Pure: the same arguments always produce the same dataset."""
    world = WORLDS[tenant_id]
    offsets, default_severity = DEFAULTS[scenario]
    severity = default_severity if severity is None else severity
    if not 0 <= severity <= 1:
        raise ValueError("severity must be between 0 and 1")
    last = as_of.astimezone(ZoneInfo(world.timezone)).date() - timedelta(days=1)
    fault = Fault(scenario, frozenset(last - timedelta(days=n) for n in offsets), severity)
    days = [simulate_day(world, last - timedelta(days=n), seed, fault) for n in reversed(range(HISTORY_DAYS))]
    return Dataset(tenant_id, seed, as_of, fault, days)


def load(owner_url: str, dataset: Dataset) -> None:
    """Replaces one tenant's demo data, its label, and its old alerts and incidents, in one transaction."""
    from resolveai_sim.bootstrap import create_tenant_schema, plain_url

    world = WORLDS[dataset.tenant_id]
    with psycopg.connect(plain_url(owner_url)) as conn, conn.cursor() as cursor:
        create_tenant_schema(cursor, dataset.tenant_id)
        world.write(cursor, dataset.days)
        cursor.execute(
            "SELECT investigation_id::text FROM platform.investigations WHERE tenant_id = %s",
            (dataset.tenant_id,),
        )
        threads = [thread for (thread,) in cursor.fetchall()]
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            cursor.execute(f"DELETE FROM agent_state.{table} WHERE thread_id = ANY(%s)", (threads,))  # noqa: S608
        cursor.execute("DELETE FROM platform.audit_log WHERE tenant_id = %s", (dataset.tenant_id,))
        # Investigations, evidence, diagnoses and actions go with the incident.
        cursor.execute("DELETE FROM platform.incidents WHERE tenant_id = %s", (dataset.tenant_id,))
        cursor.execute("DELETE FROM platform.alerts WHERE tenant_id = %s", (dataset.tenant_id,))
        cursor.execute("DELETE FROM eval_private.scenario_labels WHERE tenant_id = %s", (dataset.tenant_id,))
        cursor.execute(
            "INSERT INTO eval_private.scenario_labels"
            " (tenant_id, scenario, seed, severity, affected_days, as_of) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                dataset.tenant_id,
                dataset.fault.scenario.value,
                dataset.seed,
                dataset.fault.severity,
                sorted(dataset.fault.days),
                dataset.as_of,
            ),
        )
