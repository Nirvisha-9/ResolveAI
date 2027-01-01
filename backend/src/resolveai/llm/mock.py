"""The default provider: fixed rules behind the same interface as a real model.

It makes every run offline, free and repeatable. It is not a language model, so
results from it show that the workflow is sound and say nothing about how well a
model reasons. It reads the text of logs and runbooks only to cite them.
"""

from collections import defaultdict
from datetime import date
from typing import Any

from resolveai.agent.diagnosis import SUPPORT, CauseKind, alerts_in, quality_by_day
from resolveai.detection.rules import AlertKind
from resolveai.llm.base import CaseView, ToolCall
from resolveai.tools import EvidenceRecord

MAX_LOGS = 3

# Words a runbook for this cause is likely to contain.
QUERIES = {
    CauseKind.load_not_started: "rows not loaded, no run recorded, load never started, check scheduler",
    CauseKind.load_failed: "load failed, failed run with no later success, read log",
    CauseKind.loaded_rows_missing: "successful run but no rows in reporting, went missing after load",
    CauseKind.duplicate_load: "duplicate rows appear more than once, second successful run same day",
    CauseKind.missing_required_values: "rows missing a required value, empty, renamed field names",
    CauseKind.business_change: "genuine change, source rows and loaded rows match, data is right",
}
MEANING = {
    CauseKind.load_not_started: "the source delivered rows, and no load was recorded",
    CauseKind.load_failed: "the load failed and no later run succeeded",
    CauseKind.loaded_rows_missing: "a run reported success, but rows are absent from reporting",
    CauseKind.duplicate_load: "some rows were loaded more than once",
    CauseKind.missing_required_values: "rows were loaded without a required value",
    CauseKind.business_change: "the data matches the source, so the metric really changed",
}


def find_causes(view: CaseView) -> dict[CauseKind, list[date]]:
    quality = quality_by_day(view.evidence)
    moved = {a.subject_day for a in alerts_in(view.evidence) if a.kind == AlertKind.metric_deviation}
    causes = defaultdict(list)
    for day, facts in sorted(quality.items()):
        for kind, matches in SUPPORT.items():
            if matches(facts) and (kind is not CauseKind.business_change or day in moved):
                causes[kind].append(day)
    return dict(causes)


class MockProvider:
    name = "mock-rules-1"

    def next_call(self, view: CaseView) -> ToolCall | None:
        """Takes the first step of a fixed plan that has not been tried yet."""
        tried = [(e.tool, e.arguments) for e in view.evidence]
        for call in self._plan(view):
            if (call.tool, call.arguments) not in tried:
                return call
        return None

    def _plan(self, view: CaseView):
        window = {"start": view.first_day.isoformat(), "end": view.last_day.isoformat()}
        yield ToolCall(tool="check_data_quality", arguments=window)
        yield ToolCall(tool="get_pipeline_runs", arguments=window)
        alerted = {a.check_id for a in alerts_in(view.evidence)}
        for metric in view.metrics:
            if f"metric:{metric.id}" in alerted:
                yield ToolCall(tool="get_metric_history", arguments={"metric_id": metric.id, **window})
        causes = find_causes(view)
        broken = {d.isoformat() for kind, days in causes.items() if kind != "business_change" for d in days}
        runs = [r for e in view.evidence if e.tool == "get_pipeline_runs" for r in e.rows]
        for run in [r for r in runs if r["batch_day"] in broken][:MAX_LOGS]:
            yield ToolCall(tool="get_pipeline_logs", arguments={"run_id": run["run_id"]})
        for kind in causes:
            yield ToolCall(tool="search_runbooks", arguments={"query": QUERIES[kind]})

    def diagnose(self, view: CaseView, problems: list[str]) -> dict[str, Any]:
        by_tool: dict[str, list[EvidenceRecord]] = defaultdict(list)
        for item in view.evidence:
            by_tool[item.tool].append(item)
        usable = {tool: [e.evidence_id for e in items if e.status == "ok"] for tool, items in by_tool.items()}
        alerts = alerts_in(view.evidence)
        quality = quality_by_day(view.evidence)
        causes = find_causes(view)

        facts = [
            {
                "statement": f"{len(alerts)} alert(s) are open on this incident.",
                "evidence_ids": [e.evidence_id for e in by_tool["get_incident_alerts"]],
            }
        ]
        for day in sorted({d for days in causes.values() for d in days}):
            q = quality[day]
            facts.append(
                {
                    "statement": f"{day}: the source sent {q.source_rows} rows, and {q.loaded_rows} loaded."
                    f" Not loaded: {q.unloaded_rows}. Duplicated: {q.duplicate_rows}."
                    f" Missing a required value: {q.missing_required}."
                    f" Runs succeeded: {q.runs_succeeded}, failed: {q.runs_failed}.",
                    "evidence_ids": usable["check_data_quality"],
                }
            )

        uncertainty = [f"{e.tool} failed: {e.error}." for e in view.evidence if e.status == "error"]
        uncertainty += [
            f"No log lines exist for run {e.arguments['run_id']}."
            for e in by_tool["get_pipeline_logs"]
            if e.status == "empty"
        ]
        if CauseKind.business_change in causes:
            uncertainty.append("The data shows that the business changed, not why.")
        if causes.keys() - {CauseKind.business_change}:
            uncertainty.append(
                "On days with a data problem, a business change could be hidden until the data is repaired."
            )
        if not causes:
            uncertainty.append("No known pattern matches the evidence.")
        if view.calls_left == 0:
            uncertainty.append("The tool budget was used up, so some checks may not have run.")

        logs = by_tool["get_pipeline_logs"]
        logs_complete = bool(logs) and all(e.status == "ok" for e in logs)
        drafted, hypotheses = [], []
        for kind, days in causes.items():
            support = [*usable["check_data_quality"], *usable.get("get_pipeline_runs", [])]
            if kind is CauseKind.business_change:
                support += usable.get("get_metric_history", [])
                sure = len(support) > 2
            elif kind is CauseKind.load_not_started:
                sure = bool(usable.get("get_pipeline_runs"))  # there is no run, so no log to read
            else:
                sure = logs_complete
                support += usable.get("get_pipeline_logs", [])
            drafted.append(
                {
                    "kind": kind.value,
                    "days": [d.isoformat() for d in days],
                    "confidence": "high" if sure else "medium",
                    "evidence_ids": support,
                }
            )
            passages = [
                (e.evidence_id, row["citation"])
                for e in by_tool["search_runbooks"]
                if e.arguments["query"] == QUERIES[kind]
                for row in e.rows
            ]
            if passages:
                source, citation = passages[0]
                hypotheses.append(
                    {
                        "statement": f"A runbook may describe the reason behind {kind.value}.",
                        "evidence_ids": [source],
                        "how_to_check": f"Compare the facts above with {citation}.",
                    }
                )

        summary = "; ".join(f"{MEANING[k]} ({', '.join(map(str, days))})" for k, days in causes.items())
        return {
            "summary": summary[:1].upper() + summary[1:] + "." if summary else "The cause is unknown.",
            "causes": drafted,
            "facts": facts,
            "hypotheses": hypotheses,
            "uncertainty": uncertainty,
        }
