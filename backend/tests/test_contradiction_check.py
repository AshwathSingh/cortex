"""T-30.2 / T-30.5: the contradiction check run, against a fake Jev and a fake store.

What is under test is the run's contract, not Jev's judgement: only candidate
pairs are sent, a pair already judged at its current content is never paid for
twice, a failed call stores nothing, and a run stops cleanly at its limit.
"""

import uuid

import pytest
from sqlalchemy import select

from app.agent.candidates import Artifact
from app.jev import JevAuthError, JevTransientError
from app.jev.testing import FakeJev
from app.models import ContradictionFinding
from app.pruning.contradiction_check import ContradictionCheck, Limits, known_hashes, plan
from tests.authz import make_workspace

WS = "ccccccc0-0000-4000-8000-00000000c0de"
LIMITS = Limits(threshold=0.7, subject_floor=0.6, max_candidates=5, max_pairs=100)


def artifact(key: str, title: str, body: str = "", *, workspace_id: str = WS) -> Artifact:
    label, _, raw = key.partition(":")
    return Artifact(key=key, label=label, id=raw, workspace_id=workspace_id, title=title, body=body)


# Two items about session storage that disagree, a third on an unrelated topic.
POSTGRES = artifact(
    "Issue:1",
    "Store user sessions in Postgres",
    "Sessions persist in the Postgres sessions table so logins survive restarts.",
)
REDIS = artifact(
    "PullRequest:2",
    "Move user sessions to Redis",
    "Drops the Postgres sessions table; sessions now expire from Redis.",
)
UNRELATED = artifact("Issue:3", "Dark mode for settings page", "Add a theme toggle.")


class FakeStore:
    def __init__(self, artifacts):
        self.artifacts = list(artifacts)

    def fetch_artifacts(self, workspace_id):
        return [a for a in self.artifacts if a.workspace_id == str(workspace_id)]


def contradicting(_state, _questions):
    return {"same_subject": 0.95, "different_choice": 0.9, "cannot_both_hold": 0.88}


@pytest.fixture
def sessions(db_sessions):
    with db_sessions() as session:
        make_workspace(session, "Test workspace", WS)
        session.commit()
    return db_sessions


def check(sessions, artifacts, jev=None, limits=LIMITS):
    jev = jev or FakeJev(contradicting)
    return ContradictionCheck(FakeStore(artifacts), jev, sessions, limits), jev


def findings(sessions):
    with sessions() as session:
        return session.scalars(select(ContradictionFinding)).all()


def test_only_candidate_pairs_are_sent_to_jev(sessions):
    runner, jev = check(sessions, [POSTGRES, REDIS, UNRELATED])

    summary = runner.run(WS)

    # The two session items share words; the dark-mode item shares nothing.
    assert summary.checked == 1
    assert len(jev.calls) == 1
    sent = jev.calls[0]["state"]
    assert {sent["artifact_a"]["title"], sent["artifact_b"]["title"]} == {
        POSTGRES.title,
        REDIS.title,
    }


def test_a_contradiction_is_stored_with_every_answer(sessions):
    runner, _ = check(sessions, [POSTGRES, REDIS])

    summary = runner.run(WS)

    assert summary.contradictions == 1
    (row,) = findings(sessions)
    assert row.contradicts is True
    assert row.confidence == 0.88
    assert row.answers["different_choice"] == 0.9
    assert row.model == "jev-test"
    assert {row.a_key, row.b_key} == {"Issue:1", "PullRequest:2"}
    assert {row.a_title, row.b_title} == {POSTGRES.title, REDIS.title}


def test_a_new_high_contradiction_triggers_an_immediate_notification(sessions, monkeypatch):
    runner, _ = check(
        sessions,
        [POSTGRES, REDIS],
        FakeJev(
            lambda _state, _questions: {
                "same_subject": 0.99,
                "different_choice": 0.95,
                "cannot_both_hold": 0.96,
            }
        ),
    )
    notified = []
    monkeypatch.setattr(runner, "_notify_high_flags", notified.append)

    runner.run(WS)

    assert notified == [uuid.UUID(WS)]


def test_a_medium_contradiction_does_not_trigger_an_email(sessions, monkeypatch):
    runner, _ = check(sessions, [POSTGRES, REDIS])
    notified = []
    monkeypatch.setattr(runner, "_notify_high_flags", notified.append)

    runner.run(WS)

    assert notified == []


