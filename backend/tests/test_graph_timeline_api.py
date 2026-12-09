import pytest

from app.api.graph import get_neo4j
from app.main import app
from app.models import Role
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID

BASE = f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/timeline"


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.pop(get_neo4j, None)


def setup(api_db, role=Role.OWNER):
    client, sessions = api_db
    app.dependency_overrides[get_neo4j] = lambda: object()
    if role is not None:
        sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, role)
    return client


def test_timeline_lists_workspace_events_in_order(api_db, monkeypatch):
    client = setup(api_db, role=Role.VIEWER)
    events = [
        {
            "event_id": "event-1",
            "occurred_at": "2026-12-08T12:00:00+00:00",
            "actor": "user:1",
            "action": "source.synced",
            "summary": "Synced github: org/repo",
        }
    ]
    monkeypatch.setattr("app.api.graph.list_graph_timeline_events", lambda *_: events)

    response = client.get(BASE)

    assert response.status_code == 200
    assert response.json()["workspace_id"] == TEST_WORKSPACE_ID
    assert response.json()["events"] == events


def test_timeline_has_graceful_empty_state_payload(api_db, monkeypatch):
    client = setup(api_db)
    monkeypatch.setattr("app.api.graph.list_graph_timeline_events", lambda *_: [])

    response = client.get(BASE)

    assert response.status_code == 200
    assert response.json()["events"] == []


def test_timeline_event_returns_snapshot_and_diff(api_db, monkeypatch):
    client = setup(api_db)
    state = {
        "event": {
            "event_id": "event-1",
            "occurred_at": "2026-12-08T12:00:00+00:00",
            "actor": "user:1",
            "action": "source.synced",
            "summary": "Synced github: org/repo",
        },
        "graph": {
            "workspace_id": TEST_WORKSPACE_ID,
            "nodes": [],
            "edges": [],
            "truncated": False,
        },
        "diff": {
            "nodes": {"added": [], "removed": [], "updated": []},
            "edges": {"added": [], "removed": [], "updated": []},
        },
    }
    monkeypatch.setattr("app.api.graph.read_graph_timeline_state", lambda *args: state)

    response = client.get(f"{BASE}/event-1")

    assert response.status_code == 200
    assert response.json() == state


def test_unknown_timeline_event_is_404(api_db, monkeypatch):
    client = setup(api_db)
    monkeypatch.setattr("app.api.graph.read_graph_timeline_state", lambda *_: None)

    response = client.get(f"{BASE}/missing")

    assert response.status_code == 404


def test_timeline_requires_workspace_membership(api_db, monkeypatch):
    client = setup(api_db, role=None)
    client.cookies.clear()
    sign_in_with_role(client, api_db[1], TEST_WORKSPACE_ID, None)
    called = False

    def read_events(*_):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr("app.api.graph.list_graph_timeline_events", read_events)

    response = client.get(BASE)

    assert response.status_code == 403
    assert called is False
