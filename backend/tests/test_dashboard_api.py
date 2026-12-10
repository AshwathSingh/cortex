import uuid
from datetime import datetime, timezone

import pytest

from app.api import dashboard
from app.api.dashboard import get_neo4j
from app.main import app
from app.models import DataSource, Role, SourceCredential, SyncStatus
from app.services.flag_reviews import CurrentFlags, ReviewedFlag
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID

URL = f"/api/workspaces/{TEST_WORKSPACE_ID}/dashboard"


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.pop(get_neo4j, None)


def setup(api_db, role=Role.OWNER):
    client, sessions = api_db
    app.dependency_overrides[get_neo4j] = lambda: object()
    if role is not None:
        sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, role)
    return client, sessions


def stub_graph_reads(monkeypatch, *, nodes=4, edges=3, flags=2, truncated=False):
    monkeypatch.setattr(
        dashboard,
        "fetch_graph_counts",
        lambda _driver, _workspace_id: {
            "total_nodes": nodes,
            "total_edges": edges,
        },
    )
    # The dashboard counts from the review queue's own source (US-29), so the
    # stub is the queue: ``flags`` awaiting review, out of the same workspace.
    monkeypatch.setattr(
        dashboard,
        "current_flags",
        lambda _session, _driver, _workspace_id, **_limits: CurrentFlags(
            flags=[ReviewedFlag(flag=object(), source="rule", review=None)] * flags,
            truncated=truncated,
        ),
    )
    monkeypatch.setattr(dashboard, "count_connected_sources", lambda _session, _workspace_id: 5)


def test_dashboard_returns_workspace_summary_and_fresh_timestamp(api_db, monkeypatch):
    client, _ = setup(api_db)
    stub_graph_reads(monkeypatch, truncated=True)

    response = client.get(URL)

    assert response.status_code == 200
    body = response.json()
    assert body["workspace_id"] == TEST_WORKSPACE_ID
    assert body["total_nodes"] == 4
    assert body["total_edges"] == 3
    assert body["active_flags"] == 2
    assert body["connected_sources"] == 5
    assert body["flags_truncated"] is True
    assert datetime.fromisoformat(body["generated_at"].replace("Z", "+00:00")).tzinfo


def test_empty_workspace_returns_zero_metrics(api_db, monkeypatch):
    client, _ = setup(api_db)
    stub_graph_reads(monkeypatch, nodes=0, edges=0, flags=0)
    monkeypatch.setattr(dashboard, "count_connected_sources", lambda _session, _workspace_id: 0)

    response = client.get(URL)

    assert response.status_code == 200
    assert {
        key: response.json()[key]
        for key in ("total_nodes", "total_edges", "active_flags", "connected_sources")
    } == {"total_nodes": 0, "total_edges": 0, "active_flags": 0, "connected_sources": 0}


def test_dashboard_requires_workspace_membership(api_db):
    client, _ = setup(api_db, role=None)
    assert client.get(URL).status_code == 401


def test_connected_source_count_deduplicates_import_rows_and_chat_connections(api_db):
    _client, sessions = setup(api_db)
    workspace_id = uuid.UUID(TEST_WORKSPACE_ID)
    session = sessions()
    try:
        session.add_all([
            DataSource(
                workspace_id=workspace_id,
                kind="github",
                external_ref="acme/repo",
                status=SyncStatus.SUCCESS,
                last_attempted_at=datetime.now(timezone.utc),
            ),
            DataSource(
                workspace_id=workspace_id,
                kind="slack",
                external_ref="T123",
                status=SyncStatus.SUCCESS,
                last_attempted_at=datetime.now(timezone.utc),
            ),
            SourceCredential(
                workspace_id=workspace_id,
                kind="slack",
                external_ref="T123",
                display_name="Engineering",
                access_token=None,
                scope="",
            ),
            SourceCredential(
                workspace_id=workspace_id,
                kind="discord",
                external_ref="G456",
                display_name="Dev server",
                access_token=None,
                scope="",
            ),
        ])
        session.commit()

        assert dashboard.count_connected_sources(session, workspace_id) == 3
    finally:
        session.close()
