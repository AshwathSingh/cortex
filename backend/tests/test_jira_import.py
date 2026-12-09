"""T-1.3: project selection and the paginated initial import. Jira and Neo4j are
faked; auth, the sync record and the connection row are real."""

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import select

from app.api.ingest import get_neo4j
from app.api.jira import connect_limiter, get_jira_client_builder
from app.config import settings
from app.jira import client as jira_client
from app.jira.client import JiraClient, initial_jql
from app.jira.graph import issue_row, parse_jira_datetime
from app.main import app
from app.models import DataSource, JiraConnection, Role, SyncStatus
from app.sources.base import InvalidSourceRef, SourceAPIError
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID

SITE = "https://acme.atlassian.net"
WS = TEST_WORKSPACE_ID


def issue(n, **fields):
    return {
        "id": str(10000 + n),
        "key": f"KAN-{n}",
        "fields": {
            "summary": f"Task {n}",
            "status": {"name": "To Do"},
            "project": {"key": "KAN"},
            "created": "2026-12-01T20:04:04.236-0500",
            "updated": "2026-12-01T20:05:04.554-0500",
            **fields,
        },
    }


def jira(pages=None, projects=None, search_status=200, search_headers=None, seen=None, sleeps=None):
    """A Jira whose search answers ``pages`` in order (repeating the last)."""
    pages = list(pages or [])
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path.endswith("/myself"):
            return httpx.Response(200, json={"displayName": "Pat"})
        if request.url.path.endswith("/project/search"):
            return httpx.Response(200, json=projects or {"values": [], "isLast": True})
        if search_status != 200:
            return httpx.Response(search_status, headers=search_headers or {})
        page = pages[min(calls["n"], len(pages) - 1)]
        calls["n"] += 1
        return httpx.Response(200, json=page)

    return lambda site, email, token: JiraClient(
        site,
        email,
        token,
        transport=httpx.MockTransport(handler),
        # Never really sleep in tests; record what would have been waited.
        sleep=(sleeps.append if sleeps is not None else lambda s: None),
    )


def raw_client(**kw):
    return jira(**kw)(SITE, "me@acme.com", "t")


class Tx:
    def __init__(self):
        self.calls = []

    def run(self, cypher, **params):
        self.calls.append((cypher, params))


class Driver:
    def __init__(self):
        self.tx = Tx()

    def session(self):
        driver = self

        class S:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def execute_write(s, fn):
                fn(driver.tx)

        return S()


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(
        settings, "token_encryption_key", SecretStr(Fernet.generate_key().decode())
    )
    monkeypatch.setattr(settings, "token_encryption_previous_keys", None)
    connect_limiter.reset()
    yield
    app.dependency_overrides.pop(get_jira_client_builder, None)
    app.dependency_overrides.pop(get_neo4j, None)


@pytest.fixture
def editor(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, WS, Role.EDITOR)
    return client, sessions


def use(builder, driver=None):
    app.dependency_overrides[get_jira_client_builder] = lambda: builder
    if driver:
        app.dependency_overrides[get_neo4j] = lambda: driver


def connect(client, projects=None):
    r = client.put(
        f"/api/workspaces/{WS}/jira",
        json={"site_url": SITE, "email": "me@acme.com", "api_token": "tok"},
    )
    assert r.status_code == 200, r.text
    if projects:
        r = client.put(f"/api/workspaces/{WS}/jira/projects", json={"project_keys": projects})
        assert r.status_code == 200, r.text


# --- client ---------------------------------------------------------------


def test_search_follows_next_page_tokens_in_order():
    pages = [
        {"issues": [issue(1), issue(2)], "nextPageToken": "a", "isLast": False},
        {"issues": [issue(3)], "nextPageToken": "b", "isLast": False},
        {"issues": [issue(4)], "isLast": True},
    ]
    seen = []
    c = raw_client(pages=pages, seen=seen)
    assert [i["key"] for i in c.iter_issues("project in (KAN)")] == [
        "KAN-1", "KAN-2", "KAN-3", "KAN-4",
    ]
    bodies = [__import__("json").loads(r.content) for r in seen]
    assert [b.get("nextPageToken") for b in bodies] == [None, "a", "b"]
    assert "summary" in bodies[0]["fields"] and "startAt" not in bodies[0]


def test_a_repeated_token_fails_the_sync_instead_of_skipping_the_rest(caplog):
    """Regression (PR #56 review): silently stopping and keeping what was read
    would let the sync look successful and advance its cursor past issues it
    never actually fetched. It must fail instead, so the cursor stays put."""
    page = lambda n: {"issues": [issue(n)], "nextPageToken": "same", "isLast": False}
    c = raw_client(pages=[page(1), page(2), page(3)])
    with pytest.raises(SourceAPIError):
        list(c.iter_issues("x"))
    assert "repeated a page token" in caplog.text


def test_a_repeated_page_fails_the_sync():
    same = lambda tok: {"issues": [issue(1)], "nextPageToken": tok, "isLast": False}
    c = raw_client(pages=[same("a"), same("b"), same("c")])
    with pytest.raises(SourceAPIError):
        list(c.iter_issues("x"))


def test_the_page_cap_fails_the_sync_instead_of_silently_truncating_it(monkeypatch):
    monkeypatch.setattr(jira_client, "MAX_PAGES", 3)
    counter = iter(range(100))
    pages = [
        {"issues": [issue(next(counter))], "nextPageToken": f"t{i}", "isLast": False}
        for i in range(10)
    ]
    with pytest.raises(SourceAPIError):
        list(raw_client(pages=pages).iter_issues("x"))


