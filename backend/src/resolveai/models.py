"""Tables owned by ResolveAI itself (schema "platform")."""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    MetaData,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "platform"
EMBEDDING_SIZE = 512


class Base(DeclarativeBase):
    metadata = MetaData(
        schema=SCHEMA,
        naming_convention={
            "pk": "pk_%(table_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        },
    )


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "fingerprint"),
        CheckConstraint("severity IN ('warning', 'critical')", name="severity"),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id: Mapped[str] = mapped_column(String(31))
    fingerprint: Mapped[str] = mapped_column(String(64))
    check_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    subject_day: Mapped[date | None]
    observed: Mapped[float | None]
    expected: Mapped[float | None]
    deviation: Mapped[float | None]
    message: Mapped[str] = mapped_column(String(500))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    times_seen: Mapped[int] = mapped_column(server_default=text("1"))


# The migrations hold the full constraints, grants and row-level security. The
# classes below map only what queries need.


class Incident(Base):
    __tablename__ = "incidents"

    incident_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id: Mapped[str] = mapped_column(String(31))
    state: Mapped[str] = mapped_column(String(20))
    severity: Mapped[str] = mapped_column(String(10))
    version: Mapped[int] = mapped_column(server_default=text("1"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IncidentAlert(Base):
    __tablename__ = "incident_alerts"

    alert_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Alert.alert_id), primary_key=True)
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Incident.incident_id))
    tenant_id: Mapped[str] = mapped_column(String(31))


class Investigation(Base):
    """One run of the agent. Its ID is also the LangGraph thread ID."""

    __tablename__ = "investigations"

    investigation_id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Incident.incident_id))
    tenant_id: Mapped[str] = mapped_column(String(31))
    incident_version: Mapped[int]  # the version this run started from
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(String(60))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Evidence(Base):
    __tablename__ = "evidence"

    evidence_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Investigation.investigation_id))
    tenant_id: Mapped[str] = mapped_column(String(31))
    seq: Mapped[int]
    tool: Mapped[str] = mapped_column(String(60))
    arguments: Mapped[dict] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(200))
    trusted: Mapped[bool]
    status: Mapped[str] = mapped_column(String(10))
    error: Mapped[str | None] = mapped_column(String(300))
    attempts: Mapped[int]
    rows: Mapped[list] = mapped_column(JSONB)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DiagnosisRecord(Base):
    __tablename__ = "diagnoses"

    investigation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(Investigation.investigation_id), primary_key=True
    )
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Incident.incident_id))
    tenant_id: Mapped[str] = mapped_column(String(31))
    outcome: Mapped[str] = mapped_column(String(10))
    body: Mapped[dict] = mapped_column(JSONB)
    escalation_reasons: Mapped[list] = mapped_column(JSONB)
    stop_reason: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DiagnosisCitation(Base):
    __tablename__ = "diagnosis_citations"

    investigation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(DiagnosisRecord.investigation_id), primary_key=True
    )
    evidence_id: Mapped[str] = mapped_column(ForeignKey(Evidence.evidence_id), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(31))


class Document(Base):
    __tablename__ = "documents"

    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id: Mapped[str] = mapped_column(String(31))
    path: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64))


class Chunk(Base):
    __tablename__ = "chunks"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Document.document_id), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(31))
    section: Mapped[str] = mapped_column(String(200))
    text: Mapped[str]
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_SIZE))


class Action(Base):
    __tablename__ = "actions"

    action_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(31))
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Incident.incident_id))
    investigation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(DiagnosisRecord.investigation_id))
    type: Mapped[str] = mapped_column(String(40))
    parameters: Mapped[dict] = mapped_column(JSONB)
    preview: Mapped[list] = mapped_column(JSONB)
    parameter_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    result: Mapped[str | None] = mapped_column(String(500))
    proposed_by: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    __tablename__ = "approvals"

    action_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(Action.action_id), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(31))
    parameter_hash: Mapped[str] = mapped_column(String(64))
    reviewer: Mapped[str] = mapped_column(String(100))
    decision: Mapped[str] = mapped_column(String(10))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditEntry(Base):
    __tablename__ = "audit_log"

    entry_id: Mapped[int] = mapped_column(Identity(always=True), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(31))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("clock_timestamp()"))
    actor: Mapped[str] = mapped_column(String(100))
    event: Mapped[str] = mapped_column(String(40))
    incident_id: Mapped[uuid.UUID]
    action_id: Mapped[uuid.UUID | None]
    detail: Mapped[str | None] = mapped_column(String(500))
