"""Runs every configured check for a tenant and stores the resulting alerts."""

import hashlib
import uuid
from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from resolveai.connectors.postgres import TenantConnector
from resolveai.detection.quality import inspect_quality
from resolveai.detection.rules import Finding, check_freshness, check_metric, check_quality
from resolveai.models import Alert
from resolveai.tenants import Tenant


class DetectionResult(BaseModel):
    tenant_id: str
    as_of: datetime
    findings: list[Finding]
    skipped: list[str]


def detect(tenant: Tenant, connector: TenantConnector, as_of: datetime) -> DetectionResult:
    """as_of is always passed in. Nothing here reads the clock, so a run can be replayed exactly."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must include a timezone")
    last = tenant.last_complete_day(as_of)
    days = [last - timedelta(days=n) for n in reversed(range(tenant.evaluate_days))]

    findings: list[Finding] = []
    skipped: list[str] = []
    stale = check_freshness(connector.freshness(as_of), tenant.freshness, as_of)
    if stale:
        findings.append(stale)
    for metric in tenant.metrics:
        start = days[0] - timedelta(days=metric.baseline.lookback_days)
        found, notes = check_metric(metric, connector.metric_history(metric, start, last), days)
        findings += found
        skipped += notes
    findings += check_quality(inspect_quality(connector, days[0], last, as_of))
    return DetectionResult(tenant_id=tenant.tenant_id, as_of=as_of, findings=findings, skipped=skipped)


def fingerprint(tenant_id: str, finding: Finding) -> str:
    """Identity of a problem. Excludes severity and values, which change as it develops."""
    key = "|".join((tenant_id, finding.check_id, finding.kind, finding.subject))
    return hashlib.sha256(key.encode()).hexdigest()


def store_alerts(session: Session, result: DetectionResult) -> list[uuid.UUID]:
    """Upsert, so running detection twice updates an alert instead of adding another."""
    alert_ids = []
    for finding in result.findings:
        values = finding.model_dump(exclude={"subject"})
        statement = insert(Alert).values(
            tenant_id=result.tenant_id,
            fingerprint=fingerprint(result.tenant_id, finding),
            first_seen_at=result.as_of,
            last_seen_at=result.as_of,
            **values,
        )
        alert_id = session.scalar(
            statement.on_conflict_do_update(
                index_elements=[Alert.tenant_id, Alert.fingerprint],
                set_={
                    "severity": statement.excluded.severity,
                    "observed": statement.excluded.observed,
                    "expected": statement.excluded.expected,
                    "deviation": statement.excluded.deviation,
                    "message": statement.excluded.message,
                    "last_seen_at": func.greatest(Alert.last_seen_at, statement.excluded.last_seen_at),
                    "times_seen": Alert.times_seen + 1,
                },
            ).returning(Alert.alert_id)
        )
        alert_ids.append(alert_id)
    return alert_ids