def test_projects_are_paged_until_is_last():
    pages = iter(
        [
            {"values": [{"key": "A", "name": "Alpha"}], "isLast": False},
            {"values": [{"key": "B", "name": "Beta"}], "isLast": True},
        ]
    )

    def handler(request):
        return httpx.Response(200, json=next(pages))

    c = JiraClient(SITE, "e", "t", transport=httpx.MockTransport(handler))
    assert [p["key"] for p in c.list_projects()] == ["A", "B"]


def test_initial_jql_quotes_keys_and_rejects_anything_else():
    assert initial_jql(["KAN", "OPS_1"]) == 'project in ("KAN", "OPS_1") ORDER BY updated ASC'
    for bad in ([], ["kan"], ['A") OR (1=1'], ["A B"]):
        with pytest.raises(InvalidSourceRef):
            initial_jql(bad)


# --- mapping --------------------------------------------------------------


def test_issue_row_uses_the_stable_id_and_the_browse_url():
    row = issue_row(issue(3), site_url=SITE, source_ref=SITE, connection_id="c1")
    assert row["id"] == "jira/acme.atlassian.net/10003"
    p = row["props"]
    assert p["title"] == "KAN-3: Task 3" and p["status"] == "To Do"
    assert p["html_url"] == f"{SITE}/browse/KAN-3"
    assert p["created_at"] == "2026-12-01T20:04:04.236000-05:00"
    assert p["connection_id"] == "c1" and p["kind"] == "jira"


def test_unparseable_dates_become_none():
    assert parse_jira_datetime("garbage") is None and parse_jira_datetime(None) is None


# --- endpoints ------------------------------------------------------------


def test_project_selection_only_accepts_projects_the_token_can_see(editor):
    client, _ = editor
    use(jira(projects={"values": [{"key": "KAN", "name": "Kanban"}], "isLast": True}))
    connect(client)
    url = f"/api/workspaces/{WS}/jira/projects"
    assert client.get(url).json() == [{"key": "KAN", "name": "Kanban"}]
    assert client.put(url, json={"project_keys": ["NOPE"]}).status_code == 422
    r = client.put(url, json={"project_keys": ["KAN", "KAN"]})
    assert r.status_code == 200 and r.json()["selected_project_keys"] == ["KAN"]


def test_viewer_cannot_list_select_or_import(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, WS, Role.VIEWER)
    assert client.get(f"/api/workspaces/{WS}/jira/projects").status_code == 403
    assert client.put(f"/api/workspaces/{WS}/jira/projects", json={"project_keys": ["A"]}).status_code == 403
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 403


def test_import_writes_every_page_scoped_to_the_workspace(editor):
    client, sessions = editor
    pages = [
        {"issues": [issue(1), issue(2)], "nextPageToken": "a", "isLast": False},
        {"issues": [issue(3)], "isLast": True},
    ]
    driver = Driver()
    use(
        jira(pages=pages, projects={"values": [{"key": "KAN", "name": "K"}], "isLast": True}),
        driver,
    )
    connect(client, ["KAN"])
    r = client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert r.status_code == 200 and r.json() == {"site": SITE, "issues": 3}
    (cypher, params), = [call for call in driver.tx.calls if "rows" in call[1]]
    assert "workspace_id: $workspace_id" in cypher
    assert params["workspace_id"] == WS
    assert [row["id"] for row in params["rows"]] == [
        "jira/acme.atlassian.net/10001", "jira/acme.atlassian.net/10002", "jira/acme.atlassian.net/10003",
    ]
    with sessions() as s:
        source = s.scalar(select(DataSource).where(DataSource.kind == "jira"))
        assert source.status is SyncStatus.SUCCESS and source.external_ref == SITE
        conn = s.scalar(select(JiraConnection))
        assert conn.last_synced_at and conn.last_sync_cursor
        assert params["rows"][0]["props"]["connection_id"] == str(conn.id)


def test_reimport_sends_the_same_ids_so_nothing_is_duplicated(editor):
    client, _ = editor
    driver = Driver()
    use(
        jira(pages=[{"issues": [issue(1)], "isLast": True}], projects={"values": [{"key": "KAN", "name": "K"}], "isLast": True}),
        driver,
    )
    connect(client, ["KAN"])
    for _ in range(2):
        assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 200
    upserts = [call for call in driver.tx.calls if "rows" in call[1]]
    ids = [call[1]["rows"][0]["id"] for call in upserts]
    assert ids == ["jira/acme.atlassian.net/10001", "jira/acme.atlassian.net/10001"] and "MERGE" in upserts[0][0]


def test_import_needs_a_connection_and_a_project(editor):
    client, _ = editor
    use(jira(projects={"values": [{"key": "KAN", "name": "K"}], "isLast": True}), Driver())
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 409
    connect(client)
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 422


def test_a_dead_token_fails_the_import_without_signing_the_user_out(editor):
    client, sessions = editor
    driver = Driver()
    use(jira(search_status=401, projects={"values": [{"key": "KAN", "name": "K"}], "isLast": True}), driver)
    connect(client, ["KAN"])
    r = client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert r.status_code == 502 and "Reconnect Jira" in r.json()["detail"]
    assert driver.tx.calls == []
    with sessions() as s:
        assert s.scalar(select(DataSource)).status is SyncStatus.FAILED
        assert s.scalar(select(JiraConnection)).last_sync_cursor is None


def test_a_rate_limit_is_reported_with_retry_after(editor):
    client, _ = editor
    use(jira(search_status=429, search_headers={"Retry-After": "42"}, projects={"values": [{"key": "KAN", "name": "K"}], "isLast": True}), Driver())
    connect(client, ["KAN"])
    r = client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert r.status_code == 429 and r.headers["Retry-After"] == "42"
