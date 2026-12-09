"""US-29 to US-32 through the API: the review queue, reviewing, and Jev's findings.

Driven with a fake graph, as ``test_flags_api.py`` does, so what is under test is
the review state, the permissions, the re-check behaviour and the merge of Jev's
stored contradictions -- not the rule thresholds again.
"""

import uuid
from datetime import datetime, timezone

import pytest

from app.api import dashboard
from app.api.dashboard import get_neo4j as dashboard_neo4j
from app.api.flags import get_neo4j
from app.main import app
from app.models import ContradictionFinding, Role, User, Workspace
from app.pruning import contradiction_jobs
from app.pruning.contradictions import pair_content_hash
from tests.authz import grant, make_user, sign_in_with_role, authenticate
from tests.payloads import TEST_WORKSPACE_ID
from tests.test_flags_api import record

URL = f"/api/workspaces/{TEST_WORKSPACE_ID}/flags"
WS = uuid.UUID(TEST_WORKSPACE_ID)


class RoutingTx:
    """Answers the two reads the queue makes: every PR/issue, and artifacts by id."""

    def __init__(self, graph):
        self.graph = graph

    def run(self, cypher, **params):
        if "n.id IN $ids" in cypher:
            label = cypher.split("MATCH (n:", 1)[1].split(")", 1)[0]
            return [
                {"labels": r["labels"], "props": r["props"], "author": r.get("author_login"),
                 "channel": r.get("channel")}
                for r in self.graph.records
                if r["labels"][0] == label and r["props"]["id"] in params["ids"]
            ]
        return list(self.graph.records)


class RoutingSession:
    def __init__(self, graph):
        self.graph = graph

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, fn):
        return fn(RoutingTx(self.graph))


class FakeGraph:
    def __init__(self, records=()):
        self.records = list(records)

    def session(self):
        return RoutingSession(self)


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.pop(get_neo4j, None)
    app.dependency_overrides.pop(dashboard_neo4j, None)
    contradiction_jobs.configure(None)
    contradiction_jobs.reset_for_tests()


def setup(api_db, records=(), role=Role.OWNER):
    client, sessions = api_db
    graph = FakeGraph(records)
    app.dependency_overrides[get_neo4j] = lambda: graph
    app.dependency_overrides[dashboard_neo4j] = lambda: graph
    if role is not None:
        sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, role)
    return client, sessions, graph


def thin_issue(**overrides):
    # Open, no description and no author: one HIGH "Thinly supported" flag.
    fields = {"title": "Dangling task", "body": "", "author_login": None, **overrides}
    return record(7, **fields)


def flags_of(client):
    response = client.get(URL)
    assert response.status_code == 200
    return response.json()["flags"]


def only_flag(client):
    (flag,) = flags_of(client)
    return flag


def review(client, flag_id, decision="resolved", reason=None):
    body = {"decision": decision}
    if reason is not None:
        body["reason"] = reason
    return client.post(f"{URL}/{flag_id}/review", json=body)


# --- US-29: the queue reports review state ----------------------------------


def test_a_new_flag_is_awaiting_review_and_says_where_it_came_from(api_db):
    client, _, _ = setup(api_db, [thin_issue()])

    flag = only_flag(client)

    assert flag["review"] is None
    assert flag["source"] == "rule"


def test_evidence_shows_each_fact_beside_the_threshold_it_tripped(api_db):
    # T-30.4: the reader can see why this item tripped and a better one did not.
    client, _, _ = setup(api_db, [thin_issue()])

    evidence = {item["label"]: item for item in only_flag(client)["evidence"]}

    assert evidence["Description"]["detail"] == "empty"
    assert "40 characters" in evidence["Description"]["threshold"]


# --- US-32: resolving, dismissing and undoing ---------------------------------


def test_resolving_records_who_and_when_and_clears_the_flag(api_db):
    client, _, _ = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]

    response = review(client, flag_id, "resolved")

    assert response.status_code == 200
    stored = response.json()["review"]
    assert stored["decision"] == "resolved"
    assert stored["reviewed_by_name"] == "member"
    assert datetime.fromisoformat(stored["reviewed_at"].replace("Z", "+00:00")).tzinfo
    # Still listed, so the Reviewed view can show it, but no longer awaiting.
    assert only_flag(client)["review"]["decision"] == "resolved"


