"""T-1.6: rate limits, auth expiry, retries, disconnect and workspace isolation."""

import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.api.jira import get_neo4j as jira_neo4j
from app.graph.mutations import SOURCE_REMOVAL_PLAN
from app.jira import scheduler
from app.jira.client import JiraClient
from app.main import app
from app.models import DataSource, JiraConnection, Role, SyncStatus, User
from app.services import source_removal
from app.sources.base import SourceAPIError, SourceRateLimited, SourceUnauthorized
from tests.authz import authenticate, grant, make_user, make_workspace, sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID_B
from tests.test_jira_import import (  # noqa: F401  (fixtures + helpers)
    SITE,
    WS,
    Driver,
    configured,
    connect,
    editor,
    issue,
    jira,
    use,
)
from tests.test_jira_sync import PAGE, PROJECTS, set_connection

TOKEN = "super-secret-atlassian-token"


# --- client retries --------------------------------------------------------


def client_for(responses, sleeps, **kw):
    """A client whose Jira answers ``responses`` in order (an exception is raised)."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return JiraClient(
        SITE, "e", "t", transport=httpx.MockTransport(handler), sleep=sleeps.append, **kw
    )


def ok(body=None):
    return httpx.Response(200, json=body or {"values": [], "isLast": True})


def test_a_429_waits_for_retry_after_then_succeeds():
    sleeps = []
    c = client_for([httpx.Response(429, headers={"Retry-After": "2"}), ok()], sleeps)
    assert c.list_projects() == []
    assert sleeps == [2.0]


def test_a_429_without_a_header_backs_off_with_jitter():
    sleeps = []
    c = client_for([httpx.Response(429), httpx.Response(429), ok()], sleeps)
    c.list_projects()
    assert 0.5 <= sleeps[0] <= 1.0 and 1.0 <= sleeps[1] <= 2.0


def test_a_retry_after_longer_than_the_wait_cap_is_reported_not_slept():
    sleeps = []
    c = client_for([httpx.Response(429, headers={"Retry-After": "600"})], sleeps)
    with pytest.raises(SourceRateLimited) as caught:
        c.list_projects()
    assert caught.value.wait_seconds == 600 and sleeps == []


def test_a_persistent_429_gives_up_after_the_retries():
    sleeps = []
    c = client_for([httpx.Response(429, headers={"Retry-After": "1"})] * 4, sleeps)
    with pytest.raises(SourceRateLimited):
        c.list_projects()
    assert len(sleeps) == 3


def test_5xx_and_network_errors_are_retried_with_growing_backoff():
    sleeps = []
    c = client_for([httpx.Response(503), httpx.ConnectError("x"), httpx.Response(502), ok()], sleeps)
    assert c.list_projects() == []
    assert len(sleeps) == 3 and sleeps[0] <= 1.0 < sleeps[2] <= 4.0


def test_a_persistent_outage_raises_an_api_error_after_the_retries():
    sleeps = []
    with pytest.raises(SourceAPIError):
        client_for([httpx.Response(500)] * 4, sleeps).list_projects()
    assert len(sleeps) == 3
    with pytest.raises(SourceAPIError):
        client_for([httpx.ConnectError("x")] * 4, []).list_projects()


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures_are_never_retried(status):
    sleeps = []
    with pytest.raises(SourceUnauthorized):
        client_for([httpx.Response(status)], sleeps).list_projects()
    assert sleeps == []


# --- sync outcomes ---------------------------------------------------------


def synced_connection(client, sessions, **jira_kwargs):
    use(jira(pages=[PAGE], projects=PROJECTS), Driver())
    connect(client, ["KAN"])
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 200
    use(jira(projects=PROJECTS, **jira_kwargs), Driver())


def status_of(sessions):
    with sessions() as s:
        return s.scalar(select(JiraConnection)).status


def test_a_dead_token_pauses_the_connection_and_notifies_the_user(editor):
    client, sessions = editor
    synced_connection(client, sessions, search_status=401)
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 502
    assert status_of(sessions) == "auth_error"
    # The existing ingestion-failure notification feed carries it, as an auth failure.
    failures = client.get(f"/api/workspaces/{WS}/source-failures").json()
    assert [f["kind"] for f in failures] == ["jira"] and failures[0]["category"] == "AUTH"
    # ...and the schedule leaves it alone until the user reconnects.
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=jira(projects=PROJECTS)) is False


def test_reconnecting_after_an_auth_error_resumes_syncing_and_keeps_projects(editor):
    client, sessions = editor
    synced_connection(client, sessions, search_status=401)
    client.post("/api/ingest/jira", json={"workspace_id": WS})
    use(jira(pages=[PAGE], projects=PROJECTS), Driver())
    connect(client)
    body = client.get(f"/api/workspaces/{WS}/jira").json()
    assert body["status"] == "connected" and body["selected_project_keys"] == ["KAN"]
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 200


def test_a_rate_limit_marks_the_connection_but_the_schedule_keeps_trying(editor, monkeypatch):
    client, sessions = editor
    monkeypatch.setattr(scheduler, "get_session_factory", lambda: sessions)
    monkeypatch.setattr(scheduler, "get_driver", lambda: Driver())
    synced_connection(client, sessions, search_status=429, search_headers={"Retry-After": "900"})
    r = client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert r.status_code == 429 and r.headers["Retry-After"] == "900"
    assert status_of(sessions) == "rate_limited"
    # Not paused: the next scheduled tick retries it, and success clears the flag.
    assert scheduler.sync_connection(
        uuid.UUID(WS), build_client=jira(pages=[PAGE], projects=PROJECTS)
    ) is True
    assert status_of(sessions) == "connected"


def test_an_outage_is_an_error_status_and_the_next_success_clears_it(editor):
    client, sessions = editor
    synced_connection(client, sessions, search_status=503)
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 502
    assert status_of(sessions) == "error"
    use(jira(pages=[PAGE], projects=PROJECTS), Driver())
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 200
    assert status_of(sessions) == "connected"


def test_a_failed_sync_leaves_the_cursor_and_writes_nothing(editor):
    client, sessions = editor
    synced_connection(client, sessions, search_status=503)
    with sessions() as s:
        before = s.scalar(select(JiraConnection)).last_sync_cursor
    driver = Driver()
    use(jira(search_status=503, projects=PROJECTS), driver)
    client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert driver.tx.calls == []
    with sessions() as s:
        assert s.scalar(select(JiraConnection)).last_sync_cursor == before


def test_a_transient_429_inside_a_sync_is_retried_and_loses_nothing(editor):
    client, sessions = editor
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/project/search"):
            return httpx.Response(200, json=PROJECTS)
        if request.url.path.endswith("/myself"):
            return httpx.Response(200, json={"displayName": "Pat"})
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"issues": [issue(1), issue(2)], "isLast": True})

    sleeps, driver = [], Driver()
    use(lambda s, e, t: JiraClient(s, e, t, transport=httpx.MockTransport(handler), sleep=sleeps.append), driver)
    connect(client, ["KAN"])
    r = client.post("/api/ingest/jira", json={"workspace_id": WS})
    assert r.status_code == 200 and r.json()["issues"] == 2 and sleeps == [1.0]
    assert len(driver.tx.calls[0][1]["rows"]) == 2


def test_the_token_never_appears_in_responses_or_failure_records(editor):
    client, sessions = editor
    use(jira(projects=PROJECTS, search_status=401), Driver())
    r = client.put(
        f"/api/workspaces/{WS}/jira",
        json={"site_url": SITE, "email": "me@acme.com", "api_token": TOKEN},
    )
    client.put(f"/api/workspaces/{WS}/jira/projects", json={"project_keys": ["KAN"]})
    seen = [r.text, client.get(f"/api/workspaces/{WS}/jira").text]
    seen.append(client.post("/api/ingest/jira", json={"workspace_id": WS}).text)
    seen.append(client.get(f"/api/workspaces/{WS}/source-failures").text)
    with sessions() as s:
        seen.append(repr(s.scalar(select(JiraConnection))))
        seen.append(str(s.scalar(select(DataSource)).last_error))
    assert not any(TOKEN in text for text in seen)


# --- permissions and isolation --------------------------------------------


def test_viewers_cannot_do_anything_to_a_connection(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, WS, Role.VIEWER)
    base = f"/api/workspaces/{WS}/jira"
    for method, url in [
        ("DELETE", base),
        ("DELETE", base + "?remove_data=true"),
        ("GET", base + "/removal-preview"),
        ("GET", base + "/projects"),
    ]:
        assert client.request(method, url).status_code == 403, (method, url)
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 403


def test_one_workspace_cannot_see_or_sync_anothers_connection(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, WS, Role.EDITOR)
    use(jira(pages=[PAGE], projects=PROJECTS), Driver())
    connect(client, ["KAN"])
    with sessions() as s:  # the same user is also an editor of workspace B
        user = s.scalar(select(User))
        grant(s, make_workspace(s, "B", TEST_WORKSPACE_ID_B), user, Role.EDITOR)
        s.commit()
    in_b = f"/api/workspaces/{TEST_WORKSPACE_ID_B}/jira"
    assert client.get(in_b).json() is None
    assert client.post("/api/ingest/jira", json={"workspace_id": TEST_WORKSPACE_ID_B}).status_code == 409
    assert client.delete(in_b).status_code == 404
    assert client.get(f"/api/workspaces/{WS}/jira").json()["status"] == "connected"


def test_imported_rows_are_scoped_to_their_own_workspace(api_db):
    client, sessions = api_db
    sign_in_with_role(client, sessions, WS, Role.EDITOR)
    driver = Driver()
    use(jira(pages=[PAGE], projects=PROJECTS), driver)
    connect(client, ["KAN"])
    client.post("/api/ingest/jira", json={"workspace_id": WS})
    _, params = driver.tx.calls[0]
    assert params["workspace_id"] == WS and TEST_WORKSPACE_ID_B not in str(params)


# --- disconnect ------------------------------------------------------------


class ExplodingGraph:
    def session(self):
        raise AssertionError("keeping the data must not touch the graph")


def test_disconnect_and_keep_data_removes_the_token_and_leaves_the_graph_alone(editor):
    client, sessions = editor
    synced_connection(client, sessions)
    app.dependency_overrides[jira_neo4j] = lambda: ExplodingGraph()
    try:
        assert client.delete(f"/api/workspaces/{WS}/jira").status_code == 204
    finally:
        app.dependency_overrides.pop(jira_neo4j, None)
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.encrypted_api_token is None and conn.status == "disconnected"
        assert conn.last_sync_cursor is not None  # a reconnect resumes, no re-import
        assert s.scalar(select(DataSource)).status is SyncStatus.SUCCESS
    # Stopped: neither the schedule nor a manual sync can use it.
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=jira(projects=PROJECTS)) is False
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 409


def test_disconnect_and_remove_all_uses_the_shared_removal_scoped_to_this_site(editor, monkeypatch):
    client, sessions = editor
    synced_connection(client, sessions)
    calls = []
    monkeypatch.setattr(
        source_removal, "remove_source",
        lambda session, driver, ws, kind, ref, channel=None, *, actor: calls.append((str(ws), kind, ref, channel, actor)),
    )
    app.dependency_overrides[jira_neo4j] = lambda: Driver()
    try:
        assert client.delete(f"/api/workspaces/{WS}/jira?remove_data=true").status_code == 204
    finally:
        app.dependency_overrides.pop(jira_neo4j, None)
    with sessions() as s:
        user_id = s.scalar(select(User)).id
        conn = s.scalar(select(JiraConnection))
        assert conn.encrypted_api_token is None and conn.status == "disconnected"
        assert conn.last_sync_cursor is None and conn.last_synced_at is None
    assert calls == [(WS, "jira", SITE, None, f"user:{user_id}")]


def test_a_failed_removal_leaves_the_user_disconnected_and_says_to_retry(editor, monkeypatch):
    from neo4j.exceptions import ServiceUnavailable

    client, sessions = editor
    synced_connection(client, sessions)

    def boom(*a, **k):
        raise ServiceUnavailable("down")

    monkeypatch.setattr(source_removal, "remove_source", boom)
    app.dependency_overrides[jira_neo4j] = lambda: Driver()
    try:
        r = client.delete(f"/api/workspaces/{WS}/jira?remove_data=true")
    finally:
        app.dependency_overrides.pop(jira_neo4j, None)
    assert r.status_code == 503 and "Retry" in r.json()["detail"]
    assert status_of(sessions) == "disconnected"


def test_the_removal_plan_only_matches_this_workspaces_jira_issues_from_this_site():
    assert "MATCH (n {workspace_id: $workspace_id})" in SOURCE_REMOVAL_PLAN
    assert "$kind = 'jira' AND n:JiraIssue AND n.source_ref = $ref" in SOURCE_REMOVAL_PLAN


def test_the_removal_preview_counts_artifacts_and_attached_edges(editor):
    client, _ = editor
    use(jira(pages=[PAGE], projects=PROJECTS), Driver())
    connect(client, ["KAN"])
    seen = {}

    class Tx:
        def run(self, cypher, **params):
            seen.update(cypher=cypher, **params)
            return type("R", (), {"single": lambda self: {"artifacts": 4, "edges": 9}})()

    class Session:
        def __enter__(s):
            return s

        def __exit__(s, *a):
            return False

        def execute_read(s, fn):
            return fn(Tx())

    class FakeGraph:
        def session(self):
            return Session()

    app.dependency_overrides[jira_neo4j] = lambda: FakeGraph()
    try:
        r = client.get(f"/api/workspaces/{WS}/jira/removal-preview")
    finally:
        app.dependency_overrides.pop(jira_neo4j, None)
    assert r.json() == {"artifacts": 4, "edges": 9}
    assert seen["workspace_id"] == WS and seen["ref"] == SITE
    assert "workspace_id: $workspace_id" in seen["cypher"]


def test_removing_the_connected_jira_site_via_the_generic_endpoint_is_rejected(
    editor, monkeypatch
):
    """The generic, no-preview "Remove source" action must not be able to wipe
    the live connection's data; that destructive path only exists behind the
    dedicated disconnect endpoint's preview and typed confirmation."""
    client, sessions = editor
    synced_connection(client, sessions)
    monkeypatch.setattr(source_removal, "remove_source", lambda *a, **k: None)
    from app.api.graph import get_neo4j as graph_neo4j

    app.dependency_overrides[graph_neo4j] = lambda: Driver()
    try:
        r = client.request(
            "DELETE", f"/api/workspaces/{WS}/sources",
            json={"kind": "jira", "external_ref": SITE},
        )
    finally:
        app.dependency_overrides.pop(graph_neo4j, None)
    assert r.status_code == 409
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.status == "connected" and conn.last_sync_cursor is not None


