"""Repairs: previewed, approved by someone else, applied once, verified."""

import os
import threading
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from conftest import AS_OF
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from resolveai.agent.service import investigate
from resolveai.api.app import create_app
from resolveai.connectors.postgres import TenantConnector
from resolveai.connectors.repair import RepairConnector
from resolveai.db import tenant_session
from resolveai.detection.rules import AlertKind, Finding, Severity
from resolveai.detection.service import DetectionResult, detect
from resolveai.incidents import record_detection
from resolveai.llm.mock import MockProvider
from resolveai.models import Action, AuditEntry, Incident
from resolveai.remediation import service
from resolveai.remediation.service import Conflict, NoSafeRepair, NotFound, approve, propose, reject
from resolveai.tenants import load_tenant
from resolveai_sim import builder
from resolveai_sim.pipeline import Scenario
from resolveai_sim.worlds import WORLDS

pytestmark = pytest.mark.db
RELOADABLE = [
    Scenario.stale_data,
    Scenario.failed_job,
    Scenario.duplicate_rows,
    Scenario.missing_partition,
]


class Case:
    """A diagnosed incident and the steps people take on it."""

    def __init__(self, app, connect, tenant_id, incident_id):
        self.app, self.connect, self.incident_id = app, connect, incident_id
        self.tenant = load_tenant(tenant_id)
        investigate(app, self.tenant, incident_id, MockProvider())

    def propose(self) -> Action:
        return self.action(propose(self.app, self.tenant, self.incident_id, "ana"))

    def approve(self, action, reviewer="rev", seen=None):
        approve(self.app, self.tenant, action.action_id, reviewer, seen or action.parameter_hash)
        return self.action(action.action_id)

    def action(self, action_id) -> Action:
        with tenant_session(self.app, self.tenant.tenant_id) as session:
            return session.get_one(Action, action_id)

    @property
    def state(self):
        with tenant_session(self.app, self.tenant.tenant_id) as session:
            return session.get_one(Incident, self.incident_id).state

    @property
    def events(self):
        with tenant_session(self.app, self.tenant.tenant_id) as session:
            return list(session.scalars(select(AuditEntry.event).order_by(AuditEntry.entry_id)))

    def sql(self, statement):
        with self.connect("OWNER_DATABASE_URL") as owner:
            cursor = owner.execute(statement)
            return cursor.fetchall() if cursor.description else None

    def rows(self):
        table = f"{self.tenant.tenant_id}.{WORLDS[self.tenant.tenant_id].reporting_table}"
        return self.sql(f"SELECT * FROM {table} ORDER BY row_id")

    def repairs(self):
        return self.sql(f"SELECT count(*) FROM {self.tenant.tenant_id}.resolveai_repairs")[0][0]


@pytest.fixture
def case(load_scenario, run_detection, app, connect):
    def _case(tenant_id, scenario):
        load_scenario(tenant_id, scenario)
        return Case(app, connect, tenant_id, run_detection(tenant_id))

    return _case


@pytest.mark.parametrize("tenant_id", WORLDS)
@pytest.mark.parametrize("scenario", RELOADABLE)
def test_repair_restores_exactly_what_the_source_sent(case, tenant_id, scenario):
    c = case(tenant_id, scenario)
    untouched = c.rows()
    action = c.propose()
    assert c.state == "awaiting_approval"
    assert c.rows() == untouched and c.repairs() == 0  # the preview changed nothing
    assert any(d["before"] != d["after"] for d in action.preview)

    done = c.approve(action)
    assert (done.status, c.state) == ("succeeded", "resolved"), done.result
    with TenantConnector(c.tenant) as connector:
        assert detect(c.tenant, connector, AS_OF).findings == []
    assert c.events == ["action_proposed", "action_approved", "repair_applied", "incident_resolved"]


def test_approving_twice_repairs_once(case):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    c.approve(action)
    rows = c.rows()
    assert c.approve(action).status == "succeeded"
    assert c.rows() == rows and c.repairs() == 1


