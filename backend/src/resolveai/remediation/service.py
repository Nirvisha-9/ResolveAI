"""Propose, approve, repair, verify.

The model has no part in this. Code derives the action from a diagnosis that
passed review, a dry run shows its effect, and a reviewer approves exactly that.

The repair and ResolveAI's own records use different logins, so they cannot share
one transaction. Instead, the repair writes its action ID into the customer's
database in the same transaction as the data. If the process dies between the
two, approving again sees that ID and only finishes the bookkeeping.
"""

import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Engine, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from resolveai.agent.checkpoints import incident_lock
from resolveai.agent.diagnosis import CauseKind, Diagnosis
from resolveai.connectors.postgres import TenantConnector
from resolveai.connectors.repair import DayChange, RepairConnector, RepairRefused, is_clean
from resolveai.db import tenant_session
from resolveai.detection.rules import AlertKind, Finding
from resolveai.detection.service import detect, fingerprint
from resolveai.incidents import transition
from resolveai.models import Action, Alert, Approval, AuditEntry, DiagnosisRecord, Incident, IncidentAlert
from resolveai.tenants import Tenant

RELOAD = "reload_days"
CONFIRM = "confirm_business_change"
MAX_DAYS = 14
VALID_FOR = timedelta(hours=24)

# Loading a day again from landing repairs these. Missing required values are not
# here: landing holds the renamed field, so a reload would repeat the problem.
RELOADABLE = {
    CauseKind.load_not_started,
    CauseKind.load_failed,
    CauseKind.loaded_rows_missing,
    CauseKind.duplicate_load,
}


class NotFound(LookupError):
    """Also raised for another tenant's action or incident."""


class Conflict(RuntimeError):
    """The request does not fit the current state. The message is safe to show."""


class NoSafeRepair(Conflict):
    """The incident was escalated to a person."""


def parameter_hash(action: Action) -> str:
    """Covers what the reviewer saw: the customer, the action, its parameters and its preview."""
    content = [
        str(action.action_id),
        action.tenant_id,
        str(action.incident_id),
        action.type,
        action.parameters,
        action.preview,
    ]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def audit(
    session: Session,
    incident: Incident,
    actor: str,
    event: str,
    action_id: uuid.UUID | None = None,
    detail: str | None = None,
) -> None:
    session.add(
        AuditEntry(
            tenant_id=incident.tenant_id,
            actor=actor,
            event=event,
            incident_id=incident.incident_id,
            action_id=action_id,
            detail=detail[:500] if detail else None,
        )
    )


def _locked_incident(session: Session, tenant: Tenant, incident_id: uuid.UUID) -> Incident:
    incident = session.scalar(
        select(Incident)
        .where(Incident.incident_id == incident_id, Incident.tenant_id == tenant.tenant_id)
        .with_for_update()
    )
    if incident is None:
        raise NotFound(str(incident_id))
    return incident


def _find_action(session: Session, tenant: Tenant, action_id: uuid.UUID) -> Action:
    action = session.scalar(
        select(Action).where(Action.action_id == action_id, Action.tenant_id == tenant.tenant_id)
    )
    if action is None:
        raise NotFound(str(action_id))
    return action


# --- propose --------------------------------------------------------------


def propose(engine: Engine, tenant: Tenant, incident_id: uuid.UUID, actor: str) -> uuid.UUID:
    """Turns the latest accepted diagnosis into one action that waits for approval."""
    with tenant_session(engine, tenant.tenant_id) as session:
        _locked_incident(session, tenant, incident_id)
    with incident_lock(incident_id):
        with tenant_session(engine, tenant.tenant_id) as session:
            incident = _locked_incident(session, tenant, incident_id)
            if incident.state != "diagnosed":
                raise Conflict(f"An action needs a diagnosed incident. This one is {incident.state}.")
            version, as_of = incident.version, incident.last_detected_at
            record = session.scalar(
                select(DiagnosisRecord)
                .where(DiagnosisRecord.incident_id == incident_id)
                .order_by(DiagnosisRecord.created_at.desc())
                .limit(1)
            )
        kind, parameters, preview, refusal = _plan(tenant, Diagnosis.model_validate(record.body), as_of)

        with tenant_session(engine, tenant.tenant_id) as session:
            incident = _locked_incident(session, tenant, incident_id)
            if incident.version != version:
                raise Conflict("The incident changed while the repair was being prepared. Investigate again.")
            if refusal:
                transition(session, incident, version, "escalated")
                audit(session, incident, actor, "no_safe_repair", detail=refusal)
            else:
                # Left over from a round that a new alert interrupted.
                session.execute(
                    update(Action)
                    .where(Action.incident_id == incident_id, Action.status == "proposed")
                    .values(status="superseded")
                )
                now = datetime.now(UTC)
                action = Action(
                    action_id=uuid.uuid4(),
                    tenant_id=tenant.tenant_id,
                    incident_id=incident_id,
                    investigation_id=record.investigation_id,
                    type=kind,
                    parameters=parameters,
                    preview=preview,
                    status="proposed",
                    proposed_by=actor,
                    created_at=now,
                    expires_at=now + VALID_FOR,
                )
                action.parameter_hash = parameter_hash(action)
                session.add(action)
                transition(session, incident, version, "awaiting_approval")
                audit(session, incident, actor, "action_proposed", action.action_id, kind)
    if refusal:
        raise NoSafeRepair(f"No safe repair: {refusal}. The incident was escalated.")
    return action.action_id


