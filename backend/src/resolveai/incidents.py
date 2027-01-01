"""Groups alerts into incidents and controls how an incident changes state."""

import uuid

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from resolveai.detection.service import DetectionResult, store_alerts
from resolveai.models import Incident, IncidentAlert

# "resolved" is only reached after a reviewer approved an action and the checks passed.
TRANSITIONS = {
    "detected": {"investigating"},
    "investigating": {"diagnosed", "escalated", "detected"},
    "diagnosed": {"investigating", "detected", "awaiting_approval", "escalated"},
    "awaiting_approval": {"remediating", "escalated", "detected"},
    "remediating": {"verifying", "escalated"},
    "verifying": {"resolved", "escalated"},
    "escalated": {"investigating", "detected"},
}


class IllegalTransition(RuntimeError):
    pass


class StaleVersion(RuntimeError):
    """Someone else changed the incident after the caller read it."""


def transition(session: Session, incident: Incident, expected_version: int, to: str) -> int:
    """Moves the incident only if nobody changed it since expected_version was read."""
    if to not in TRANSITIONS.get(incident.state, set()):
        raise IllegalTransition(f"{incident.state} -> {to}")
    version = session.scalar(
        update(Incident)
        .where(Incident.incident_id == incident.incident_id, Incident.version == expected_version)
        .values(state=to, version=Incident.version + 1)
        .returning(Incident.version)
        .execution_options(synchronize_session=False)
    )
    if version is None:
        raise StaleVersion(str(incident.incident_id))
    session.refresh(incident)
    return version


def record_detection(session: Session, result: DetectionResult) -> uuid.UUID | None:
    """Stores the alerts and adds new ones to the tenant's open incident.

    Returns that incident's ID, or None if the run found nothing.
    """
    alert_ids = store_alerts(session, result)
    if not alert_ids:
        return None
    severity = "critical" if any(f.severity == "critical" for f in result.findings) else "warning"
    linked = set(session.scalars(select(IncidentAlert.alert_id).where(IncidentAlert.alert_id.in_(alert_ids))))
    new = [alert_id for alert_id in alert_ids if alert_id not in linked]

    if new:
        # A partial unique index allows one open incident per tenant, so two
        # detections running together cannot both open one.
        session.execute(
            insert(Incident)
            .values(
                tenant_id=result.tenant_id,
                state="detected",
                severity=severity,
                opened_at=result.as_of,
                last_detected_at=result.as_of,
            )
            .on_conflict_do_nothing(
                index_elements=[Incident.tenant_id], index_where=text("state <> 'resolved'")
            )
        )
    incident = session.scalar(
        select(Incident)
        .where(Incident.tenant_id == result.tenant_id, Incident.state != "resolved")
        .with_for_update()
    )
    if incident is None:
        return None  # every alert belongs to an incident that is already closed

    joined = []
    if new:
        joined = session.scalars(
            insert(IncidentAlert)
            .values(
                [
                    {"alert_id": a, "incident_id": incident.incident_id, "tenant_id": result.tenant_id}
                    for a in new
                ]
            )
            .on_conflict_do_nothing()
            .returning(IncidentAlert.alert_id)
        ).all()
    if severity == "critical":
        incident.severity = severity
    incident.last_detected_at = max(incident.last_detected_at, result.as_of)
    if joined:
        # An earlier conclusion did not consider these alerts, so it no longer
        # stands. A running investigation finds out through the version number.
        if incident.state in ("diagnosed", "escalated", "awaiting_approval"):
            incident.state = "detected"
        incident.version += 1
    session.flush()
    return incident.incident_id