def test_two_simultaneous_approvals_repair_once(case):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    errors, barrier = [], threading.Barrier(2)

    def go():
        barrier.wait()
        try:
            c.approve(action)
        except Exception as error:
            errors.append(type(error).__name__)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert set(errors) <= {"AlreadyRunning"}
    assert c.repairs() == 1 and c.state == "resolved"


def test_crash_after_the_repair_is_finished_by_approving_again(case, monkeypatch):
    c = case("fleetco", Scenario.failed_job)
    action = c.propose()
    original = RepairConnector.apply

    def commit_then_die(self, *args):
        original(self, *args)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(RepairConnector, "apply", commit_then_die)
        c.approve(action)
    assert (c.state, c.repairs()) == ("remediating", 1)
    rows = c.rows()
    assert c.approve(action).status == "succeeded"
    assert c.rows() == rows and c.repairs() == 1 and c.state == "resolved"


def test_unreachable_database_leaves_the_approval_open_for_a_retry(case, monkeypatch):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()

    def down(*_):
        raise OperationalError("", {}, Exception("down"))

    with monkeypatch.context() as patch, pytest.raises(Conflict, match="Approve again"):
        patch.setattr(RepairConnector, "apply", down)
        c.approve(action)
    assert c.approve(action).status == "succeeded"


# --- an approval covers exactly what was reviewed -------------------------


def test_approval_needs_the_hash_of_what_was_shown(case):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    with pytest.raises(Conflict, match="not the action"):
        c.approve(action, seen="0" * 64)
    assert c.state == "awaiting_approval"


