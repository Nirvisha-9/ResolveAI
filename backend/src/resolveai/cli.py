"""resolveai: run detection, investigate incidents and inspect evidence from the terminal."""

import argparse
from datetime import datetime, timedelta

from sqlalchemy import select

from resolveai.agent.service import investigate
from resolveai.connectors.postgres import TenantConnector
from resolveai.db import app_engine, tenant_session
from resolveai.detection.quality import inspect_quality
from resolveai.detection.service import detect
from resolveai.incidents import record_detection
from resolveai.llm.mock import MockProvider
from resolveai.models import DiagnosisRecord, Evidence, Incident
from resolveai.retrieval import index_runbooks, read_runbooks
from resolveai.tenants import list_tenants, load_tenant

DEMO_AS_OF = "2026-06-30T12:00:00+00:00"


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("include a UTC offset, e.g. 2026-06-30T12:00:00+00:00")
    return parsed


def run_detect(args) -> None:
    tenant = load_tenant(args.tenant)
    with TenantConnector(tenant) as connector:
        result = detect(tenant, connector, args.as_of)
    engine = app_engine()
    with tenant_session(engine, tenant.tenant_id) as session:
        incident_id = record_detection(session, result)
    engine.dispose()

    print(f"{tenant.display_name}, as of {args.as_of.isoformat()}: {len(result.findings)} alert(s)")
    for finding in result.findings:
        print(f"  [{finding.severity:<8}] {finding.kind:<16} {finding.message}")
    for note in result.skipped:
        print(f"  [skipped ] {note}")
    if incident_id:
        print(f"Incident {incident_id}")


def run_quality(args) -> None:
    tenant = load_tenant(args.tenant)
    last = tenant.last_complete_day(args.as_of)
    with TenantConnector(tenant) as connector:
        rows = inspect_quality(connector, last - timedelta(days=args.days - 1), last, args.as_of)
    print("day         source  loaded  unloaded  duplicate  null_req  runs ok/failed")
    for r in rows:
        print(
            f"{r.day}  {r.source_rows:>6}  {r.loaded_rows:>6}  {r.unloaded_rows:>8}  "
            f"{r.duplicate_rows:>9}  {r.missing_required:>8}  {r.runs_succeeded}/{r.runs_failed}"
        )


def run_index(args) -> None:
    engine = app_engine()
    for tenant_id in [args.tenant] if args.tenant else list_tenants():
        files = read_runbooks(tenant_id)
        with tenant_session(engine, tenant_id) as session:
            written = index_runbooks(session, tenant_id, files)
        print(f"{tenant_id}: {len(files)} runbook(s), {written} new or changed")
    engine.dispose()


def run_investigate(args) -> None:
    tenant = load_tenant(args.tenant)
    engine = app_engine()
    with tenant_session(engine, tenant.tenant_id) as session:
        incident = session.scalar(
            select(Incident).where(Incident.tenant_id == tenant.tenant_id, Incident.state != "resolved")
        )
    if incident is None:
        print("No open incident. Run detect first.")
        return
    investigation_id = investigate(engine, tenant, incident.incident_id, MockProvider())
    with tenant_session(engine, tenant.tenant_id) as session:
        record = session.get_one(DiagnosisRecord, investigation_id)
        evidence = session.scalars(
            select(Evidence).where(Evidence.investigation_id == investigation_id).order_by(Evidence.seq)
        ).all()
    engine.dispose()

    body = record.body
    print(f"Incident {incident.incident_id}: {record.outcome.upper()} ({record.stop_reason})")
    print(f"  {body['summary']}")
    for cause in body["causes"]:
        print(
            f"  cause       {cause['kind']} on {', '.join(cause['days'])}, {cause['confidence']} confidence"
        )
    for fact in body["facts"]:
        print(f"  fact        {fact['statement']} [{', '.join(fact['evidence_ids'])}]")
    for idea in body["hypotheses"]:
        print(f"  hypothesis  {idea['statement']} {idea['how_to_check']} [{', '.join(idea['evidence_ids'])}]")
    for note in body["uncertainty"]:
        print(f"  uncertain   {note}")
    for reason in record.escalation_reasons:
        print(f"  escalated   {reason}")
    print("Evidence")
    for e in evidence:
        print(f"  {e.evidence_id}  {e.status:<5}  {e.tool:<20} {len(e.rows):>3} row(s)  {e.source}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="resolveai", description=__doc__)
    commands = parser.add_subparsers(required=True)
    for name, handler, summary in (
        ("detect", run_detect, "run alert checks and store alerts"),
        ("quality", run_quality, "show data-quality evidence per day"),
    ):
        command = commands.add_parser(name, help=summary)
        command.add_argument("--tenant", required=True, choices=list_tenants())
        command.add_argument("--as-of", type=timestamp, default=timestamp(DEMO_AS_OF))
        command.set_defaults(handler=handler)
        if name == "quality":
            command.add_argument("--days", type=int, default=5)
    command = commands.add_parser("index", help="store runbooks for search")
    command.add_argument("--tenant", choices=list_tenants(), help="default: every customer")
    command.set_defaults(handler=run_index)
    command = commands.add_parser("investigate", help="investigate the open incident (mock model)")
    command.add_argument("--tenant", required=True, choices=list_tenants())
    command.set_defaults(handler=run_investigate)
    args = parser.parse_args()
    args.handler(args)