def _plan(tenant: Tenant, diagnosis: Diagnosis, as_of: datetime) -> tuple[str, dict, list[dict], str | None]:
    """Returns type, parameters, preview, and the reason if nothing safe can be done."""
    kinds = {c.kind for c in diagnosis.causes}
    changed = sorted({d for c in diagnosis.causes if c.kind is CauseKind.business_change for d in c.days})
    parameters = {"reload": [], "accept_change": [d.isoformat() for d in changed], "as_of": as_of.isoformat()}
    if kinds == {CauseKind.business_change}:
        return CONFIRM, parameters, [], None

    unsafe = kinds - RELOADABLE - {CauseKind.business_change}
    if unsafe:
        return RELOAD, {}, [], f"{', '.join(sorted(unsafe))} cannot be repaired by loading the data again"
    days = sorted({d for c in diagnosis.causes if c.kind in RELOADABLE for d in c.days})
    if len(days) > MAX_DAYS:
        return RELOAD, {}, [], f"{len(days)} days are affected and the limit is {MAX_DAYS}"
    try:
        with RepairConnector(tenant) as connector:
            changes = connector.preview(days, as_of)
    except RepairRefused as problem:
        return RELOAD, {}, [], str(problem)
    except DBAPIError:
        return RELOAD, {}, [], "the dry run failed in the customer's database"
    if not all(is_clean(c.after) for c in changes):
        return RELOAD, {}, [], "a dry run shows that the data would still not match the source"
    parameters["reload"] = [d.isoformat() for d in days]
    return RELOAD, parameters, [c.model_dump(mode="json") for c in changes], None


# --- decide ---------------------------------------------------------------


def reject(engine: Engine, tenant: Tenant, action_id: uuid.UUID, reviewer: str) -> None:
    with tenant_session(engine, tenant.tenant_id) as session:
        incident_id = _find_action(session, tenant, action_id).incident_id
    with incident_lock(incident_id), tenant_session(engine, tenant.tenant_id) as session:
        incident = _locked_incident(session, tenant, incident_id)
        action = _find_action(session, tenant, action_id)
        if action.status == "rejected":
            return
        _require_pending(action, incident)
        _decide(session, incident, action, reviewer, "rejected")
        transition(session, incident, incident.version, "escalated")


def approve(engine: Engine, tenant: Tenant, action_id: uuid.UUID, reviewer: str, seen_hash: str) -> None:
    """Records the approval, repairs and verifies. Safe to repeat: the repair runs at most once."""
    with tenant_session(engine, tenant.tenant_id) as session:
        incident_id = _find_action(session, tenant, action_id).incident_id
    with incident_lock(incident_id):
        expired = False
        with tenant_session(engine, tenant.tenant_id) as session:
            incident = _locked_incident(session, tenant, incident_id)
            action = _find_action(session, tenant, action_id)
            if action.status in ("succeeded", "failed"):
                return
            if seen_hash != action.parameter_hash or seen_hash != parameter_hash(action):
                raise Conflict("This is not the action that was previewed. Read it again before approving.")
            if action.status != "approved":  # "approved" means an earlier attempt was interrupted
                _require_pending(action, incident)
                if reviewer == action.proposed_by:
                    raise Conflict("The person who proposed an action cannot approve it.")
                if datetime.now(UTC) >= action.expires_at:
                    expired = True
                    action.status = "expired"
                    transition(session, incident, incident.version, "escalated")
                    audit(session, incident, reviewer, "action_expired", action_id)
                else:
                    _decide(session, incident, action, reviewer, "approved")
                    transition(session, incident, incident.version, "remediating")
        if expired:
            raise Conflict("The action expired, so the incident was escalated.")
        _carry_out(engine, tenant, action, reviewer)


