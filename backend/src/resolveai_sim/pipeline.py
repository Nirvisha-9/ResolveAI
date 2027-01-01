"""A tenant-neutral simulation of a nightly load, including how it goes wrong.

Each fault acts at the point where it would really happen:
  source data -> landing -> pipeline run -> reporting table
business_change alters the source, so everything downstream stays consistent.
Every other fault leaves the source alone and breaks a later step. That
difference is what makes a real decline distinguishable from a data failure.
"""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Protocol
from zoneinfo import ZoneInfo


class Scenario(StrEnum):
    healthy = "healthy"
    stale_data = "stale_data"
    failed_job = "failed_job"
    duplicate_rows = "duplicate_rows"
    schema_mismatch = "schema_mismatch"
    missing_partition = "missing_partition"
    business_change = "business_change"


@dataclass(frozen=True)
class Fault:
    scenario: Scenario
    days: frozenset[date]
    severity: float

    def on(self, day: date) -> Scenario:
        return self.scenario if day in self.days else Scenario.healthy


@dataclass(frozen=True)
class Log:
    at: datetime
    level: str
    message: str


@dataclass(frozen=True)
class Run:
    attempt: int
    status: str  # succeeded | failed
    started_at: datetime
    finished_at: datetime
    rows_in: int
    rows_out: int
    logs: tuple[Log, ...]


@dataclass(frozen=True)
class Loaded:
    record: dict
    attempt: int
    loaded_at: datetime


@dataclass
class DayResult:
    day: date
    received_at: datetime
    landing: list[dict]
    runs: list[Run] = field(default_factory=list)
    loaded: list[Loaded] = field(default_factory=list)


class World(Protocol):
    """What each simulated customer has to provide."""

    tenant_id: str
    reporting_table: str  # the only customer table a repair may change
    timezone: str
    renamed_field: tuple[str, str]  # (name the loader expects, name the source starts sending)

    def source_records(self, day: date, seed: int) -> list[dict]: ...
    def change_business(self, records: list[dict], severity: float, rng: random.Random) -> list[dict]: ...
    def write(self, cursor, days: list[DayResult]) -> None: ...


def stream(*parts) -> random.Random:
    """An independent random stream per purpose.

    Because each day and purpose has its own stream, injecting a fault on one
    day cannot shift the random numbers used for any other day.
    """
    return random.Random("|".join(map(str, parts)))  # noqa: S311 - simulation, not security


def simulate_day(world: World, day: date, seed: int, fault: Fault) -> DayResult:
    scenario = fault.on(day)
    rng = stream(seed, world.tenant_id, day, "pipeline")
    fault_rng = stream(seed, world.tenant_id, day, "fault")

    records = world.source_records(day, seed)
    if scenario is Scenario.business_change:
        records = world.change_business(records, fault.severity, fault_rng)
    if scenario is Scenario.schema_mismatch:
        old, new = world.renamed_field
        records = [
            {(new if key == old else key): value for key, value in record.items()}
            if fault_rng.random() < fault.severity
            else record
            for record in records
        ]

    midnight = datetime.combine(day + timedelta(days=1), time(), ZoneInfo(world.timezone))
    result = DayResult(day=day, received_at=midnight + timedelta(minutes=30), landing=records)
    if scenario is Scenario.stale_data:
        return result  # the source delivered, but the load was never started

    start = midnight + timedelta(hours=2, minutes=rng.randint(0, 9))
    total = len(records)

    def attempt(
        number: int, status: str, begin: datetime, batch: list[dict], *notes: tuple[str, str]
    ) -> None:
        end = begin + timedelta(minutes=rng.randint(3, 9))
        logs = [Log(begin, "info", f"Read {total} records for {day}")]
        logs += [Log(end - timedelta(seconds=20), level, message) for level, message in notes]
        if status == "succeeded":
            logs.append(Log(end, "info", f"Wrote {len(batch)} rows"))
        result.runs.append(Run(number, status, begin, end, total, len(batch), tuple(logs)))
        result.loaded += [Loaded(record, number, end) for record in batch]

    if scenario is Scenario.failed_job:
        attempt(1, "failed", start, [], ("error", "Connection to warehouse lost during write; rolled back"))
    elif scenario is Scenario.duplicate_rows:
        repeated = [r for r in records if fault_rng.random() < fault.severity]
        attempt(1, "succeeded", start, records)
        attempt(2, "succeeded", start + timedelta(minutes=30), repeated)
    elif scenario is Scenario.schema_mismatch:
        old, new = world.renamed_field
        attempt(1, "succeeded", start, records, ("warning", f"Unmapped field '{new}'; '{old}' set to NULL"))
    elif scenario is Scenario.missing_partition:
        attempt(1, "succeeded", start, records)
        result.loaded.clear()  # the run reported success, but the day is not in the table
    elif scenario is Scenario.healthy and rng.random() < 0.05:
        # Ordinary noise: a failure whose retry worked. Without it, "a run
        # failed" would be a perfect and unrealistic clue.
        attempt(1, "failed", start, [], ("error", "Timed out waiting for warehouse lock; rolled back"))
        attempt(2, "succeeded", start + timedelta(minutes=30), records)
    else:
        attempt(1, "succeeded", start, records)
    return result