# --- review fixes ----------------------------------------------------------


def test_removing_an_old_sites_leftovers_does_not_disconnect_the_current_site(editor, monkeypatch):
    client, sessions = editor
    synced_connection(client, sessions)
    monkeypatch.setattr(source_removal, "remove_source", lambda *a, **k: None)
    from app.api.graph import get_neo4j as graph_neo4j

    app.dependency_overrides[graph_neo4j] = lambda: Driver()
    try:
        r = client.request(
            "DELETE", f"/api/workspaces/{WS}/sources",
            json={"kind": "jira", "external_ref": "https://old.atlassian.net"},
        )
    finally:
        app.dependency_overrides.pop(graph_neo4j, None)
    assert r.status_code == 204
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.status == "connected" and conn.last_sync_cursor is not None


def test_a_sync_that_finishes_after_a_disconnect_does_not_undo_it(editor):
    from app.services.jira_connections import (
        disconnect_jira_keep_data,
        finish_jira_sync,
    )

    client, sessions = editor
    synced_connection(client, sessions)
    set_connection(sessions, status="error")
    sync = sessions()
    row = sync.scalar(select(JiraConnection))  # loaded when the sync began
    with sessions() as user:  # the user disconnects while it runs
        disconnect_jira_keep_data(user, uuid.UUID(WS))
        user.commit()
    finish_jira_sync(sync, row, datetime.now(timezone.utc), row.selected_project_keys)
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.status == "disconnected" and conn.encrypted_api_token is None