def _require_pending(action: Action, incident: Incident) -> None:
    if action.status != "proposed":
        raise Conflict(f"This action is already {action.status}.")
    if incident.state != "awaiting_approval":
        raise Conflict(f"The incident is {incident.state}, so this action no longer applies.")


def _decide(session: Session, incident: Incident, action: Action, reviewer: str, decision: str) -> None:
    session.add(
        Approval(
            action_id=action.action_id,
            tenant_id=action.tenant_id,
            parameter_hash=action.parameter_hash,
            reviewer=reviewer,
            decision=decision,
            decided_at=datetime.now(UTC),
        )
    )
    action.status = decision
    audit(session, incident, reviewer, f"action_{decision}", action.action_id)


# --- repair and verify ----------------------------------------------------


def _carry_out(engine: Engine, tenant: Tenant, action: Action, actor: str) -> None:
    as_of = datetime.fromisoformat(action.parameters["as_of"])
    days = [date.fromisoformat(d) for d in action.parameters["reload"]]
    accepted = {date.fromisoformat(d) for d in action.parameters["accept_change"]}

    if action.type == RELOAD:
        try:
            with RepairConnector(tenant) as connector:
                approved = [DayChange.model_validate(c) for c in action.preview]
                connector.apply(action.action_id, days, as_of, approved)
        except RepairRefused as problem:
            _finish(engine, tenant, action, actor, [f"Rolled back: {problem}."], [])
            return
        except DBAPIError:
            # The connection may have died after the commit. Asking again is safe,
            # so the action stays approved and the caller can retry.
            raise Conflict("The customer's database did not respond. Approve again to retry.") from None

    with tenant_session(engine, tenant.tenant_id) as session:
        incident = _locked_incident(session, tenant, action.incident_id)
        if incident.state == "remediating":
            transition(session, incident, incident.version, "verifying")
            audit(session, incident, actor, "repair_applied", action.action_id)
        as_of = max(as_of, incident.last_detected_at)
    with TenantConnector(tenant) as connector:
        findings = detect(tenant, connector, as_of).findings
    # A metric may stay unusual only on a day whose change the reviewer accepted.
    expected = [f for f in findings if f.kind is AlertKind.metric_deviation and f.subject_day in accepted]
    remaining = [f"Still failing: {f.message}" for f in findings if f not in expected]
    _finish(engine, tenant, action, actor, remaining, expected)


def _finish(
    engine: Engine,
    tenant: Tenant,
    action: Action,
    actor: str,
    problems: list[str],
    expected: list[Finding],
) -> None:
    with tenant_session(engine, tenant.tenant_id) as session:
        incident = _locked_incident(session, tenant, action.incident_id)
        stored = _find_action(session, tenant, action.action_id)
        stored.status = "failed" if problems else "succeeded"
        stored.result = (" ".join(problems) or "Verified: every check passes.")[:500]
        transition(session, incident, incident.version, "escalated" if problems else "resolved")
        audit(session, incident, actor, f"incident_{incident.state}", action.action_id, stored.result)
        if not problems:
            _retire_cleared_alerts(session, tenant, incident, expected)


def _retire_cleared_alerts(
    session: Session, tenant: Tenant, incident: Incident, expected: list[Finding]
) -> None:
    """If a repaired problem comes back, it must raise a new alert and a new incident.

    Accepted business changes keep their fingerprint, so the same day stays quiet.
    """
    keep = {fingerprint(tenant.tenant_id, f) for f in expected}
    alerts = session.scalars(
        select(Alert)
        .join(IncidentAlert, IncidentAlert.alert_id == Alert.alert_id)
        .where(IncidentAlert.incident_id == incident.incident_id)
    )
    for alert in alerts:
        if alert.fingerprint not in keep:
            closed = f"{alert.fingerprint}|{incident.incident_id}"
            alert.fingerprint = hashlib.sha256(closed.encode()).hexdigest()
