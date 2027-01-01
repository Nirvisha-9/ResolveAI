"""The investigation as a LangGraph state machine.

    open -> plan -> act -> plan ... -> diagnose -> review -> save
                                          ^          |
                                          +- retry --+

Saved state holds counters, the next tool call and the current draft. The
customer is not part of it: tools get that from ToolContext on every run.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from resolveai.agent import diagnosis as dx
from resolveai.connectors.postgres import MAX_RANGE_DAYS
from resolveai.db import tenant_session
from resolveai.incidents import StaleVersion, transition
from resolveai.llm.base import CaseView, LLMProvider, MetricInfo, ProviderError, ToolSpec
from resolveai.models import DiagnosisCitation, DiagnosisRecord, Incident, Investigation
from resolveai.tools import OPENING_TOOL, TOOLS, ToolContext, call_tool, list_evidence


@dataclass(frozen=True)
class Limits:
    tool_calls: int = 12
    retries: int = 2  # extra attempts per tool call and per provider call
    drafts: int = 2

    @property
    def graph_steps(self) -> int:
        """A second, independent stop: LangGraph raises an error beyond this many steps."""
        return 2 * self.tool_calls + 2 * self.drafts + 5


class State(TypedDict, total=False):
    calls_used: int
    pending: dict[str, Any] | None
    stop_reason: str  # enough_evidence | tool_budget_spent | provider_unavailable
    drafts_used: int
    draft: dict[str, Any]
    problems: list[str]
    outcome: str  # diagnosed | escalated
    diagnosis: dict[str, Any]
    escalation_reasons: list[str]


def build_graph(ctx: ToolContext, provider: LLMProvider, limits: Limits, saver: BaseCheckpointSaver):
    def view(calls_used: int) -> CaseView:
        evidence = list_evidence(ctx)
        last = ctx.tenant.last_complete_day(ctx.as_of)
        days: list[date] = [a.subject_day for a in dx.alerts_in(evidence) if a.subject_day]
        first = min([*days, last - timedelta(days=ctx.tenant.evaluate_days - 1)])
        return CaseView(
            first_day=max(first, last - timedelta(days=MAX_RANGE_DAYS - 1)),
            last_day=last,
            metrics=[MetricInfo(id=m.id, label=m.label, definition=m.definition) for m in ctx.tenant.metrics],
            tools=[
                ToolSpec(name=name, description=t.description, parameters=t.args.model_json_schema())
                for name, t in TOOLS.items()
            ],
            evidence=evidence,
            calls_left=limits.tool_calls - calls_used,
        )

    def ask[T](question: Callable[[], T]) -> T:
        for attempt in range(limits.retries + 1):
            try:
                return question()
            except ProviderError:
                if attempt == limits.retries:
                    raise
        raise AssertionError("unreachable")

    def open_case(_state: State) -> State:
        call_tool(ctx, 0, OPENING_TOOL, {}, limits.retries)  # not counted against the budget
        return {"calls_used": 0, "drafts_used": 0, "problems": []}

    def plan(state: State) -> State:
        if state["calls_used"] >= limits.tool_calls:
            return {"pending": None, "stop_reason": "tool_budget_spent"}
        try:
            call = ask(lambda: provider.next_call(view(state["calls_used"])))
        except ProviderError:
            return {"pending": None, "stop_reason": "provider_unavailable"}
        if call is None:
            return {"pending": None, "stop_reason": "enough_evidence"}
        return {"pending": {"tool": call.tool, "arguments": call.arguments}}

    def act(state: State) -> State:
        number = state["calls_used"] + 1
        name, arguments = state["pending"]["tool"], state["pending"]["arguments"]
        if name not in TOOLS:
            name = f"rejected:{name}"  # includes OPENING_TOOL, which the model may not call
        call_tool(ctx, number, name, arguments, limits.retries)
        return {"calls_used": number, "pending": None}

    def diagnose(state: State) -> State:
        number = state["drafts_used"] + 1
        try:
            draft = ask(lambda: provider.diagnose(view(state["calls_used"]), state["problems"]))
        except ProviderError:
            return {"drafts_used": limits.drafts, "draft": {}, "stop_reason": "provider_unavailable"}
        return {"drafts_used": number, "draft": draft}

    def review(state: State) -> State:
        evidence = list_evidence(ctx)
        result = dx.review(state["draft"], evidence)
        if result.diagnosis is None:
            if state["drafts_used"] < limits.drafts:
                return {"problems": result.problems}
            unavailable = state["stop_reason"] == "provider_unavailable"
            reasons = ["the model did not respond"] if unavailable else result.problems
            return {
                "outcome": "escalated",
                "diagnosis": dx.fallback(evidence, reasons).model_dump(mode="json"),
                "escalation_reasons": reasons,
            }
        return {
            "outcome": "escalated" if result.escalate else "diagnosed",
            "diagnosis": result.diagnosis.model_dump(mode="json"),
            "escalation_reasons": result.escalate,
        }

    def save(state: State) -> State:
        """One transaction, and harmless if repeated after a crash."""
        ids = {"investigation_id": ctx.investigation_id, "tenant_id": ctx.tenant.tenant_id}
        with tenant_session(ctx.engine, ctx.tenant.tenant_id) as session:
            run = session.get_one(Investigation, ctx.investigation_id)
            if run.finished_at is not None:
                return {}
            now = datetime.now(UTC)
            session.add(
                DiagnosisRecord(
                    **ids,
                    incident_id=ctx.incident_id,
                    outcome=state["outcome"],
                    body=state["diagnosis"],
                    escalation_reasons=state["escalation_reasons"],
                    stop_reason=state["stop_reason"],
                    created_at=now,
                )
            )
            session.flush()
            cited = dx.Diagnosis.model_validate(state["diagnosis"]).cited()
            session.add_all(DiagnosisCitation(**ids, evidence_id=e) for e in sorted(cited))
            run.finished_at = now
            incident = session.scalar(
                select(Incident).where(Incident.incident_id == ctx.incident_id).with_for_update()
            )
            try:
                transition(session, incident, run.incident_version, state["outcome"])
            except StaleVersion:
                # Alerts joined while this ran. Keep the result, but ask for a new investigation.
                transition(session, incident, incident.version, "detected")
        return {}

    graph = StateGraph(State)
    for name, node in (
        ("open", open_case),
        ("plan", plan),
        ("act", act),
        ("diagnose", diagnose),
        ("review", review),
        ("save", save),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "open")
    graph.add_edge("open", "plan")
    graph.add_conditional_edges("plan", lambda s: "act" if s["pending"] else "diagnose", ["act", "diagnose"])
    graph.add_edge("act", "plan")
    graph.add_edge("diagnose", "review")
    graph.add_conditional_edges(
        "review", lambda s: "save" if s.get("outcome") else "diagnose", ["save", "diagnose"]
    )
    graph.add_edge("save", END)
    return graph.compile(checkpointer=saver)
