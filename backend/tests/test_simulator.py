"""The simulator must be reproducible, and faults must be contained."""

from pathlib import Path

import pytest
from conftest import AS_OF

from resolveai.settings import REPO_ROOT
from resolveai_sim.builder import build
from resolveai_sim.pipeline import Scenario
from resolveai_sim.worlds import WORLDS

FAULTS = [s for s in Scenario if s is not Scenario.healthy]


@pytest.mark.parametrize("tenant_id", WORLDS)
def test_same_seed_same_data_different_seed_different_data(tenant_id):
    args = (tenant_id, Scenario.schema_mismatch)
    assert build(*args, 7, AS_OF).days == build(*args, 7, AS_OF).days
    assert build(*args, 7, AS_OF).days != build(*args, 8, AS_OF).days


@pytest.mark.parametrize("tenant_id", WORLDS)
@pytest.mark.parametrize("scenario", FAULTS)
def test_fault_changes_only_its_own_days(tenant_id, scenario):
    healthy = build(tenant_id, Scenario.healthy, 42, AS_OF)
    faulty = build(tenant_id, scenario, 42, AS_OF)
    changed = {a.day for a, b in zip(healthy.days, faulty.days, strict=True) if a != b}
    assert changed == faulty.fault.days


@pytest.mark.parametrize("tenant_id", WORLDS)
def test_only_a_business_change_alters_what_customers_did(tenant_id):
    healthy = build(tenant_id, Scenario.healthy, 42, AS_OF)
    for scenario in FAULTS:
        faulty = build(tenant_id, scenario, 42, AS_OF)
        # Compare values, ignoring field names, since schema drift renames a field.
        same = all(
            [list(r.values()) for r in a.landing] == [list(r.values()) for r in b.landing]
            for a, b in zip(healthy.days, faulty.days, strict=True)
        )
        assert same is (scenario is not Scenario.business_change), scenario


def test_engine_never_references_the_simulator_or_answer_key():
    engine = REPO_ROOT / "backend" / "src" / "resolveai"
    files = [*engine.rglob("*.py"), *(REPO_ROOT / "tenants").rglob("*.*")]
    assert len(files) > 15
    for path in files:
        code = Path(path).read_text()
        for forbidden in ("import resolveai_sim", "from resolveai_sim", "eval_private", "EVAL_DATABASE_URL"):
            assert forbidden not in code, f"{path} mentions {forbidden}"


def test_engine_has_no_customer_specific_code():
    engine = REPO_ROOT / "backend" / "src" / "resolveai"
    for path in engine.rglob("*.py"):
        code = path.read_text().lower()
        assert "retailco" not in code and "fleetco" not in code, path