def test_a_sync_that_finishes_after_the_project_selection_changes_does_not_clobber_the_reset(editor):
    """Regression (PR #56 review): the in-flight sync ran against the *old*
    selection, so its cursor must not overwrite the reset ``select_jira_projects``
    made for the new one -- otherwise the new project's older issues would
    never be imported."""
    from app.services.jira_connections import finish_jira_sync

    client, sessions = editor
    synced_connection(client, sessions)
    sync = sessions()
    row = sync.scalar(select(JiraConnection))  # loaded (selection ["KAN"]) when the sync began
    old_keys = list(row.selected_project_keys or [])
    with sessions() as user:  # the user changes the project selection while it runs
        changed = user.scalar(select(JiraConnection))
        changed.selected_project_keys = ["OPS"]
        changed.last_sync_cursor = None  # what select_jira_projects does on a change
        user.commit()
    finish_jira_sync(sync, row, datetime.now(timezone.utc), old_keys)
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.selected_project_keys == ["OPS"] and conn.last_sync_cursor is None


def test_jira_sync_never_starts_relationship_detection(editor, monkeypatch):
    from app.agent import events

    client, _ = editor
    woken = []
    monkeypatch.setattr(events, "request_analysis", lambda *args, **kwargs: woken.append(args))
    pages = [PAGE, {"issues": [], "isLast": True}]
    use(jira(pages=pages, projects=PROJECTS), Driver())
    connect(client, ["KAN"])
    client.post("/api/ingest/jira", json={"workspace_id": WS})  # imports 1 issue
    assert not woken
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).json()["issues"] == 0
    assert not woken  # neither changed nor empty syncs may start paid detection


