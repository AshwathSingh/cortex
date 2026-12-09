from app.graph.mutations import MutationEvent
from app.graph.timeline import list_events, persist_mutation, read_event_state
from tests.payloads import TEST_WORKSPACE_ID


def _create_issue(driver, title: str) -> None:
    with driver.session() as session:
        session.run(
            """
            CREATE (:Issue {
              id: 902201,
              workspace_id: $workspace_id,
              title: $title,
              state: 'open',
              repo: 'timeline/test',
              number: 1,
              html_url: 'https://example.test/issues/1'
            })
            """,
            workspace_id=TEST_WORKSPACE_ID,
            title=title,
        ).consume()


def test_neo4j_timeline_keeps_exact_snapshots_and_diffs(graph, monkeypatch):
    driver = graph.driver
    monkeypatch.setattr("app.db.neo4j_driver.get_driver", lambda: driver)
    _create_issue(driver, "Before decision")

    first = MutationEvent(
        TEST_WORKSPACE_ID,
        "user:timeline-user",
        "source.synced",
        detail={"kind": "github", "external_ref": "timeline/test"},
        event_id="timeline-event-before",
        occurred_at="2026-12-08T10:00:00+00:00",
    )
    persist_mutation(first)
    with driver.session() as session:
        session.run(
            "MATCH (n:Issue {workspace_id: $workspace_id, id: 902201}) SET n.title = 'After decision'",
            workspace_id=TEST_WORKSPACE_ID,
        ).consume()
    second = MutationEvent(
        TEST_WORKSPACE_ID,
        "user:timeline-user",
        "source.synced",
        detail={"kind": "github", "external_ref": "timeline/test"},
        event_id="timeline-event-after",
        occurred_at="2026-12-08T11:00:00+00:00",
    )
    persist_mutation(second)

    events = list_events(driver, TEST_WORKSPACE_ID)
    before = read_event_state(driver, TEST_WORKSPACE_ID, first.event_id)
    after = read_event_state(driver, TEST_WORKSPACE_ID, second.event_id)

    assert [event["event_id"] for event in events] == [first.event_id, second.event_id]
    assert before["graph"]["nodes"][0]["title"] == "#1 Before decision"
    assert after["graph"]["nodes"][0]["title"] == "#1 After decision"
    assert after["diff"]["nodes"]["updated"][0]["before"]["title"] == "#1 Before decision"
    assert after["diff"]["nodes"]["updated"][0]["after"]["title"] == "#1 After decision"