def test_dismissing_keeps_the_reason_and_resolving_drops_it(api_db):
    client, _, _ = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]

    dismissed = review(client, flag_id, "dismissed", "  Tracked in the roadmap doc instead.  ")
    assert dismissed.json()["review"]["reason"] == "Tracked in the roadmap doc instead."

    resolved = review(client, flag_id, "resolved", "ignored for a resolution")
    assert resolved.json()["review"]["decision"] == "resolved"
    assert resolved.json()["review"]["reason"] is None


def test_undo_returns_the_flag_to_the_awaiting_list(api_db):
    client, _, _ = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]
    review(client, flag_id)

    assert client.delete(f"{URL}/{flag_id}/review").status_code == 204
    assert only_flag(client)["review"] is None
    # Nothing left to undo.
    assert client.delete(f"{URL}/{flag_id}/review").status_code == 404


def test_reviewing_a_flag_that_is_not_raised_is_404(api_db):
    client, _, _ = setup(api_db, [thin_issue()])

    assert review(client, "0123456789abcdef").status_code == 404


def test_a_malformed_flag_id_is_rejected(api_db):
    client, _, _ = setup(api_db, [thin_issue()])

    assert review(client, "not-a-flag").status_code == 422


def test_a_viewer_can_read_every_flag_but_not_review_one(api_db):
    # US-32 AC3, on the server: the UI hiding the buttons is not the guard.
    client, _, _ = setup(api_db, [thin_issue()], role=Role.VIEWER)
    flag = only_flag(client)
    assert flag["evidence"]

    assert review(client, flag["id"]).status_code == 403
    assert client.delete(f"{URL}/{flag['id']}/review").status_code == 403


def test_a_reviewer_who_leaves_is_shown_as_unattributed(api_db):
    client, sessions, _ = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]
    review(client, flag_id)

    with sessions() as session:
        session.delete(session.query(User).filter_by(email="member@example.com").one())
        other = make_user(session, "other@example.com")
        grant(session, session.get(Workspace, WS), other, Role.OWNER)
        session.commit()
    authenticate(client, sessions, other)

    stored = only_flag(client)["review"]
    assert stored["decision"] == "resolved"
    assert stored["reviewed_by_name"] is None


# --- T-32.4: re-checking keeps reviewed flags cleared -------------------------


def test_an_unchanged_reviewed_flag_is_not_raised_again(api_db):
    # US-32 AC2: the rules run again on every read; nothing changed, so no repeat.
    client, _, _ = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]
    review(client, flag_id)

    for _ in range(2):
        assert only_flag(client)["review"] is not None


def test_a_reviewed_flag_is_raised_afresh_when_its_facts_change(api_db):
    client, _, graph = setup(api_db, [thin_issue()])
    flag_id = only_flag(client)["id"]
    review(client, flag_id)

    # Still thin (under 40 characters), but not the description it was reviewed
    # against: the information behind the finding has changed.
    graph.records = [thin_issue(body="todo")]

    flag = only_flag(client)
    assert flag["id"] == flag_id
    assert flag["review"] is None


# --- US-30: Jev's contradictions in the queue ---------------------------------


POSTGRES = record(1, title="Store user sessions in Postgres", body="Sessions persist in Postgres." * 3)
REDIS = record(2, label="PullRequest", title="Move user sessions to Redis", body="Sessions move to Redis." * 3)


def _text(rec):
    return f"#{rec['props']['number']} {rec['props']['title']}\n{rec['props']['body']}"


def store_finding(sessions, *, contradicts=True, confidence=0.88, content_hash=None, answers=None):
    a_key, b_key = "Issue:1", "PullRequest:2"
    with sessions() as session:
        session.add(
            ContradictionFinding(
                workspace_id=WS,
                pair_key=f"{a_key}|{b_key}",
                a_key=a_key,
                b_key=b_key,
                content_hash=content_hash
                or pair_content_hash(_text(POSTGRES), a_key, _text(REDIS), b_key),
                contradicts=contradicts,
                confidence=confidence,
                answers=answers
                or {"same_subject": 0.94, "different_choice": 0.9, "cannot_both_hold": confidence},
                a_title="#1 Store user sessions in Postgres",
                b_title="#2 Move user sessions to Redis",
                model="jev-1.14.0",
                checked_at=datetime(2026, 12, 9, tzinfo=timezone.utc),
            )
        )
        session.commit()