@pytest.mark.parametrize("already_approved", [False, True])
def test_changed_parameters_void_the_approval(case, already_approved, monkeypatch):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    if already_approved:  # interrupted between approval and repair
        with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
            patch.setattr(service, "_carry_out", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
            c.approve(action)
    c.sql("""UPDATE platform.actions SET parameters = jsonb_set(parameters, '{reload}', '["2026-06-01"]')""")
    with pytest.raises(Conflict, match="not the action"):
        c.approve(action)
    assert c.repairs() == 0


def test_application_login_cannot_change_a_proposal(case, connect):
    import psycopg

    case("retailco", Scenario.failed_job).propose()
    for statement in ("UPDATE platform.actions SET parameters = '{}'", "DELETE FROM platform.audit_log"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connect("DATABASE_URL").execute(statement)


def test_proposer_cannot_approve_their_own_action(case):
    c = case("retailco", Scenario.failed_job)
    with pytest.raises(Conflict, match="cannot approve"):
        c.approve(c.propose(), reviewer="ana")


def test_expired_action_is_refused_and_escalated(case, monkeypatch):
    monkeypatch.setattr(service, "VALID_FOR", timedelta(seconds=-1))
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    assert action.expires_at < datetime.now(UTC)
    with pytest.raises(Conflict, match="expired"):
        c.approve(action)
    assert (c.action(action.action_id).status, c.state, c.repairs()) == ("expired", "escalated", 0)


def test_rejected_action_escalates_and_cannot_be_approved_later(case):
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    reject(c.app, c.tenant, action.action_id, "rev")
    assert c.state == "escalated"
    with pytest.raises(Conflict, match="already rejected"):
        c.approve(action)
    assert c.repairs() == 0


def test_new_alert_withdraws_a_waiting_action(case):
    c = case("retailco", Scenario.failed_job)
    old = c.propose()
    late = Finding(
        check_id="late",
        kind=AlertKind.data_quality,
        severity=Severity.warning,
        subject="late",
        subject_day=AS_OF.date() - timedelta(days=1),
        message="late",
    )
    with tenant_session(c.app, "retailco") as session:
        record_detection(
            session, DetectionResult(tenant_id="retailco", as_of=AS_OF, findings=[late], skipped=[])
        )
    with pytest.raises(Conflict, match="no longer applies"):
        c.approve(old)
    investigate(c.app, c.tenant, c.incident_id, MockProvider())
    new = c.propose()
    assert c.action(old.action_id).status == "superseded"
    assert c.approve(new).status == "succeeded"


# --- repairs that must not go through -------------------------------------


def test_repair_is_rolled_back_when_the_result_is_still_wrong(case):
    """Landing loses a required field after the preview. Row counts stay the same."""
    c = case("retailco", Scenario.failed_job)
    action = c.propose()
    c.sql(
        "UPDATE retailco.orders_landing SET payload = payload - 'amount_cents'"
        " WHERE batch_date = '2026-06-29'"
    )
    rows = c.rows()
    done = c.approve(action)
    assert done.status == "failed" and "still does not match" in done.result
    assert c.rows() == rows and c.repairs() == 0 and c.state == "escalated"


def test_repair_is_refused_when_the_data_changed_after_the_preview(case):
    c = case("retailco", Scenario.duplicate_rows)
    action = c.propose()
    c.sql("DELETE FROM retailco.orders WHERE row_id = (SELECT max(row_id) FROM retailco.orders)")
    rows = c.rows()
    done = c.approve(action)
    assert done.status == "failed" and "changed after the preview" in done.result
    assert c.rows() == rows and c.state == "escalated"


def test_running_load_blocks_the_repair(case):
    c = case("retailco", Scenario.stale_data)
    c.sql(
        "INSERT INTO retailco.pipeline_runs (run_id, pipeline_name, batch_date, status, started_at)"
        " VALUES ('now', 'orders_nightly', '2026-06-29', 'running', '2026-06-30T11:59Z')"
    )
    with pytest.raises(NoSafeRepair, match="still running"):
        c.propose()
    assert c.state == "escalated"


@pytest.mark.parametrize("tenant_id", WORLDS)
def test_renamed_field_has_no_safe_repair(case, tenant_id):
    c = case(tenant_id, Scenario.schema_mismatch)
    with pytest.raises(NoSafeRepair, match="missing_required_values"):
        c.propose()
    assert c.state == "escalated" and c.events == ["no_safe_repair"]


def test_dry_run_exposes_a_second_fault_hidden_behind_the_first(load_scenario, run_detection, app, connect):
    """The load failed, and the source had renamed a field the same day."""
    drift = builder.build("retailco", Scenario.schema_mismatch, 42, AS_OF)
    failed = builder.build("retailco", Scenario.failed_job, 42, AS_OF)
    last = replace(failed.days[-1], landing=drift.days[-1].landing)
    builder.load(os.environ["OWNER_DATABASE_URL"], replace(failed, days=[*failed.days[:-1], last]))
    c = Case(app, connect, "retailco", run_detection("retailco"))
    with pytest.raises(NoSafeRepair, match="dry run"):
        c.propose()
    assert c.repairs() == 0 and c.state == "escalated"


# --- business changes, and what happens afterwards ------------------------


@pytest.mark.parametrize("tenant_id", WORLDS)
def test_reviewer_confirms_a_real_change_and_it_stays_closed(case, run_detection, tenant_id):
    c = case(tenant_id, Scenario.business_change)
    rows = c.rows()
    action = c.propose()
    assert action.type == "confirm_business_change" and action.preview == []
    assert c.approve(action).status == "succeeded"
    assert c.state == "resolved" and c.rows() == rows and c.repairs() == 0
    assert run_detection(tenant_id) is None  # the same low day does not open it again


def test_repaired_problem_that_returns_opens_a_new_incident(case, run_detection):
    c = case("retailco", Scenario.missing_partition)
    c.approve(c.propose())
    assert run_detection("retailco") is None
    c.sql("DELETE FROM retailco.orders WHERE run_id LIKE 'repair-%'")
    again = run_detection("retailco")
    assert again and again != c.incident_id


def test_mixed_incident_reloads_one_day_and_accepts_the_other(run_detection, load_scenario, app, connect):
    decline = builder.build("retailco", Scenario.business_change, 42, AS_OF)
    failure = builder.build("retailco", Scenario.failed_job, 42, AS_OF)
    mixed = replace(failure, days=[*decline.days[:-1], failure.days[-1]])
    builder.load(os.environ["OWNER_DATABASE_URL"], mixed)
    c = Case(app, connect, "retailco", run_detection("retailco"))
    action = c.propose()
    assert action.parameters["reload"] == ["2026-06-29"]
    assert action.parameters["accept_change"] == ["2026-06-28"]
    assert c.approve(action).status == "succeeded"


def test_decline_hidden_behind_a_failed_load_is_not_closed(run_detection, load_scenario, app, connect):
    """After the reload the data is right but sales really fell. Nobody has accepted that yet."""
    decline = builder.build("retailco", Scenario.business_change, 42, AS_OF)
    failure = builder.build("retailco", Scenario.failed_job, 42, AS_OF)
    both = replace(failure.days[-1], landing=decline.days[-1].landing)
    builder.load(os.environ["OWNER_DATABASE_URL"], replace(failure, days=[*failure.days[:-1], both]))
    c = Case(app, connect, "retailco", run_detection("retailco"))
    done = c.approve(c.propose())
    assert done.status == "failed" and "below its expected value" in done.result
    assert c.state == "escalated" and c.repairs() == 1  # the repair itself was right and is kept


# --- access ---------------------------------------------------------------


def test_other_customer_cannot_propose_approve_or_reject(case):
    c = case("retailco", Scenario.failed_job)
    other = load_tenant("fleetco")
    with pytest.raises(NotFound):
        propose(c.app, other, c.incident_id, "x")
    action = c.propose()
    with pytest.raises(NotFound):
        approve(c.app, other, action.action_id, "x", action.parameter_hash)
    with pytest.raises(NotFound):
        reject(c.app, other, action.action_id, "x")
    assert c.state == "awaiting_approval"


def test_api_flow_with_roles(load_scenario, run_detection):
    load_scenario("retailco", Scenario.failed_job)
    incident = f"/incidents/{run_detection('retailco')}"
    with TestClient(create_app()) as client:

        def sign_in(name):
            body = {"username": name, "password": os.environ["DEMO_LOGIN_PASSWORD"]}
            token = client.post("/auth/demo-login", json=body).json()["access_token"]
            return {"Authorization": f"Bearer {token}"}

        analyst, reviewer, outsider = map(sign_in, ("dana.retail", "rosa.retail", "femi.fleet"))
        assert client.post(f"{incident}/actions", headers=analyst).status_code == 409  # not diagnosed yet
        client.post(f"{incident}/investigate", headers=analyst)
        action = client.post(f"{incident}/actions", headers=analyst)
        assert action.status_code == 201
        url, body = (
            f"/actions/{action.json()['action_id']}",
            {"parameter_hash": action.json()["parameter_hash"]},
        )

        assert client.post(f"{incident}/investigate", headers=analyst).status_code == 409
        assert client.post(f"{url}/approve", headers=analyst, json=body).status_code == 403
        assert client.post(f"{url}/reject", headers=analyst).status_code == 403
        for method, path in (("GET", url), ("POST", f"{url}/approve"), ("POST", f"{url}/reject")):
            assert client.request(method, path, headers=outsider, json=body).status_code == 404

        done = client.post(f"{url}/approve", headers=reviewer, json=body).json()
        assert done["status"] == "succeeded"
        assert client.get(incident, headers=analyst).json()["state"] == "resolved"
        log = client.get(f"{incident}/audit", headers=analyst).json()
        assert [e["actor"] for e in log] == ["dana.retail"] + ["rosa.retail"] * 3
        assert client.get(f"/actions/{uuid.uuid4()}", headers=analyst).status_code == 404
