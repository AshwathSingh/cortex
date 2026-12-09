"""Workspace-scoped graph history snapshots and diffs (US-22).

Each successful graph mutation emits a ``MutationEvent``. The listener records
the post-mutation canvas state in Neo4j, so the timeline can restore the exact
node and edge set for any recorded change without replaying later writes.
"""

import json
from typing import Any

from neo4j import Driver

from app.graph.queries import fetch_graph
from app.graph.mutations import (
    MutationEvent,
    add_mutation_listener,
    remove_mutation_listener,
)


CREATE_EVENT = """
CREATE (event:GraphMutation {
  event_id: $event_id,
  workspace_id: $workspace_id,
  occurred_at: $occurred_at,
  actor: $actor,
  action: $action,
  edge_id: $edge_id,
  detail_json: $detail_json,
  nodes_json: $nodes_json,
  edges_json: $edges_json
})
"""

LIST_EVENTS = """
MATCH (event:GraphMutation {workspace_id: $workspace_id})
RETURN event.event_id AS event_id, event.occurred_at AS occurred_at,
       event.actor AS actor, event.action AS action,
       event.detail_json AS detail_json
ORDER BY event.occurred_at, event.event_id
"""

READ_EVENT = """
MATCH (event:GraphMutation {workspace_id: $workspace_id, event_id: $event_id})
RETURN event.event_id AS event_id, event.occurred_at AS occurred_at,
       event.actor AS actor, event.action AS action,
       event.detail_json AS detail_json, event.nodes_json AS nodes_json,
       event.edges_json AS edges_json
"""

READ_PREVIOUS_EVENT = """
MATCH (event:GraphMutation {workspace_id: $workspace_id})
WHERE event.occurred_at < $occurred_at
   OR (event.occurred_at = $occurred_at AND event.event_id < $event_id)
RETURN event.nodes_json AS nodes_json, event.edges_json AS edges_json
ORDER BY event.occurred_at DESC, event.event_id DESC
LIMIT 1
"""

_listener_installed = False


def register_timeline_listener() -> None:
    """Install the persistence listener once, including across app reloads."""
    global _listener_installed
    if not _listener_installed:
        add_mutation_listener(persist_mutation)
        _listener_installed = True


def unregister_timeline_listener() -> None:
    """Remove the listener when the API lifespan ends (including in tests)."""
    global _listener_installed
    if _listener_installed:
        remove_mutation_listener(persist_mutation)
        _listener_installed = False


def persist_mutation(event: MutationEvent) -> None:
    """Persist a full, untruncated canvas snapshot after a graph mutation."""
    from app.db.neo4j_driver import get_driver

    driver = get_driver()
    graph = event.graph_snapshot or fetch_graph(
        driver, event.workspace_id, node_limit=None, edge_limit=None
    )
    with driver.session() as session:
        session.run(
            CREATE_EVENT,
            event_id=event.event_id,
            workspace_id=event.workspace_id,
            occurred_at=event.occurred_at,
            actor=event.actor,
            action=event.action,
            edge_id=event.edge_id or "",
            detail_json=json.dumps(event.detail, separators=(",", ":"), default=str),
            nodes_json=json.dumps(graph["nodes"] if isinstance(graph, dict) else graph.nodes, separators=(",", ":"), default=str),
            edges_json=json.dumps(graph["edges"] if isinstance(graph, dict) else graph.edges, separators=(",", ":"), default=str),
        ).consume()


def _decode_json(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    return json.loads(value)


def _summary(action: str, detail: dict[str, Any]) -> str:
    if action == "source.synced":
        source_kind = detail.get("kind", "source")
        external_ref = detail.get("external_ref", "")
        return f"Synced {source_kind}: {external_ref}".rstrip()
    if action == "source.graph_removed":
        return f"Removed {detail.get('nodes_removed', 0)} graph items"
    if action == "source.removed":
        return f"Removed {detail.get('kind', 'source')}: {detail.get('external_ref', '')}".rstrip()
    relationship = detail.get("relationship_type")
    verb = action.rsplit(".", 1)[-1].replace("_", " ")
    return f"{verb.title()} relationship" + (f" ({relationship})" if relationship else "")


def list_events(driver: Driver, workspace_id: str) -> list[dict[str, Any]]:
    with driver.session() as session:
        records = session.execute_read(
            lambda tx: list(tx.run(LIST_EVENTS, workspace_id=workspace_id))
        )
    events = []
    for record in records:
        detail = _decode_json(record.get("detail_json"), {})
        events.append(
            {
                "event_id": record["event_id"],
                "occurred_at": record["occurred_at"],
                "actor": record["actor"],
                "action": record["action"],
                "summary": _summary(record["action"], detail),
            }
        )
    return events


def _node_changes(before: list[dict], after: list[dict]) -> dict[str, list]:
    old = {node["key"]: node for node in before}
    new = {node["key"]: node for node in after}
    common = old.keys() & new.keys()
    return {
        "added": [new[key] for key in sorted(new.keys() - old.keys())],
        "removed": [old[key] for key in sorted(old.keys() - new.keys())],
        "updated": [
            {"before": old[key], "after": new[key]}
            for key in sorted(common)
            if old[key] != new[key]
        ],
    }


def _edge_changes(before: list[dict], after: list[dict]) -> dict[str, list]:
    def identity(edge: dict) -> tuple[str, str, str]:
        return edge["source"], edge["type"], edge["target"]

    old = {identity(edge): edge for edge in before}
    new = {identity(edge): edge for edge in after}
    common = old.keys() & new.keys()
    return {
        "added": [new[key] for key in sorted(new.keys() - old.keys())],
        "removed": [old[key] for key in sorted(old.keys() - new.keys())],
        "updated": [
            {"before": old[key], "after": new[key]}
            for key in sorted(common)
            if old[key] != new[key]
        ],
    }


def read_event_state(
    driver: Driver, workspace_id: str, event_id: str
) -> dict[str, Any] | None:
    with driver.session() as session:
        event = session.execute_read(
            lambda tx: tx.run(
                READ_EVENT, workspace_id=workspace_id, event_id=event_id
            ).single()
        )
        if event is None:
            return None
        previous = session.execute_read(
            lambda tx: tx.run(
                READ_PREVIOUS_EVENT,
                workspace_id=workspace_id,
                occurred_at=event["occurred_at"],
                event_id=event_id,
            ).single()
        )

    nodes = _decode_json(event["nodes_json"], [])
    edges = _decode_json(event["edges_json"], [])
    prior_nodes = _decode_json(previous["nodes_json"], []) if previous else []
    prior_edges = _decode_json(previous["edges_json"], []) if previous else []
    detail = _decode_json(event.get("detail_json"), {})
    return {
        "event": {
            "event_id": event["event_id"],
            "occurred_at": event["occurred_at"],
            "actor": event["actor"],
            "action": event["action"],
            "summary": _summary(event["action"], detail),
        },
        "graph": {
            "workspace_id": workspace_id,
            "nodes": nodes,
            "edges": edges,
            "truncated": False,
        },
        "diff": {
            "nodes": _node_changes(prior_nodes, nodes),
            "edges": _edge_changes(prior_edges, edges),
        },
    }
