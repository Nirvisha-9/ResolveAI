"""Starts an investigation, or continues one that was interrupted."""

import uuid
from datetime import UTC, datetime

from langsmith import tracing_context
from sqlalchemy import Engine, select

from resolveai.agent.checkpoints import exclusive_saver
from resolveai.agent.workflow import Limits, build_graph
from resolveai.connectors.postgres import TenantConnector
from resolveai.db import tenant_session
from resolveai.incidents import transition
from resolveai.llm.base import LLMProvider
from resolveai.models import Incident, Investigation
from resolveai.tenants import Tenant
from resolveai.tools import ToolContext


class IncidentNotFound(LookupError):
    """Also raised for another tenant's incident, so its existence is not revealed."""


def investigate(
    engine: Engine,
    tenant: Tenant,
    incident_id: uuid.UUID,
    provider: LLMProvider,
    limits: Limits | None = None,
) -> uuid.UUID:
    """Runs to the end and returns the investigation ID. The caller must have authorized the tenant."""
    limits = limits or Limits()
    with tenant_session(engine, tenant.tenant_id) as session:
        incident = session.get(Incident, incident_id)
        if incident is None or incident.tenant_id != tenant.tenant_id:
            raise IncidentNotFound(str(incident_id))

    with exclusive_saver(incident_id) as saver:
        run = _unfinished_or_new(engine, tenant, incident_id, provider)
        with TenantConnector(tenant) as connector:
            ctx = ToolContext(tenant, connector, engine, incident_id, run.investigation_id, run.as_of)
            graph = build_graph(ctx, provider, limits, saver)
            config = {
                "configurable": {"thread_id": str(run.investigation_id)},
                "recursion_limit": limits.graph_steps,
            }
            started = bool(graph.get_state(config).next)
            # LangChain can send traces to a hosted service if an environment
            # variable is set. Customer data must not leave, so that is switched off.
            with tracing_context(enabled=False):
                # None means "continue from the saved state". durability="sync"
                # saves each step before the next one begins.
                graph.invoke(None if started else {"calls_used": 0}, config, durability="sync")
    return run.investigation_id


def _unfinished_or_new(
    engine: Engine, tenant: Tenant, incident_id: uuid.UUID, provider: LLMProvider
) -> Investigation:
    with tenant_session(engine, tenant.tenant_id) as session:
        incident = session.scalar(
            select(Incident).where(Incident.incident_id == incident_id).with_for_update()
        )
        run = session.scalar(
            select(Investigation).where(
                Investigation.incident_id == incident_id, Investigation.finished_at.is_(None)
            )
        )
        if run is None:
            version = transition(session, incident, incident.version, "investigating")
            run = Investigation(
                investigation_id=uuid.uuid4(),
                incident_id=incident_id,
                tenant_id=tenant.tenant_id,
                incident_version=version,
                as_of=incident.last_detected_at,
                provider=provider.name,
                started_at=datetime.now(UTC),
            )
            session.add(run)
        return run
