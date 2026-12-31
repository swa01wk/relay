"""Admin dashboard API: who started a session (IP, device, origin, user), overview, paging."""

import pytest
from starlette.testclient import TestClient

from relay_gateway.app import create_app
from relay_gateway.core.container import session_service
from relay_gateway.integrations.geoip import GeoIP

AUTH = {"Authorization": "Bearer adm1n"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("RELAY_ADMIN_TOKEN", "adm1n")
    with TestClient(create_app()) as c:
        yield c


def _start(client, agent="sales-crm", **extra):
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/121.0", "Origin": "https://app.example"}
    body = {"project_id": "p", "agent_id": agent, **extra}
    return client.post("/dev/sessions", json=body, headers=headers).json()["session_id"]


def test_session_detail_shows_who_and_where_and_the_data_flow(client):
    sid = _start(client, user={"id": "u_alice", "attributes": {"role": "rep"}})
    detail = client.get(f"/admin/sessions/{sid}", headers=AUTH).json()
    s = detail["session"]
    assert s["end_user_id"] == "u_alice" and s["end_user"]["attributes"] == {"role": "rep"}
    assert s["client"]["origin"] == "https://app.example" and s["client"]["auth"] == "dev" and s["client"]["ip"]
    assert s["device"] == "Firefox on Linux" and s["live"] is True
    assert detail["flow"][0]["kind"] == "session" and "u_alice" in detail["flow"][0]["detail"]


def test_sessions_are_paginated_searchable_and_filterable(client):
    ids = [_start(client, agent="sales-crm") for _ in range(3)] + [_start(client, agent="storefront", user={"id": "bob"})]
    page = client.get("/admin/sessions?limit=2&offset=0", headers=AUTH).json()
    assert page["total"] >= 4 and len(page["sessions"]) == 2 and {"sales-crm", "storefront"} <= set(page["agents"])
    rest = client.get(f"/admin/sessions?limit=2&offset=2", headers=AUTH).json()["sessions"]
    assert not {s["session_id"] for s in page["sessions"]} & {s["session_id"] for s in rest}
    assert [s["session_id"] for s in client.get("/admin/sessions?q=bob", headers=AUTH).json()["sessions"]] == [ids[3]]
    only = client.get("/admin/sessions?agent=storefront", headers=AUTH).json()
    assert only["total"] == 1 and only["sessions"][0]["live"] is True
    assert client.get("/admin/sessions?state=bogus", headers=AUTH).status_code == 422
    assert client.get("/admin/sessions?limit=0", headers=AUTH).status_code == 422


def test_overview_counts_the_session_and_validates_range(client):
    _start(client, user={"id": "u1"})
    data = client.get("/admin/overview?range=24h", headers=AUTH).json()
    assert data["totals"]["sessions"] >= 1 and data["totals"]["unique_users"] >= 1
    assert data["live_sessions"] >= 1 and data["series"] and "top_ips" in data["breakdowns"]
    assert client.get("/admin/overview?range=1y", headers=AUTH).status_code == 400
    assert client.get("/admin/overview").status_code == 401


def test_audit_is_paged(client):
    page = client.get("/admin/audit?limit=5&offset=0", headers=AUTH).json()
    assert page["entries"] == [] and page["has_more"] is False


def test_app_server_names_its_visitor_and_location_is_recorded(client, monkeypatch):
    class Reader:
        def get(self, ip):
            return {"country": {"names": {"en": "India"}}, "subdivisions": [{"names": {"en": "Karnataka"}}],
                    "city": {"names": {"en": "Bengaluru"}}}

    monkeypatch.setattr(session_service, "_geoip", GeoIP(Reader()))
    created = client.post("/dev/sessions", json={
        "project_id": "p", "agent_id": "sales-crm",
        "client": {"ip": "8.8.8.8", "user_agent": "Mozilla/5.0 (Windows) Firefox/1", "origin": "https://bank.example"},
    })
    assert created.status_code == 200
    session = client.get(f"/admin/sessions/{created.json()['session_id']}", headers=AUTH).json()["session"]
    assert session["client"]["ip"] == "8.8.8.8"
    assert session["client"]["server_ip"] == "testclient"
    assert session["client"]["origin"] == "https://bank.example"
    assert session["location"] == "Bengaluru, Karnataka, India"
    assert session["device"] == "Firefox on Windows"


def test_location_is_only_looked_up_for_public_addresses():
    class Reader:
        def get(self, ip):
            return {"country": {"names": {"en": "India"}}}

    assert GeoIP(Reader()).lookup("172.31.240.138") == {}
    assert GeoIP(Reader()).lookup("not-an-ip") == {}
    assert GeoIP(Reader()).lookup("8.8.8.8") == {"country": "India"}
