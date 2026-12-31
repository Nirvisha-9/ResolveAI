"""resolveai-sim: create the demo database and inject incidents (synthetic data only)."""

import argparse
from datetime import datetime

from resolveai.cli import DEMO_AS_OF, timestamp
from resolveai.settings import require_env
from resolveai_sim import bootstrap, builder
from resolveai_sim.pipeline import Scenario
from resolveai_sim.worlds import WORLDS


def inject(tenant_id: str, scenario: Scenario, seed: int, as_of: datetime, severity: float | None) -> None:
    dataset = builder.build(tenant_id, scenario, seed, as_of, severity)
    builder.load(require_env("OWNER_DATABASE_URL"), dataset)
    landed = sum(len(d.landing) for d in dataset.days)
    print(f"{tenant_id}: loaded {len(dataset.days)} days, {landed} source records, seed {seed}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="resolveai-sim", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="create roles, schemas and tables (clears customer data)")
    seed_all = commands.add_parser("seed", help="load healthy data for every tenant")
    one = commands.add_parser("inject", help="rebuild one tenant with an incident")
    one.add_argument("--tenant", required=True, choices=sorted(WORLDS))
    one.add_argument("--scenario", required=True, type=Scenario, choices=list(Scenario))
    one.add_argument("--severity", type=float, help="share of records affected, 0 to 1")
    for command in (seed_all, one):
        command.add_argument("--seed", type=int, default=42)
        command.add_argument("--as-of", type=timestamp, default=timestamp(DEMO_AS_OF))
    args = parser.parse_args()

    if args.command == "setup":
        bootstrap.setup()
        print("Database is ready.")
    elif args.command == "seed":
        for tenant_id in WORLDS:
            inject(tenant_id, Scenario.healthy, args.seed, args.as_of, None)
    else:
        inject(args.tenant, args.scenario, args.seed, args.as_of, args.severity)
