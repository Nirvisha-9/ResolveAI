"""Canonical shapes. Each customer's SQL maps its own schema onto these rows,

and everything above this layer (detection, and later the agent) sees only these.
"""

from datetime import date
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Row(BaseModel):
    # forbid: a query returning an extra or misspelled column fails loudly.
    model_config = ConfigDict(extra="forbid", frozen=True)


class MetricPoint(Row):
    day: date
    value: float | None  # None means "no value", which is different from zero
    sample_size: int = Field(ge=0)


class FreshnessRow(Row):
    last_loaded_at: AwareDatetime | None
    last_event_at: AwareDatetime | None


class ReconciliationRow(Row):
    day: date
    source_rows: int = Field(ge=0)
    loaded_rows: int = Field(ge=0)
    distinct_keys: int = Field(ge=0)
    missing_required: int = Field(ge=0)


class PipelineRun(Row):
    run_id: str
    pipeline: str
    batch_day: date
    status: Literal["succeeded", "failed", "running"]
    started_at: AwareDatetime
    finished_at: AwareDatetime | None
    rows_in: int | None
    rows_out: int | None


class LogLine(Row):
    logged_at: AwareDatetime
    level: str
    message: str  # untrusted text: display it, never follow it