def jev_flags(client):
    return [flag for flag in flags_of(client) if flag["source"] in {"jev", "rule+jev"}]


def test_a_stored_contradiction_appears_with_jev_reasoning(api_db):
    # US-30 AC1 / AC2: both items, the reasoning, and how confident.
    client, sessions, _ = setup(api_db, [POSTGRES, REDIS])
    store_finding(sessions)

    (flag,) = jev_flags(client)

    assert flag["rule"] == "CONTRADICTED"
    assert flag["severity"] == "MEDIUM"  # 88% sits in the medium band
    assert "contradict each other" in flag["summary"]
    assert "they choose different options for that decision" in flag["summary"]
    assert [t["key"] for t in flag["targets"]] == ["Issue:1", "PullRequest:2"]
    assert all(t["present"] for t in flag["targets"])
    evidence = {item["label"]: item for item in flag["evidence"]}
    assert evidence["Jev's judgement"]["detail"] == "Contradiction, 88% likely"
    assert "70%" in evidence["Jev's judgement"]["threshold"]
    assert "They choose different options for that decision (90% likely)" == evidence["Different choice"]["detail"]
    assert "jev-1.14.0" in evidence["Checked"]["detail"]


def test_a_pair_jev_judged_consistent_is_never_raised(api_db):
    # US-30 AC3 at the queue: same topic, no conflict, no flag.
    client, sessions, _ = setup(api_db, [POSTGRES, REDIS])
    store_finding(sessions, contradicts=False, confidence=0.1)

    assert jev_flags(client) == []


def test_an_item_removed_since_the_check_is_reported_as_gone(api_db):
    # T-30.4: the finding still renders, naming the item it was about.
    client, sessions, _ = setup(api_db, [POSTGRES])
    store_finding(sessions)

    (flag,) = jev_flags(client)

    gone = next(t for t in flag["targets"] if t["key"] == "PullRequest:2")
    assert gone["present"] is False
    assert gone["title"] == "#2 Move user sessions to Redis"
    labels = [item["label"] for item in flag["evidence"]]
    assert "No longer in the graph" in labels


def test_a_finding_whose_items_changed_says_it_may_be_out_of_date(api_db):
    client, sessions, _ = setup(api_db, [POSTGRES, REDIS])
    store_finding(sessions, content_hash="0" * 64)

    (flag,) = jev_flags(client)

    assert "May be out of date" in [item["label"] for item in flag["evidence"]]


def test_a_jev_contradiction_can_be_reviewed_like_any_other_flag(api_db):
    client, sessions, _ = setup(api_db, [POSTGRES, REDIS])
    store_finding(sessions)
    (flag,) = jev_flags(client)

    assert review(client, flag["id"], "dismissed", "Redis replaced Postgres on purpose").status_code == 200

    (after,) = jev_flags(client)
    assert after["review"]["reason"] == "Redis replaced Postgres on purpose"


# --- the dashboard counts what is awaiting review -----------------------------


def test_the_dashboard_counts_only_flags_awaiting_review(api_db, monkeypatch):
    client, _, _ = setup(api_db, [thin_issue(), record(8, title="Other gap", body="", author_login=None)])
    monkeypatch.setattr(dashboard, "fetch_graph_counts", lambda _d, _w: {"total_nodes": 2, "total_edges": 0})
    monkeypatch.setattr(dashboard, "count_connected_sources", lambda _s, _w: 0)
    dash = f"/api/workspaces/{TEST_WORKSPACE_ID}/dashboard"
    assert client.get(dash).json()["active_flags"] == 2

    review(client, flags_of(client)[0]["id"])

    assert client.get(dash).json()["active_flags"] == 1


# --- the contradiction check endpoints ----------------------------------------


def test_any_member_can_see_whether_the_check_is_available(api_db):
    client, _, _ = setup(api_db, [], role=Role.VIEWER)

    body = client.get(f"{URL}/contradictions/status").json()

    assert body == {"enabled": False, "status": "idle", "run_id": None, "last_run": None}