def test_a_project_key_with_a_trailing_newline_is_rejected(editor):
    from app.jira.client import initial_jql
    from app.sources.base import InvalidSourceRef

    with pytest.raises(InvalidSourceRef):
        initial_jql(["KAN\n"])
    client, _ = editor
    use(jira(projects={"values": [{"key": "KAN\n", "name": "K"}], "isLast": True}))
    connect(client)
    r = client.put(f"/api/workspaces/{WS}/jira/projects", json={"project_keys": ["KAN\n"]})
    assert r.status_code == 422


def test_the_real_loop_ticks_until_stopped(monkeypatch):
    import threading

    ticks = []
    monkeypatch.setattr(scheduler, "run_due_syncs", lambda: ticks.append(1) or 0)
    scheduler._stop.clear()
    thread = threading.Thread(target=scheduler._loop, args=(0.01,), daemon=True)
    thread.start()
    try:
        deadline = datetime.now() + timedelta(seconds=3)
        while len(ticks) < 2 and datetime.now() < deadline:
            threading.Event().wait(0.01)
        assert len(ticks) >= 2, "the loop never ticked twice"
    finally:
        scheduler._stop.set()
    thread.join(2)
    assert not thread.is_alive()
    scheduler._stop.clear()


def test_a_failing_tick_does_not_kill_the_loop(monkeypatch):
    import threading

    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return 0

    monkeypatch.setattr(scheduler, "run_due_syncs", flaky)
    scheduler._stop.clear()
    thread = threading.Thread(target=scheduler._loop, args=(0.01,), daemon=True)
    thread.start()
    try:
        deadline = datetime.now() + timedelta(seconds=3)
        while len(calls) < 2 and datetime.now() < deadline:
            threading.Event().wait(0.01)
        assert len(calls) >= 2, "one failed tick stopped the schedule"
    finally:
        scheduler._stop.set()
    thread.join(2)
    scheduler._stop.clear()


def test_start_is_idempotent_and_stop_ends_the_thread(monkeypatch):
    monkeypatch.setattr(scheduler.settings, "jira_sync_interval_minutes", 1)
    monkeypatch.setattr(scheduler, "_thread", None)
    scheduler.start_scheduler()
    try:
        thread = scheduler._thread
        assert thread is not None and thread.daemon and thread.name == "jira-sync"
        scheduler.start_scheduler()
        assert scheduler._thread is thread
    finally:
        scheduler.stop_scheduler()
    thread.join(2)
    assert not thread.is_alive() and scheduler._thread is None
    scheduler._stop.clear()
