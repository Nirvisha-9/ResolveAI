"""Tenant configuration: the typed form of tenants/<id>/tenant.yaml."""

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from resolveai import settings

TENANT_ID = re.compile(r"^[a-z][a-z0-9_]{1,30}$")


class Strict(BaseModel):
    # extra="forbid" turns a typo in a YAML key into an error instead of a
    # silently ignored threshold.
    model_config = ConfigDict(extra="forbid", frozen=True)


class Threshold(Strict):
    warning: float = Field(gt=0)
    critical: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.critical < self.warning:
            raise ValueError("critical must be at least warning")
        return self


class Baseline(Strict):
    method: Literal["same_weekday", "trailing"]
    periods: int = Field(ge=3, le=60)

    @property
    def lookback_days(self) -> int:
        return self.periods * 7 if self.method == "same_weekday" else self.periods


class Metric(Strict):
    id: str
    label: str
    unit: str
    definition: str
    query: str = Field(pattern=r"^[a-z0-9_]+$")  # becomes a file name
    baseline: Baseline
    comparison: Literal["relative", "absolute"]
    drop: Threshold
    rise: Threshold


class Freshness(Strict):
    warning_hours: float = Field(gt=0)
    critical_hours: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered(self):
        if self.critical_hours < self.warning_hours:
            raise ValueError("critical_hours must be at least warning_hours")
        return self


class Tenant(Strict):
    tenant_id: str
    display_name: str
    description: str
    timezone: str
    reader_url_env: str
    repair_url_env: str
    evaluate_days: int = Field(ge=1, le=14)
    freshness: Freshness
    metrics: tuple[Metric, ...] = Field(min_length=1)

    @field_validator("tenant_id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not TENANT_ID.match(value):
            raise ValueError("tenant_id must be lowercase letters, digits or underscores")
        return value

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    def last_complete_day(self, as_of: datetime) -> date:
        """Yesterday, in the customer's own timezone."""
        return as_of.astimezone(ZoneInfo(self.timezone)).date() - timedelta(days=1)


def load_tenant(tenant_id: str, root: Path | None = None) -> Tenant:
    # Validate before building a path, so "../x" can never reach the filesystem.
    if not TENANT_ID.match(tenant_id):
        raise ValueError(f"invalid tenant id: {tenant_id!r}")
    path = (root or settings.tenants_dir()) / tenant_id / "tenant.yaml"
    if not path.is_file():
        raise ValueError(f"unknown tenant: {tenant_id}")
    tenant = Tenant.model_validate(yaml.safe_load(path.read_text()))
    if tenant.tenant_id != tenant_id:
        raise ValueError(f"{path} declares tenant_id {tenant.tenant_id!r}")
    return tenant


def list_tenants() -> list[str]:
    return sorted(p.parent.name for p in settings.tenants_dir().glob("*/tenant.yaml"))
