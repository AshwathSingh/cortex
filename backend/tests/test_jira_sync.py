"""T-1.5: incremental sync, manual and scheduled."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.jira import scheduler
from app.jira.client import JiraClient, incremental_jql
from app.models import DataSource, JiraConnection, SyncStatus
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

PROJECTS = {"values": [{"key": "KAN", "name": "K"}], "isLast": True}
PAGE = {"issues": [issue(1)], "isLast": True}


def jqls(seen):
    return [
        json.loads(r.content)["jql"]
        for r in seen
        if r.url.path.endswith("/search/jql")
    ]


# --- JQL -------------------------------------------------------------------


def test_incremental_jql_subtracts_the_overlap_and_uses_the_jira_users_zone():
    since = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
    ny = incremental_jql(["KAN"], since, ZoneInfo("America/New_York"))
    assert ny == 'project in ("KAN") AND updated >= "2026/12/01 21:55" ORDER BY updated ASC'
    utc = incremental_jql(["KAN", "OPS"], since, timezone.utc)
    assert 'project in ("KAN", "OPS") AND updated >= "2026/12/02 02:55"' in utc


def test_user_timezone_reads_myself_and_falls_back_to_utc():
    def client(body):
        return JiraClient(
            SITE, "e", "t",
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)),
        )

    assert client({"timeZone": "Europe/Paris"}).user_timezone() == ZoneInfo("Europe/Paris")
    assert client({"timeZone": "Not/AZone"}).user_timezone() == timezone.utc
    assert client({}).user_timezone() == timezone.utc


# --- manual sync -----------------------------------------------------------


def import_twice(client, seen, **second):
    use(jira(pages=[PAGE], projects=PROJECTS, seen=seen), Driver())
    connect(client, ["KAN"])
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 200
    return client.post("/api/ingest/jira", json={"workspace_id": WS, **second})


def test_first_import_is_full_and_the_next_sync_is_incremental(editor):
    client, sessions = editor
    seen = []
    assert import_twice(client, seen).status_code == 200
    first, second = jqls(seen)
    assert "updated >=" not in first
    assert 'updated >= "' in second and second.endswith("ORDER BY updated ASC")
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.last_synced_at and conn.last_sync_cursor


def test_full_flag_forces_a_complete_re_read(editor):
    client, _ = editor
    seen = []
    assert import_twice(client, seen, full=True).status_code == 200
    assert all("updated >=" not in q for q in jqls(seen))


def test_the_cursor_moves_to_the_start_of_the_sync_and_never_backwards_on_failure(editor):
    client, sessions = editor
    seen = []
    import_twice(client, seen)
    with sessions() as s:
        cursor = s.scalar(select(JiraConnection)).last_sync_cursor
    use(jira(search_status=500, projects=PROJECTS), Driver())
    assert client.post("/api/ingest/jira", json={"workspace_id": WS}).status_code == 502
    with sessions() as s:
        assert s.scalar(select(JiraConnection)).last_sync_cursor == cursor


def test_changing_the_project_selection_resets_the_cursor(editor):
    client, sessions = editor
    projects = {"values": [{"key": "KAN", "name": "K"}, {"key": "OPS", "name": "O"}], "isLast": True}
    use(jira(pages=[PAGE], projects=projects), Driver())
    connect(client, ["KAN"])
    client.post("/api/ingest/jira", json={"workspace_id": WS})
    url = f"/api/workspaces/{WS}/jira/projects"
    client.put(url, json={"project_keys": ["KAN"]})  # unchanged: keeps the cursor
    with sessions() as s:
        assert s.scalar(select(JiraConnection)).last_sync_cursor is not None
    client.put(url, json={"project_keys": ["KAN", "OPS"]})
    with sessions() as s:
        assert s.scalar(select(JiraConnection)).last_sync_cursor is None


def test_an_update_to_an_existing_issue_reuses_its_node_id(editor):
    client, _ = editor
    driver = Driver()
    changed = {"issues": [issue(1, status={"name": "Done"})], "isLast": True}
    use(jira(pages=[PAGE, changed], projects=PROJECTS), driver)
    connect(client, ["KAN"])
    for _ in range(2):
        client.post("/api/ingest/jira", json={"workspace_id": WS})
    first, second = (c[1]["rows"][0] for c in driver.tx.calls if "rows" in c[1])
    assert first["id"] == second["id"] == "jira/acme.atlassian.net/10001"
    assert (first["props"]["status"], second["props"]["status"]) == ("To Do", "Done")


# --- scheduled sync --------------------------------------------------------


@pytest.fixture
def sched(editor, monkeypatch):
    client, sessions = editor
    driver = Driver()
    monkeypatch.setattr(scheduler, "get_session_factory", lambda: sessions)
    monkeypatch.setattr(scheduler, "get_driver", lambda: driver)
    use(jira(pages=[PAGE], projects=PROJECTS), driver)
    connect(client, ["KAN"])
    return client, sessions, driver


def set_connection(sessions, **values):
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        for key, value in values.items():
            setattr(conn, key, value)
        s.commit()


def builder(seen):
    return jira(pages=[PAGE], projects=PROJECTS, seen=seen)


def test_the_schedule_syncs_incrementally_and_advances_the_cursor(sched):
    client, sessions, driver = sched
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    set_connection(sessions, last_sync_cursor=old)
    seen = []
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=builder(seen)) is True
    assert 'updated >= "' in jqls(seen)[0]
    # The issue upsert plus the two in-transaction timeline snapshot reads.
    assert len(driver.tx.calls) == 3
    with sessions() as s:
        conn = s.scalar(select(JiraConnection))
        assert conn.last_sync_cursor.replace(tzinfo=timezone.utc) > old
        assert s.scalar(select(DataSource)).last_synced_by is None  # a system sync


def test_a_connection_that_never_imported_is_left_for_the_user(sched):
    _, _, driver = sched
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=builder([])) is False
    assert driver.tx.calls == []


@pytest.mark.parametrize("status", ["auth_error", "disconnected"])
def test_paused_connections_are_not_synced(sched, status):
    _, sessions, driver = sched
    set_connection(sessions, last_sync_cursor=datetime.now(timezone.utc), status=status)
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=builder([])) is False
    assert driver.tx.calls == []


def test_a_running_manual_sync_blocks_the_scheduled_one(sched):
    _, sessions, driver = sched
    set_connection(sessions, last_sync_cursor=datetime.now(timezone.utc))
    with sessions() as s:  # the lease a manual sync holds
        s.add(DataSource(workspace_id=uuid.UUID(WS), kind="jira", external_ref=SITE,
                         status=SyncStatus.PENDING, last_attempted_at=datetime.now(timezone.utc)))
        s.commit()
    seen = []
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=builder(seen)) is False
    assert seen == [] and driver.tx.calls == []


def test_a_failed_scheduled_sync_does_not_raise_or_move_the_cursor(sched):
    _, sessions, _ = sched
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    set_connection(sessions, last_sync_cursor=old)
    failing = jira(search_status=500, projects=PROJECTS)
    assert scheduler.sync_connection(uuid.UUID(WS), build_client=failing) is False
    with sessions() as s:
        assert s.scalar(select(JiraConnection)).last_sync_cursor.replace(tzinfo=timezone.utc) == old


def test_run_due_syncs_picks_only_eligible_connections(sched, monkeypatch):
    _, sessions, _ = sched
    ran = []
    monkeypatch.setattr(scheduler, "sync_connection", lambda ws: ran.append(ws) or True)
    assert scheduler.run_due_syncs() == 0  # no cursor yet
    set_connection(sessions, last_sync_cursor=datetime.now(timezone.utc))
    assert scheduler.run_due_syncs() == 1 and ran == [uuid.UUID(WS)]
    set_connection(sessions, status="auth_error")
    assert scheduler.run_due_syncs() == 0 and len(ran) == 1  # paused: not called


def test_an_interval_of_zero_starts_no_scheduler(monkeypatch):
    monkeypatch.setattr(scheduler.settings, "jira_sync_interval_minutes", 0)
    monkeypatch.setattr(scheduler, "_thread", None)
    scheduler.start_scheduler()
    assert scheduler._thread is None
