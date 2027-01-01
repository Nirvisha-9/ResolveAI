"""Data-quality facts for a range of days.

These are facts, not a diagnosis. Detection raises a warning when a day does
not reconcile, and the agent reads the same facts through a tool. In Phase 5
the rules-only baseline will read them too, so the comparison is fair.
"""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from resolveai.connectors.postgres import TenantConnector


class DayQuality(BaseModel):
    model_config = ConfigDict(frozen=True)

    day: date
    source_rows: int
    loaded_rows: int
    unloaded_rows: int  # sent by the source, absent from reporting
    duplicate_rows: int
    missing_required: int
    runs_succeeded: int
    runs_failed: int

    @property
    def reconciles(self) -> bool:
        return not (self.unloaded_rows or self.duplicate_rows or self.missing_required)


def inspect_quality(connector: TenantConnector, start: date, end: date, as_of: datetime) -> list[DayQuality]:
    runs = connector.pipeline_runs(start, end, as_of)
    return [
        DayQuality(
            day=row.day,
            source_rows=row.source_rows,
            loaded_rows=row.loaded_rows,
            unloaded_rows=max(row.source_rows - row.distinct_keys, 0),
            duplicate_rows=row.loaded_rows - row.distinct_keys,
            missing_required=row.missing_required,
            runs_succeeded=sum(r.batch_day == row.day and r.status == "succeeded" for r in runs),
            runs_failed=sum(r.batch_day == row.day and r.status == "failed" for r in runs),
        )
        for row in connector.reconciliation(start, end)
    ]
