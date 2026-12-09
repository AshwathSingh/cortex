import json
from types import SimpleNamespace

from app.graph import timeline
from app.graph import mutations
from app.graph.mutations import MutationEvent


def test_listener_registers_once_and_unregisters_with_app_lifespan(monkeypatch):
    monkeypatch.setattr(mutations, "_listeners", [])
    monkeypatch.setattr(timeline, "_listener_installed", False)

    timeline.register_timeline_listener()
    timeline.register_timeline_listener()
    assert mutations._listeners == [timeline.persist_mutation]

    timeline.unregister_timeline_listener()
    assert mutations._listeners == []


def test_node_diff_reports_add_remove_and_update():
    before = [
        {"key": "Issue:1", "title": "Old"},
        {"key": "Issue:2", "title": "Removed"},
    ]
    after = [
        {"key": "Issue:1", "title": "New"},
        {"key": "Issue:3", "title": "Added"},
    ]

    diff = timeline._node_changes(before, after)

    assert diff == {
        "added": [{"key": "Issue:3", "title": "Added"}],
        "removed": [{"key": "Issue:2", "title": "Removed"}],
        "updated": [
            {
                "before": {"key": "Issue:1", "title": "Old"},
                "after": {"key": "Issue:1", "title": "New"},
            }
        ],
    }


def test_edge_diff_uses_directional_endpoints_and_properties():
    before = [{"source": "Issue:1", "target": "Issue:2", "type": "RELATED_TO", "confidence": 0.6}]
    after = [
        {"source": "Issue:1", "target": "Issue:2", "type": "RELATED_TO", "confidence": 0.9},
        {"source": "Issue:2", "target": "Issue:1", "type": "RELATED_TO", "confidence": 0.7},
    ]

    diff = timeline._edge_changes(before, after)

    assert len(diff["added"]) == 1
    assert len(diff["updated"]) == 1
    assert diff["updated"][0]["before"]["confidence"] == 0.6
    assert diff["updated"][0]["after"]["confidence"] == 0.9


def test_persist_mutation_records_actor_action_time_and_full_snapshot(monkeypatch):
    calls = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def run(self, query, **parameters):
            calls.append((query, parameters))
            return SimpleNamespace(consume=lambda: None)

    driver = SimpleNamespace(session=lambda: Session())
    monkeypatch.setattr("app.db.neo4j_driver.get_driver", lambda: driver)
    monkeypatch.setattr(
        timeline,
        "fetch_graph",
        lambda *args, **kwargs: SimpleNamespace(
            nodes=[{"key": "Issue:1", "title": "First"}],
            edges=[],
            truncated=False,
        ),
    )
    event = MutationEvent(
        "workspace-1",
        "user:user-7",
        "source.synced",
        detail={"kind": "github", "external_ref": "org/repo"},
        event_id="event-1",
        occurred_at="2026-12-08T12:00:00+00:00",
    )

    timeline.persist_mutation(event)

    _, parameters = calls[0]
    assert parameters["workspace_id"] == "workspace-1"
    assert parameters["actor"] == "user:user-7"
    assert parameters["action"] == "source.synced"
    assert parameters["occurred_at"] == "2026-12-08T12:00:00+00:00"
    assert json.loads(parameters["nodes_json"]) == [{"key": "Issue:1", "title": "First"}]
    assert json.loads(parameters["edges_json"]) == []
