"""resolveai: run detection and inspect evidence from the terminal."""

import argparse
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from resolveai import settings
from resolveai.connectors.postgres import TenantConnector
from resolveai.detection.quality import inspect_quality
from resolveai.detection.service import detect, store_alerts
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
    engine = create_engine(settings.require_env("DATABASE_URL"))
    with Session(engine) as session, session.begin():
        store_alerts(session, result)
    engine.dispose()

    print(f"{tenant.display_name}, as of {args.as_of.isoformat()}: {len(result.findings)} alert(s)")
    for finding in result.findings:
        print(f"  [{finding.severity:<8}] {finding.kind:<16} {finding.message}")
    for note in result.skipped:
        print(f"  [skipped ] {note}")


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
    args = parser.parse_args()
    args.handler(args)
