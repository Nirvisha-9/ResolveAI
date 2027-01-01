"""HTTP routes. No route accepts a tenant: it always comes from the signed session."""

import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from resolveai import settings
from resolveai.agent.checkpoints import AlreadyRunning
from resolveai.agent.service import IncidentNotFound, investigate
from resolveai.api.auth import Sessions, User
from resolveai.connectors.postgres import TenantConnector
from resolveai.db import app_engine, tenant_session
from resolveai.detection.rules import expected_value
from resolveai.detection.service import detect
from resolveai.incidents import IllegalTransition, record_detection
from resolveai.llm.base import LLMProvider
from resolveai.llm.mock import MockProvider
from resolveai.models import (
    Action,
    Alert,
    AuditEntry,
    DiagnosisRecord,
    Evidence,
    Incident,
    IncidentAlert,
    Investigation,
)
from resolveai.remediation import service as remediation
from resolveai.tenants import load_tenant
from resolveai.tools import EvidenceRecord


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class LoginIn(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - a scheme name, not a secret


class MeOut(BaseModel):
    username: str
    display_name: str
    tenant_id: str
    role: str
    tenant_name: str


class AlertOut(Out):
    alert_id: uuid.UUID
    check_id: str
    kind: str
    severity: str
    subject_day: date | None
    message: str
    first_seen_at: datetime
    last_seen_at: datetime
    times_seen: int


class IncidentOut(Out):
    incident_id: uuid.UUID
    state: str
    severity: str
    version: int
    opened_at: datetime
    last_detected_at: datetime


class DiagnosisOut(Out):
    investigation_id: uuid.UUID
    outcome: str
    body: dict[str, Any]
    escalation_reasons: list[str]
    stop_reason: str
    created_at: datetime


class IncidentDetail(IncidentOut):
    alerts: list[AlertOut]
    diagnosis: DiagnosisOut | None  # the latest one; older ones stay stored


class ActionOut(Out):
    action_id: uuid.UUID
    incident_id: uuid.UUID
    type: str
    parameters: dict[str, Any]
    preview: list[dict[str, Any]]  # per day: reconciliation before and after, rows deleted and inserted
    parameter_hash: str
    status: str
    result: str | None
    proposed_by: str
    created_at: datetime
    expires_at: datetime


class ApproveIn(BaseModel):
    parameter_hash: str = Field(max_length=64, description="Copied from the action that was reviewed.")


class AuditOut(Out):
    at: datetime
    actor: str
    event: str
    action_id: uuid.UUID | None
    detail: str | None


class MetricOut(Out):
    id: str
    label: str
    unit: str
    definition: str


class MetricDay(BaseModel):
    day: date
    value: float | None  # None: no data, which is different from zero
    expected: float | None  # None: too little history to say


class DetectionOut(BaseModel):
    as_of: datetime
    alerts: int
    skipped: list[str]
    incident_id: uuid.UUID | None


WEB_ROOT = settings.REPO_ROOT / "frontend" / "dist"

bearer = HTTPBearer(auto_error=False)


def current_user(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> User:
    user = request.app.state.sessions.user_for(credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Sign in first.", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def reviewer(user: CurrentUser) -> User:
    if user.role != "reviewer":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a reviewer can decide on an action.")
    return user


Reviewer = Annotated[User, Depends(reviewer)]


def database(request: Request, user: CurrentUser) -> Iterator[Session]:
    """A session in which PostgreSQL shows only the signed-in user's tenant."""
    with tenant_session(request.app.state.engine, user.tenant_id) as session:
        yield session


Database = Annotated[Session, Depends(database)]


def find_incident(session: Session, user: User, incident_id: uuid.UUID) -> Incident:
    incident = session.scalar(
        select(Incident).where(Incident.incident_id == incident_id, Incident.tenant_id == user.tenant_id)
    )
    if incident is None:
        # The same answer for "does not exist" and "belongs to someone else".
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.")
    return incident


def incident_detail(session: Session, user: User, incident_id: uuid.UUID) -> IncidentDetail:
    incident = find_incident(session, user, incident_id)
    alerts = session.scalars(
        select(Alert)
        .join(IncidentAlert, IncidentAlert.alert_id == Alert.alert_id)
        .where(IncidentAlert.incident_id == incident_id)
        .order_by(Alert.first_seen_at, Alert.check_id, Alert.subject_day)
    )
    diagnosis = session.scalar(
        select(DiagnosisRecord)
        .where(DiagnosisRecord.incident_id == incident_id)
        .order_by(DiagnosisRecord.created_at.desc())
        .limit(1)
    )
    return IncidentDetail(
        **IncidentOut.model_validate(incident).model_dump(),
        alerts=[AlertOut.model_validate(a) for a in alerts],
        diagnosis=DiagnosisOut.model_validate(diagnosis) if diagnosis else None,
    )


def read_action(session: Session, user: User, action_id: uuid.UUID) -> ActionOut:
    action = session.scalar(
        select(Action).where(Action.action_id == action_id, Action.tenant_id == user.tenant_id)
    )
    if action is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action not found.")
    return ActionOut.model_validate(action)


def create_app(provider: LLMProvider | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.sessions = Sessions.from_environment()
        app.state.engine = app_engine()
        yield
        app.state.engine.dispose()

    app = FastAPI(title="ResolveAI", lifespan=lifespan)

    @app.exception_handler(remediation.NotFound)
    def not_found(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Not found."}, status.HTTP_404_NOT_FOUND)

    @app.exception_handler(remediation.Conflict)
    def conflict(_request: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status.HTTP_409_CONFLICT)

    @app.exception_handler(AlreadyRunning)
    def busy(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse({"detail": "Work on this incident is in progress."}, status.HTTP_409_CONFLICT)

    @app.exception_handler(IllegalTransition)
    def wrong_state(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse(
            {"detail": "The incident's current state does not allow this."}, status.HTTP_409_CONFLICT
        )

    model = provider or MockProvider()

    @app.post("/auth/demo-login")
    def demo_login(body: LoginIn, request: Request) -> LoginOut:
        result = request.app.state.sessions.login(body.username, body.password)
        if result is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password.")
        return LoginOut(access_token=result[0])

    @app.get("/me")
    def me(user: CurrentUser) -> MeOut:
        return MeOut(**user.model_dump(), tenant_name=load_tenant(user.tenant_id).display_name)

    @app.get("/alerts")
    def alerts(user: CurrentUser, session: Database) -> list[AlertOut]:
        rows = session.scalars(
            select(Alert)
            .where(Alert.tenant_id == user.tenant_id)
            .order_by(Alert.last_seen_at.desc(), Alert.check_id, Alert.subject_day)
            .limit(200)
        )
        return [AlertOut.model_validate(row) for row in rows]

    @app.get("/metrics")
    def metrics(user: CurrentUser) -> list[MetricOut]:
        return [MetricOut.model_validate(m) for m in load_tenant(user.tenant_id).metrics]

    @app.get("/metrics/{metric_id}/history")
    def metric_history(
        metric_id: str, user: CurrentUser, days: Annotated[int, Query(ge=7, le=56)] = 28
    ) -> list[MetricDay]:
        """Each day's value beside the value the alert rules expected for it."""
        tenant = load_tenant(user.tenant_id)
        metric = next((m for m in tenant.metrics if m.id == metric_id), None)
        if metric is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Metric not found.")
        last = tenant.last_complete_day(settings.current_time())
        first = last - timedelta(days=days - 1)
        with TenantConnector(tenant) as connector:
            earliest = first - timedelta(days=metric.baseline.lookback_days)
            history = {p.day: p for p in connector.metric_history(metric, earliest, last)}
        return [
            MetricDay(day=day, value=history[day].value, expected=expected_value(metric, history, day))
            for day in (first + timedelta(days=n) for n in range(days))
        ]

    @app.post("/detection-runs")
    def run_detection(user: CurrentUser, request: Request) -> DetectionOut:
        tenant = load_tenant(user.tenant_id)
        with TenantConnector(tenant) as connector:
            result = detect(tenant, connector, settings.current_time())
        with tenant_session(request.app.state.engine, tenant.tenant_id) as session:
            incident_id = record_detection(session, result)
        return DetectionOut(
            as_of=result.as_of, alerts=len(result.findings), skipped=result.skipped, incident_id=incident_id
        )

    @app.get("/incidents")
    def incidents(user: CurrentUser, session: Database) -> list[IncidentOut]:
        rows = session.scalars(
            select(Incident)
            .where(Incident.tenant_id == user.tenant_id)
            .order_by(Incident.opened_at.desc())
            .limit(200)
        )
        return [IncidentOut.model_validate(row) for row in rows]

    @app.get("/incidents/{incident_id}")
    def incident(incident_id: uuid.UUID, user: CurrentUser, session: Database) -> IncidentDetail:
        return incident_detail(session, user, incident_id)

    @app.post("/incidents/{incident_id}/investigate")
    def start_investigation(incident_id: uuid.UUID, user: CurrentUser, request: Request) -> IncidentDetail:
        """Runs to the end before answering. That suits the mock; a slow model needs a worker."""
        engine = request.app.state.engine
        try:
            investigate(engine, load_tenant(user.tenant_id), incident_id, model)
        except IncidentNotFound:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found.") from None
        with tenant_session(engine, user.tenant_id) as session:
            return incident_detail(session, user, incident_id)

    @app.get("/incidents/{incident_id}/evidence")
    def evidence(incident_id: uuid.UUID, user: CurrentUser, session: Database) -> list[EvidenceRecord]:
        """Evidence of the latest investigation. Rows with trusted=false must be shown as plain text."""
        find_incident(session, user, incident_id)
        latest = (
            select(Investigation.investigation_id)
            .where(Investigation.incident_id == incident_id)
            .order_by(Investigation.started_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        rows = session.scalars(
            select(Evidence).where(Evidence.investigation_id == latest).order_by(Evidence.seq)
        )
        return [EvidenceRecord.model_validate(row) for row in rows]

    @app.post("/incidents/{incident_id}/actions", status_code=status.HTTP_201_CREATED)
    def propose_action(incident_id: uuid.UUID, user: CurrentUser, request: Request) -> ActionOut:
        """Takes no parameters: the action follows from the reviewed diagnosis."""
        engine = request.app.state.engine
        action_id = remediation.propose(engine, load_tenant(user.tenant_id), incident_id, user.username)
        with tenant_session(engine, user.tenant_id) as session:
            return read_action(session, user, action_id)

    @app.get("/incidents/{incident_id}/actions")
    def actions(incident_id: uuid.UUID, user: CurrentUser, session: Database) -> list[ActionOut]:
        find_incident(session, user, incident_id)
        rows = session.scalars(
            select(Action).where(Action.incident_id == incident_id).order_by(Action.created_at.desc())
        )
        return [ActionOut.model_validate(row) for row in rows]

    @app.get("/actions/{action_id}")
    def action(action_id: uuid.UUID, user: CurrentUser, session: Database) -> ActionOut:
        return read_action(session, user, action_id)

    @app.post("/actions/{action_id}/approve")
    def approve_action(action_id: uuid.UUID, body: ApproveIn, user: Reviewer, request: Request) -> ActionOut:
        """Repairs and verifies before answering. Repeating the request never repairs twice."""
        engine = request.app.state.engine
        tenant = load_tenant(user.tenant_id)
        remediation.approve(engine, tenant, action_id, user.username, body.parameter_hash)
        with tenant_session(engine, user.tenant_id) as session:
            return read_action(session, user, action_id)

    @app.post("/actions/{action_id}/reject")
    def reject_action(action_id: uuid.UUID, user: Reviewer, request: Request) -> ActionOut:
        engine = request.app.state.engine
        remediation.reject(engine, load_tenant(user.tenant_id), action_id, user.username)
        with tenant_session(engine, user.tenant_id) as session:
            return read_action(session, user, action_id)

    @app.get("/incidents/{incident_id}/audit")
    def audit(incident_id: uuid.UUID, user: CurrentUser, session: Database) -> list[AuditOut]:
        find_incident(session, user, incident_id)
        rows = session.scalars(
            select(AuditEntry).where(AuditEntry.incident_id == incident_id).order_by(AuditEntry.entry_id)
        )
        return [AuditOut.model_validate(row) for row in rows]

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if not request.url.path.startswith("/docs"):  # the API explorer loads scripts from a CDN
            response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        return response

    # Last, so that it only receives paths no route above has claimed.
    if WEB_ROOT.is_dir():
        app.mount("/", StaticFiles(directory=WEB_ROOT, html=True))
    else:

        @app.get("/", include_in_schema=False)
        def no_dashboard() -> RedirectResponse:
            return RedirectResponse("/docs")

    return app
