"""HTTP routes: identity, customer separation and the full flow."""

import base64
import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from resolveai.agent.checkpoints import exclusive_saver
from resolveai.api.app import create_app
from resolveai.api.auth import Sessions
from resolveai_sim.pipeline import Scenario

pytestmark = pytest.mark.db
USERS = {"retailco": "dana.retail", "fleetco": "farid.fleet"}


@pytest.fixture
def client(database):
    with TestClient(create_app()) as client:
        yield client


@pytest.fixture
def sign_in(client):
    def _sign_in(tenant_id):
        body = {"username": USERS[tenant_id], "password": os.environ["DEMO_LOGIN_PASSWORD"]}
        token = client.post("/auth/demo-login", json=body).json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return _sign_in


@pytest.mark.parametrize("tenant_id", USERS)
def test_full_flow_from_login_to_cited_evidence(
    client, sign_in, load_scenario, run_detection, index, tenant_id
):
    load_scenario(tenant_id, Scenario.failed_job)
    index(tenant_id)
    incident_id = str(run_detection(tenant_id))
    me = sign_in(tenant_id)
    assert client.get("/me", headers=me).json()["tenant_id"] == tenant_id
    assert [i["incident_id"] for i in client.get("/incidents", headers=me).json()] == [incident_id]
    before = client.get(f"/incidents/{incident_id}", headers=me).json()
    assert before["state"] == "detected" and before["diagnosis"] is None
    assert client.get(f"/incidents/{incident_id}/evidence", headers=me).json() == []

    after = client.post(f"/incidents/{incident_id}/investigate", headers=me).json()
    assert after["state"] == "diagnosed"
    assert [c["kind"] for c in after["diagnosis"]["body"]["causes"]] == ["load_failed"]
    assert len(after["alerts"]) == len(client.get("/alerts", headers=me).json())

    found = {e["evidence_id"]: e for e in client.get(f"/incidents/{incident_id}/evidence", headers=me).json()}
    body = after["diagnosis"]["body"]
    cited = {
        e for key in ("causes", "facts", "hypotheses") for part in body[key] for e in part["evidence_ids"]
    }
    assert cited and cited <= found.keys()
    assert all(e["source"] and e["retrieved_at"] for e in found.values())


def test_another_customers_incident_looks_like_it_does_not_exist(
    client, sign_in, load_scenario, run_detection
):
    for tenant_id in USERS:
        load_scenario(tenant_id, Scenario.failed_job)
    theirs, _ = run_detection("retailco"), run_detection("fleetco")
    fleet = sign_in("fleetco")
    missing = client.get("/incidents/00000000-0000-0000-0000-000000000000", headers=fleet)
    for method, path in (("GET", ""), ("GET", "/evidence"), ("POST", "/investigate")):
        response = client.request(method, f"/incidents/{theirs}{path}", headers=fleet)
        assert response.status_code == 404 and response.json() == missing.json()
    assert str(theirs) not in client.get("/incidents", headers=fleet).text
    assert client.get(f"/incidents/{theirs}", headers=sign_in("retailco")).json()["state"] == "detected"


def test_a_tenant_sent_by_the_client_is_ignored(client, sign_in):
    headers = sign_in("fleetco") | {"X-Tenant-Id": "retailco"}
    assert client.get("/me?tenant_id=retailco", headers=headers).json()["tenant_id"] == "fleetco"


def test_every_route_except_login_requires_a_session(client):
    checked = 0
    for path, methods in client.get("/openapi.json").json()["paths"].items():
        for method in methods:
            assert "tenant" not in path
            if path == "/auth/demo-login":
                continue
            url = path.replace("{incident_id}", "00000000-0000-0000-0000-000000000000")
            url = url.replace("{action_id}", "00000000-0000-0000-0000-000000000000")
            assert client.request(method, url).status_code == 401, path
            checked += 1
    assert checked == 12


def test_forged_changed_and_expired_tokens_are_refused(client, sign_in):
    good = sign_in("fleetco")["Authorization"].removeprefix("Bearer ")
    claims = json.dumps({"sub": "dana.retail", "exp": int(time.time()) + 999}).encode()
    swapped = base64.urlsafe_b64encode(claims).decode() + "." + good.split(".")[1]
    other_secret = Sessions("x" * 32, "p", []).issue("dana.retail", int(time.time()) + 999)
    expired = client.app.state.sessions.issue("dana.retail", int(time.time()) - 1)
    unknown = client.app.state.sessions.issue("nobody", int(time.time()) + 999)
    for token in (swapped, other_secret, expired, unknown, "junk", "a.b", "é.é", good + "x"):
        response = client.get("/me", headers={"Authorization": f"Bearer {token}".encode()})
        assert response.status_code == 401, token


@pytest.mark.parametrize(("username", "password"), [("dana.retail", "wrong"), ("nobody", None)])
def test_bad_logins_get_the_same_answer(client, username, password):
    body = {"username": username, "password": password or os.environ["DEMO_LOGIN_PASSWORD"]}
    response = client.post("/auth/demo-login", json=body)
    assert (response.status_code, response.json()["detail"]) == (401, "Wrong username or password.")


def test_short_session_secret_is_refused():
    with pytest.raises(ValueError, match="at least 32"):
        Sessions("short", "p", [])


def test_second_request_while_running_gets_a_conflict(client, sign_in, load_scenario, run_detection):
    load_scenario("retailco", Scenario.failed_job)
    incident_id = run_detection("retailco")
    with exclusive_saver(incident_id):
        response = client.post(f"/incidents/{incident_id}/investigate", headers=sign_in("retailco"))
    assert response.status_code == 409
