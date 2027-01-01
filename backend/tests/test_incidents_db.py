"""Alerts become one incident per customer, and conflicting updates are refused."""

from datetime import timedelta

import psycopg
import pytest
from conftest import AS_OF
from sqlalchemy import func, select, text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.orm import Session

from resolveai.db import tenant_session
from resolveai.detection.rules import AlertKind, Finding, Severity
from resolveai.detection.service import DetectionResult
from resolveai.incidents import IllegalTransition, StaleVersion, record_detection, transition
from resolveai.models import Alert, Incident, IncidentAlert
from resolveai_sim.pipeline import Scenario
from resolveai_sim.worlds import WORLDS

pytestmark = pytest.mark.db


def one_alert(subject, severity=Severity.warning, as_of=AS_OF):
    finding = Finding(
        check_id="quality", kind=AlertKind.data_quality, severity=severity, subject=subject, message="x"
    )
    return DetectionResult(tenant_id="retailco", as_of=as_of, findings=[finding], skipped=[])


@pytest.mark.parametrize("tenant_id", WORLDS)
def test_all_alerts_from_one_run_share_an_incident(load_scenario, run_detection, app, tenant_id):
    load_scenario(tenant_id, Scenario.stale_data)
    incident_id = run_detection(tenant_id)
    with tenant_session(app, tenant_id) as session:
        alerts = session.scalar(select(func.count()).select_from(Alert))
        linked = session.scalars(select(IncidentAlert.incident_id)).all()
        incident = session.get(Incident, incident_id)
    assert alerts >= 4 and linked == [incident_id] * alerts
    assert (incident.state, incident.severity) == ("detected", "critical")


def test_healthy_data_opens_no_incident(load_scenario, run_detection):
    load_scenario("retailco", Scenario.healthy)
    assert run_detection("retailco") is None


def test_repeated_detection_changes_nothing_but_a_new_alert_joins(load_scenario, app):
    load_scenario("retailco", Scenario.healthy)
    versions = []
    later = AS_OF + timedelta(hours=1)
    for result in (one_alert("a"), one_alert("a"), one_alert("b", Severity.critical, later)):
        with tenant_session(app, "retailco") as session:
            incident = session.get(Incident, record_detection(session, result))
            versions.append((incident.incident_id, incident.version, incident.severity))
    first, repeat, joined = versions
    assert first == repeat
    assert joined[0] == first[0] and joined[1] == first[1] + 1 and joined[2] == "critical"


def test_new_alert_reopens_a_finished_diagnosis(load_scenario, app):
    load_scenario("retailco", Scenario.healthy)
    with tenant_session(app, "retailco") as session:
        incident = session.get(Incident, record_detection(session, one_alert("a")))
        transition(session, incident, incident.version, "investigating")
        transition(session, incident, incident.version, "diagnosed")
        record_detection(session, one_alert("a"))
        assert incident.state == "diagnosed"  # the same alert again is not news
        record_detection(session, one_alert("b"))
        assert incident.state == "detected"


def test_second_writer_with_an_old_version_is_rejected(load_scenario, app):
    load_scenario("retailco", Scenario.healthy)
    with tenant_session(app, "retailco") as session:
        incident = session.get(Incident, record_detection(session, one_alert("a")))
        seen = incident.version
        transition(session, incident, seen, "investigating")
        with pytest.raises(StaleVersion):
            transition(session, incident, seen, "diagnosed")
        assert incident.state == "investigating"


def test_incident_cannot_skip_the_investigation(load_scenario, app):
    load_scenario("retailco", Scenario.healthy)
    with tenant_session(app, "retailco") as session:
        incident = session.get(Incident, record_detection(session, one_alert("a")))
        with pytest.raises(IllegalTransition):
            transition(session, incident, incident.version, "diagnosed")


def test_database_allows_one_open_incident_per_customer(load_scenario, run_detection, connect):
    load_scenario("retailco", Scenario.failed_job)
    run_detection("retailco")
    with pytest.raises(psycopg.errors.UniqueViolation):
        connect("OWNER_DATABASE_URL").execute(
            "INSERT INTO platform.incidents (tenant_id, state, severity, opened_at, last_detected_at)"
            " VALUES ('retailco', 'detected', 'warning', now(), now())"
        )


def test_row_level_security_hides_other_tenants_without_any_filter(load_scenario, run_detection, app):
    for tenant_id in WORLDS:
        load_scenario(tenant_id, Scenario.failed_job)
        run_detection(tenant_id)
    for tenant_id in WORLDS:
        with tenant_session(app, tenant_id) as session:  # note: no WHERE tenant_id anywhere
            for table in (Alert, Incident, IncidentAlert):
                assert set(session.scalars(select(table.tenant_id))) == {tenant_id}
    with Session(app) as session:  # no tenant named, so nothing is visible
        assert session.scalars(select(Alert)).all() == []
        assert session.scalars(select(Incident)).all() == []


def test_cannot_write_a_row_for_another_tenant(load_scenario, app):
    load_scenario("retailco", Scenario.healthy)
    with pytest.raises(ProgrammingError, match="row-level security"), tenant_session(app, "fleetco") as s:
        record_detection(s, one_alert("a"))


@pytest.mark.parametrize("table", ["evidence", "diagnoses", "diagnosis_citations"])
@pytest.mark.parametrize("statement", ["UPDATE platform.{} SET tenant_id = 'x'", "DELETE FROM platform.{}"])
def test_recorded_evidence_and_diagnoses_cannot_be_rewritten(app, table, statement):
    with pytest.raises(ProgrammingError, match="permission denied"), tenant_session(app, "retailco") as s:
        s.execute(text(statement.format(table)))