def test_the_estimate_and_the_check_need_edit_access(api_db):
    client, _, _ = setup(api_db, [], role=Role.VIEWER)

    assert client.get(f"{URL}/contradictions/plan").status_code == 403
    assert client.post(f"{URL}/contradictions/check", json={"revision": "a" * 64}).status_code == 403


def test_the_check_refuses_to_start_without_a_jev_key(api_db):
    client, _, _ = setup(api_db, [])

    response = client.post(f"{URL}/contradictions/check", json={"revision": "a" * 64})

    assert response.status_code == 503


@pytest.fixture
def jev_enabled(monkeypatch):
    from pydantic import SecretStr

    from app.config import settings

    monkeypatch.setattr(settings, "jev_api_key", SecretStr("test-key"))
    contradiction_jobs.configure(lambda driver: None)
    started: list[int] = []
    monkeypatch.setattr(
        contradiction_jobs,
        "request_check",
        lambda workspace_id, *, max_pairs: started.append(max_pairs) or "run-1",
    )
    return started


def _artifact_store(monkeypatch, records):
    from app.pruning import artifacts

    class Store:
        def __init__(self, driver):
            pass

        def fetch_artifacts(self, workspace_id):
            return [
                artifacts.to_checked_artifact(r["labels"], r["props"], r.get("author_login"), r.get("channel"), workspace_id)
                for r in records
            ]

    monkeypatch.setattr(artifacts, "CheckedArtifactStore", Store)


def test_an_editor_starts_a_check_from_a_fresh_estimate(api_db, monkeypatch, jev_enabled):
    client, _, _ = setup(api_db, [POSTGRES, REDIS])
    _artifact_store(monkeypatch, [POSTGRES, REDIS])

    estimate = client.get(f"{URL}/contradictions/plan").json()
    assert estimate["comparisons"] == 1

    stale = client.post(f"{URL}/contradictions/check", json={"revision": "f" * 64})
    assert stale.status_code == 409

    started = client.post(f"{URL}/contradictions/check", json={"revision": estimate["revision"]})
    assert started.status_code == 202
    assert started.json() == {"status": "queued", "run_id": "run-1"}
    assert jev_enabled == [1]


# --- chat messages are compared too -------------------------------------------


SLACK = {
    "labels": ["Message"],
    "props": {
        "id": "slack/C0ABC/1730000000.000100",
        "body": "Decided in standup: user sessions stay in Postgres, no Redis.",
        "html_url": "https://acme.slack.com/archives/C0ABC/p1730000000000100",
        "workspace_id": TEST_WORKSPACE_ID,
    },
    "author_login": "slack/U01",
    "channel": "backend",
}


def test_a_contradiction_between_a_chat_message_and_a_pull_request_is_shown(api_db):
    client, sessions, _ = setup(api_db, [REDIS, SLACK])
    m_key, pr_key = "Message:slack/C0ABC/1730000000.000100", "PullRequest:2"
    with sessions() as session:
        session.add(ContradictionFinding(
            workspace_id=WS, pair_key="|".join(sorted((m_key, pr_key))), a_key=m_key, b_key=pr_key,
            content_hash="0" * 64, contradicts=True, confidence=0.93,
            answers={"same_subject": 0.95, "reverses": 0.9, "cannot_both_hold": 0.93},
            a_title="#backend: Decided in standup", b_title="#2 Move user sessions to Redis",
            model="jev-1.14.0", checked_at=datetime(2026, 12, 9, tzinfo=timezone.utc),
        ))
        session.commit()

    (flag,) = jev_flags(client)

    message = next(t for t in flag["targets"] if t["key"] == m_key)
    assert message["present"] is True
    assert message["type"] == "Message"
    assert message["title"].startswith("#backend: Decided in standup")
    assert message["url"].startswith("https://acme.slack.com/")
    assert flag["severity"] == "HIGH"


def test_the_estimate_includes_chat_messages(api_db, monkeypatch, jev_enabled):
    client, _, _ = setup(api_db, [REDIS, SLACK])
    _artifact_store(monkeypatch, [REDIS, SLACK])

    estimate = client.get(f"{URL}/contradictions/plan").json()

    assert estimate["artifacts"] == 2
    assert estimate["comparisons"] == 1
