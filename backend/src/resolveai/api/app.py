"""HTTP routes. No route accepts a tenant: it always comes from the signed session."""

import uuid
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from resolveai.agent.checkpoints import AlreadyRunning
from resolveai.agent.service import IncidentNotFound, investigate
from resolveai.api.auth import Sessions, User
from resolveai.db import app_engine, tenant_session
from resolveai.llm.base import LLMProvider
from resolveai.llm.mock import MockProvider
from resolveai.models import Alert, DiagnosisRecord, Evidence, Incident, IncidentAlert, Investigation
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


def create_app(provider: LLMProvider | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.sessions = Sessions.from_environment()
        app.state.engine = app_engine()
        yield
        app.state.engine.dispose()

    app = FastAPI(title="ResolveAI", lifespan=lifespan)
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
        except AlreadyRunning:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This incident is already being investigated."
            ) from None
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

    return app