def test_a_pair_that_does_not_contradict_is_stored_as_a_negative(sessions):
    # AC3, at the storage level: judged once, recorded as "no", never raised.
    runner, _ = check(
        sessions, [POSTGRES, REDIS], FakeJev(lambda s, q: {"same_subject": 0.9, "cannot_both_hold": 0.1})
    )

    summary = runner.run(WS)

    assert summary.checked == 1 and summary.contradictions == 0
    (row,) = findings(sessions)
    assert row.contradicts is False


def test_an_unchanged_pair_is_not_paid_for_twice(sessions):
    first, _ = check(sessions, [POSTGRES, REDIS])
    first.run(WS)

    again, jev = check(sessions, [POSTGRES, REDIS])
    summary = again.run(WS)

    assert jev.calls == []
    assert summary.checked == 0 and summary.unchanged == 1


def test_a_changed_item_is_judged_again(sessions):
    first, _ = check(sessions, [POSTGRES, REDIS])
    first.run(WS)
    edited = artifact(REDIS.key, REDIS.title, REDIS.body + " Postgres sessions are gone for good.")

    again, jev = check(sessions, [POSTGRES, edited], FakeJev(lambda s, q: {"same_subject": 0.9}))
    summary = again.run(WS)

    assert len(jev.calls) == 1 and summary.checked == 1
    (row,) = findings(sessions)  # updated in place, not duplicated
    assert row.contradicts is False


def test_a_failed_call_stores_nothing_and_the_run_moves_on(sessions):
    jev = FakeJev(contradicting)
    jev.fail_with = JevTransientError("down")
    runner, _ = check(sessions, [POSTGRES, REDIS], jev)

    summary = runner.run(WS)

    # "The API was down" must never be recorded as "no contradiction".
    assert summary.failed == 1 and summary.checked == 0
    assert findings(sessions) == []


def test_a_rejected_key_stops_the_run(sessions):
    extra = artifact("Issue:4", "Sessions table cleanup in Postgres", "Postgres sessions table rows expire.")
    jev = FakeJev(contradicting)
    jev.fail_with = JevAuthError("bad key")
    runner, _ = check(sessions, [POSTGRES, REDIS, extra], jev)

    summary = runner.run(WS)

    assert len(jev.calls) == 1  # no point asking again with the same key
    assert summary.failed == 1


def test_a_run_stops_cleanly_at_its_pair_limit(sessions):
    extra = artifact("Issue:4", "Sessions table cleanup in Postgres", "Postgres sessions table rows expire.")
    limits = Limits(threshold=0.7, subject_floor=0.6, max_candidates=5, max_pairs=1)
    runner, jev = check(sessions, [POSTGRES, REDIS, extra], limits=limits)

    summary = runner.run(WS)

    assert summary.limited is True
    assert len(jev.calls) == 1 and len(findings(sessions)) == 1

    # The next run carries on with what is left, skipping what is done.
    follow_up, jev2 = check(sessions, [POSTGRES, REDIS, extra], limits=limits)
    follow_up.run(WS)
    assert len(jev2.calls) == 1 and len(findings(sessions)) == 2


def test_items_from_another_workspace_are_never_compared(sessions):
    other = artifact(
        "PullRequest:9", REDIS.title, REDIS.body, workspace_id=str(uuid.uuid4())
    )
    runner, jev = check(sessions, [POSTGRES, other])

    runner.run(WS)

    assert jev.calls == []


def test_the_plan_counts_only_pairs_still_to_check(sessions):
    pool = [POSTGRES, REDIS, UNRELATED]
    with sessions() as session:
        before = plan(pool, known_hashes(session, uuid.UUID(WS)), LIMITS, model="jev-test", max_retries=3)
    assert before["candidate_pairs"] == 1
    assert before["comparisons"] == 1
    assert before["max_requests"] == 4  # one call, plus up to three retries

    check(sessions, pool)[0].run(WS)
    with sessions() as session:
        after = plan(pool, known_hashes(session, uuid.UUID(WS)), LIMITS, model="jev-test", max_retries=3)
    assert after["comparisons"] == 0 and after["already_checked"] == 1
    # A different estimate has a different revision, so a stale one is refused.
    assert after["revision"] != before["revision"]


def test_a_chat_message_is_compared_with_a_pull_request(sessions):
    # Chat is in scope: a decision made in Slack can contradict merged work.
    message = artifact(
        "Message:slack/C0ABC/1730000000.000100",
        "#backend: user sessions stay in Postgres",
        "Decided in standup: user sessions stay in the Postgres sessions table, no Redis.",
    )
    runner, jev = check(sessions, [message, REDIS])

    summary = runner.run(WS)

    assert summary.contradictions == 1
    sent = jev.calls[0]["state"]
    assert {sent["artifact_a"]["type"], sent["artifact_b"]["type"]} == {"Message", "PullRequest"}
