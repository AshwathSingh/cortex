"""T-14.2: workspace-scoped Cypher for the Graph Explorer's bulk fetch.

One read per request: every node in the workspace, then every edge whose *both*
endpoints are in that workspace. Nodes with no edges are included -- an Issue
whose author was deleted still belongs on the canvas.

Scoping is `n.workspace_id = $workspace_id` and nothing else. Nodes carry the
workspace as a property (see `app.db.schema`), so a single equality predicate is
the whole boundary; there is no Workspace node to traverse from.

`workspace_id` is normalised with the *same* function the writer uses
(`app.github.mapper.normalise_workspace_id`). That is deliberate: if read and
write disagreed on the canonical form of a UUID, filtering would silently return
nothing. Do not reimplement it here.
"""

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from neo4j import Driver

from app.github.mapper import normalise_workspace_id

# The labels the Graph Explorer knows how to draw. Interpolated into Cypher
# below, which is safe *only* because this is a module constant -- never accept a
# label from a request (see the neo4j_function.py caveat in CLAUDE.md).
GRAPH_LABELS: tuple[str, ...] = (
    "Author",
    "PullRequest",
    "Issue",
    # US-09 and US-08. These four carry prefixed string ids rather than
    # integers; see ``coerce_node_id``, ``app.uploads.graph`` and
    # ``app.sources.chat_graph``.
    "Document",
    "DocumentSection",
    "Channel",
    "Message",
    # US-13: Jira issues. Prefixed string ids (``jira/<issue id>``).
    "JiraIssue",
)

# Ceilings so one enormous workspace cannot stall the browser or the API. The
# response reports whether either was hit.
DEFAULT_NODE_LIMIT = 2_000
DEFAULT_EDGE_LIMIT = 6_000
DEFAULT_ORIGIN_LIMIT = 100


def active_edge(variable: str) -> str:
    """The one status filter every graph read applies to a relationship.

    ``pending_review`` and ``rejected`` agent edges are not part of the graph
    (RAG, stats, contradiction checks, the canvas). Edges written before
    ``status`` existed have none and count as active. Teammates: use this in any
    new edge read rather than re-deriving it.
    """
    return f"coalesce({variable}.status, 'active') = 'active'"


def _label_predicate(variable: str) -> str:
    return " OR ".join(f"{variable}:{label}" for label in GRAPH_LABELS)


# Both queries ORDER BY before LIMIT. Without it the limit slices an arbitrary
# subset, so two requests against an unchanged workspace could return different
# nodes and the canvas would reshuffle on reload for no reason.
NODES_QUERY = f"""
MATCH (n)
WHERE ({_label_predicate("n")}) AND n.workspace_id = $workspace_id
  AND ($node_types IS NULL OR any(label IN labels(n) WHERE label IN $node_types))
  AND ($search_term IS NULL OR any(value IN [n.title, n.login, n.body, n.repo, n.number, n.id]
      WHERE value IS NOT NULL AND toLower(toString(value)) CONTAINS $search_term))
RETURN labels(n) AS labels, properties(n) AS props
ORDER BY head(labels(n)), n.id
LIMIT $limit
"""

EDGES_QUERY = f"""
MATCH (a)-[r]->(b)
WHERE ({_label_predicate("a")}) AND ({_label_predicate("b")})
  AND a.workspace_id = $workspace_id AND b.workspace_id = $workspace_id
  AND {active_edge("r")}
  AND ($node_types IS NULL OR any(label IN labels(a) WHERE label IN $node_types))
  AND ($node_types IS NULL OR any(label IN labels(b) WHERE label IN $node_types))
  AND ($search_term IS NULL OR (
      any(value IN [a.title, a.login, a.body, a.repo, a.number, a.id]
          WHERE value IS NOT NULL AND toLower(toString(value)) CONTAINS $search_term)
      AND any(value IN [b.title, b.login, b.body, b.repo, b.number, b.id]
          WHERE value IS NOT NULL AND toLower(toString(value)) CONTAINS $search_term)))
RETURN labels(a) AS source_labels, a.id AS source_id,
       labels(b) AS target_labels, b.id AS target_id,
       type(r) AS type,
       CASE type(r) WHEN 'AGENT_RELATIONSHIP' THEN coalesce(r.origin, 'agent')
                    WHEN 'MANUAL_RELATIONSHIP' THEN 'manual' ELSE null END AS origin,
       r.relationship_type AS relationship_type, r.confidence AS confidence,
       r.created_at AS created_at
ORDER BY head(labels(a)), a.id, head(labels(b)), b.id, type(r)
LIMIT $limit
"""

GRAPH_COUNTS_QUERY = f"""
MATCH (n)
WHERE ({_label_predicate('n')}) AND n.workspace_id = $workspace_id
WITH count(n) AS total_nodes
CALL {{
  MATCH (a)-[r]->(b)
  WHERE ({_label_predicate('a')}) AND ({_label_predicate('b')})
    AND a.workspace_id = $workspace_id AND b.workspace_id = $workspace_id
    AND {active_edge('r')}
  RETURN count(r) AS total_edges
}}
RETURN total_nodes, total_edges
"""

NODE_DETAILS_QUERY = f"""
MATCH (n)
WHERE ({_label_predicate("n")})
  AND $node_type IN labels(n) AND n.id = $node_id
  AND n.workspace_id = $workspace_id
OPTIONAL MATCH (n)-[r]-(related)
WHERE ({_label_predicate("related")})
  AND related.workspace_id = $workspace_id
  AND {active_edge("r")}
WITH n, r, related
ORDER BY head(labels(related)), related.id, type(r)
LIMIT $origin_limit
WITH n, collect(CASE WHEN r IS NULL THEN null ELSE {{
  labels: labels(related),
  props: {{id: related.id, login: related.login, number: related.number,
          title: related.title, html_url: related.html_url,
          filename: related.filename, heading: related.heading,
          position: related.position, name: related.name,
          body: related.body}},
  relationship: type(r),
  direction: CASE WHEN startNode(r) = n THEN 'outgoing' ELSE 'incoming' END
}} END) AS connected
RETURN labels(n) AS labels, properties(n) AS props, connected
"""

EDGE_DETAILS_QUERY = f"""
MATCH (source)-[r]->(target)
WHERE ({_label_predicate("source")}) AND ({_label_predicate("target")})
  AND $source_type IN labels(source) AND source.id = $source_id
  AND $target_type IN labels(target) AND target.id = $target_id
  AND source.workspace_id = $workspace_id
  AND target.workspace_id = $workspace_id
  AND type(r) = $edge_type
  AND {active_edge("r")}
RETURN labels(source) AS source_labels, properties(source) AS source_props,
       labels(target) AS target_labels, properties(target) AS target_props,
       type(r) AS type, properties(r) AS props
ORDER BY type(r)
LIMIT 1
"""

DELETE_EDGE_QUERY = f"""
MATCH (source)-[r]->(target)
WHERE ({_label_predicate("source")}) AND ({_label_predicate("target")})
  AND $source_type IN labels(source) AND source.id = $source_id
  AND $target_type IN labels(target) AND target.id = $target_id
  AND source.workspace_id = $workspace_id AND target.workspace_id = $workspace_id
  AND type(r) = $edge_type AND type(r) <> 'AGENT_RELATIONSHIP'
WITH collect(r) AS relationships
WITH relationships, size(relationships) AS deleted
FOREACH (relationship IN relationships | DELETE relationship)
RETURN deleted
"""

CREATE_MANUAL_EDGE_QUERY = f"""
MATCH (source), (target)
WHERE ({_label_predicate("source")}) AND ({_label_predicate("target")})
  AND $source_type IN labels(source) AND source.id = $source_id
  AND $target_type IN labels(target) AND target.id = $target_id
  AND source.workspace_id = $workspace_id AND target.workspace_id = $workspace_id
WITH source, target
WHERE NOT EXISTS {{ MATCH (source)-[x]-(target) WHERE {active_edge("x")} }}
CREATE (source)-[r:MANUAL_RELATIONSHIP {{relationship_type: $relationship_type,
  rationale: $rationale, workspace_id: $workspace_id, created_by: $created_by,
  origin: 'manual', status: 'active'}}]->(target)
RETURN type(r) AS type
"""

SOURCES_QUERY = """
MATCH (source)
WHERE (source:Repository OR source:PullRequest OR source:Issue)
  AND source.workspace_id = $workspace_id
  AND source.repo IS NOT NULL
WITH DISTINCT source.repo AS repo
OPTIONAL MATCH (n)
WHERE (n:PullRequest OR n:Issue)
  AND n.workspace_id = $workspace_id
  AND n.repo = repo
RETURN repo,
       sum(CASE WHEN n:PullRequest THEN 1 ELSE 0 END) AS pull_requests,
       sum(CASE WHEN n:Issue THEN 1 ELSE 0 END) AS issues,
       count(n) AS total_items
ORDER BY toLower(repo), repo
"""


# Uploaded documents are counted separately from repositories: they group on
# ``source_ref`` (the filename that ``data_sources`` keys on) rather than on
# ``repo``, and a section is the unit a reader cares about.
UPLOAD_SOURCES_QUERY = """
MATCH (d:Document)
WHERE d.workspace_id = $workspace_id AND d.source_ref IS NOT NULL
WITH DISTINCT d.source_ref AS source_ref
OPTIONAL MATCH (s:DocumentSection)
WHERE s.workspace_id = $workspace_id AND s.source_ref = source_ref
RETURN source_ref, count(DISTINCT s) AS sections
"""

# Chat sources, likewise: they group on ``source_ref`` (the Slack team or
# Discord guild that ``data_sources`` keys on) rather than on ``repo``, and a
# channel is itself an indexed item.
CHAT_SOURCES_QUERY = """
MATCH (c:Channel)
WHERE c.workspace_id = $workspace_id AND c.source_ref IS NOT NULL
WITH DISTINCT c.source_ref AS source_ref
OPTIONAL MATCH (channel:Channel)
WHERE channel.workspace_id = $workspace_id
  AND channel.source_ref = source_ref
WITH source_ref, count(DISTINCT channel) AS channels,
     head(collect(channel.kind)) AS kind
OPTIONAL MATCH (message:Message)
WHERE message.workspace_id = $workspace_id
  AND message.source_ref = source_ref
RETURN source_ref, channels, kind, count(DISTINCT message) AS messages
ORDER BY source_ref
"""


# Jira, likewise grouped on ``source_ref`` (the site URL ``data_sources`` keys on).
JIRA_SOURCES_QUERY = """
MATCH (i:JiraIssue)
WHERE i.workspace_id = $workspace_id AND i.source_ref IS NOT NULL
RETURN i.source_ref AS source_ref, count(i) AS issues
ORDER BY source_ref
"""


@dataclass
class GraphPayload:
    """What the endpoint serialises. Keys are stable; the frontend builds on them."""

    workspace_id: str
    nodes: list[dict[str, Any]] = field(default_factory=list)
    edges: list[dict[str, Any]] = field(default_factory=list)
    truncated: bool = False


@dataclass(frozen=True)
class SourceSummaryPayload:
    """Indexed graph items for one connected source.

    ``repo`` is the source's reference -- ``owner/name`` for GitHub, the
    filename for an uploaded document, the Slack team id or Discord guild id for
    a chat source. The field name predates all three and the Sources page builds
    on it, so it stays.
    """

    repo: str
    pull_requests: int = 0
    issues: int = 0
    total_items: int = 0
    sections: int = 0
    channels: int = 0
    messages: int = 0
    #: The provider the nodes were written by, where they record one. None for
    #: a repository, whose nodes predate the property.
    kind: str | None = None


def node_key(labels: list[str] | tuple[str, ...], node_id: Any) -> str:
    """Stable per-node identity for the client: ``"PullRequest:42"``.

    A GitHub id is only unique *within* a label -- an Author id and an Issue id
    are different numbering spaces and can collide numerically -- so the raw id
    alone is not safe as a canvas key.
    """
    return f"{_primary_label(labels)}:{node_id}"


def _primary_label(labels: list[str] | tuple[str, ...]) -> str:
    for label in labels:
        if label in GRAPH_LABELS:
            return label
    # Only reachable if a node gained a label outside GRAPH_LABELS; keep it
    # addressable rather than dropping it silently.
    return labels[0] if labels else "Unknown"


#: A section with no heading is labelled by its opening words.
SECTION_TITLE_LENGTH = 80
#: A message has no title of its own, so the canvas label is its opening words.
MESSAGE_TITLE_LENGTH = 80


def _display_title(label: str, props: dict[str, Any]) -> str:
    if label == "Author":
        return str(props.get("login") or f"author {props.get('id')}")
    if label == "Document":
        return str(props.get("filename") or props.get("id"))
    if label == "DocumentSection":
        heading = props.get("heading") or props.get("title")
        if heading:
            return str(heading)
        body = " ".join((props.get("body") or "").split())
        if not body:
            position = props.get("position")
            return f"Section {int(position) + 1}" if position is not None else "Section"
        if len(body) <= SECTION_TITLE_LENGTH:
            return body
        return body[: SECTION_TITLE_LENGTH - 1].rstrip() + "\u2026"
    if label == "Channel":
        name = props.get("name")
        return f"#{name}" if name else str(props.get("id"))
    if label == "JiraIssue":
        return str(props.get("title") or props.get("key") or props.get("id"))
    if label == "Message":
        body = " ".join((props.get("body") or "").split())
        if not body:
            return "(no text)"
        if len(body) <= MESSAGE_TITLE_LENGTH:
            return body
        return body[: MESSAGE_TITLE_LENGTH - 1].rstrip() + "\u2026"
    number = props.get("number")
    title = props.get("title") or ""
    return f"#{number} {title}".strip() if number is not None else title


def _node_payload(labels: list[str], props: dict[str, Any]) -> dict[str, Any]:
    label = _primary_label(labels)
    return {
        "key": node_key(labels, props.get("id")),
        "id": props.get("id"),
        "type": label,
        "title": _display_title(label, props),
        "url": props.get("html_url"),
        "state": props.get("state"),
        "repo": props.get("repo"),
        "number": props.get("number"),
    }


def fetch_graph(
    driver: Driver,
    workspace_id: str | uuid.UUID,
    *,
    node_limit: int | None = DEFAULT_NODE_LIMIT,
    edge_limit: int | None = DEFAULT_EDGE_LIMIT,
    node_types: tuple[str, ...] | list[str] | None = None,
    search_query: str | None = None,
) -> GraphPayload:
    """Every node and edge in one workspace, in a single read transaction.

    Edges referencing a node dropped by ``node_limit`` are discarded, so the
    client never receives a dangling endpoint.
    """
    workspace = normalise_workspace_id(workspace_id)
    if node_types is not None and any(node_type not in GRAPH_LABELS for node_type in node_types):
        raise ValueError("Unknown graph node type")
    selected_types = list(node_types) if node_types is not None else None
    search_term = (" ".join(search_query.casefold().split()) or None) if search_query else None

    node_query = NODES_QUERY if node_limit is not None else NODES_QUERY.replace("\nLIMIT $limit\n", "\n")
    edge_query = EDGES_QUERY if edge_limit is not None else EDGES_QUERY.replace("\nLIMIT $limit\n", "\n")

    def work(tx) -> tuple[list, list]:
        node_parameters = {
            "workspace_id": workspace,
            "node_types": selected_types,
            "search_term": search_term,
        }
        edge_parameters = dict(node_parameters)
        if node_limit is not None:
            node_parameters["limit"] = node_limit
        if edge_limit is not None:
            edge_parameters["limit"] = edge_limit
        nodes = list(
            tx.run(
                node_query,
                **node_parameters,
            )
        )
        edges = list(
            tx.run(
                edge_query,
                **edge_parameters,
            )
        )
        return nodes, edges

    with driver.session() as session:
        node_records, edge_records = session.execute_read(work)

    nodes = [_node_payload(r["labels"], r["props"]) for r in node_records]
    present = {n["key"] for n in nodes}

    edges = []
    dropped = 0
    for record in edge_records:
        source = node_key(record["source_labels"], record["source_id"])
        target = node_key(record["target_labels"], record["target_id"])
        if source in present and target in present:
            edges.append({
                "source": source, "target": target, "type": record["type"],
                "origin": record.get("origin"),
                "relationship_type": record.get("relationship_type"),
                "confidence": record.get("confidence"),
                "created_at": record.get("created_at"),
            })
        else:
            dropped += 1

    truncated = (
        (node_limit is not None and len(node_records) >= node_limit)
        or (edge_limit is not None and len(edge_records) >= edge_limit)
        or dropped > 0
    )
    return GraphPayload(
        workspace_id=workspace, nodes=nodes, edges=edges, truncated=truncated
    )


def fetch_graph_in_transaction(tx, workspace_id: str | uuid.UUID) -> GraphPayload:
    """Read the complete canvas using the caller's open Neo4j transaction.

    Mutation writers use this before committing so their timeline snapshot is
    isolated from graph writes that commit afterward.
    """
    workspace = normalise_workspace_id(workspace_id)
    node_query = NODES_QUERY.replace("\nLIMIT $limit\n", "\n")
    edge_query = EDGES_QUERY.replace("\nLIMIT $limit\n", "\n")
    params = {"workspace_id": workspace, "node_types": None, "search_term": None}
    node_records = list(tx.run(node_query, **params) or [])
    edge_records = list(tx.run(edge_query, **params) or [])
    nodes = [_node_payload(r["labels"], r["props"]) for r in node_records]
    present = {node["key"] for node in nodes}
    edges = []
    for record in edge_records:
        source = node_key(record["source_labels"], record["source_id"])
        target = node_key(record["target_labels"], record["target_id"])
        if source in present and target in present:
            edges.append({
                "source": source, "target": target, "type": record["type"],
                "origin": record.get("origin"),
                "relationship_type": record.get("relationship_type"),
                "confidence": record.get("confidence"),
                "created_at": record.get("created_at"),
            })
    return GraphPayload(workspace_id=workspace, nodes=nodes, edges=edges)


def fetch_graph_counts(
    driver: Driver, workspace_id: str | uuid.UUID
) -> dict[str, int]:
    """Read exact graph totals without materialising every node or edge."""
    workspace = normalise_workspace_id(workspace_id)

    def work(tx):
        return tx.run(GRAPH_COUNTS_QUERY, workspace_id=workspace).single()

    with driver.session() as session:
        record = session.execute_read(work)

    return {
        "total_nodes": int(record["total_nodes"]),
        "total_edges": int(record["total_edges"]),
    }


def fetch_source_summaries(
    driver: Driver, workspace_id: str | uuid.UUID
) -> list[SourceSummaryPayload]:
    """Summarise every connected source and its indexed graph items.

    Three reads in one transaction rather than one union query: repositories
    group on ``repo`` and count pull requests and issues, while uploads and chat
    connections group on ``source_ref`` and count sections, or channels and
    messages. Forcing them into a single aggregation would make every part
    harder to read than the merge below.
    """
    workspace = normalise_workspace_id(workspace_id)

    def work(tx) -> tuple[list, list, list, list]:
        repos = list(tx.run(SOURCES_QUERY, workspace_id=workspace))
        uploads = list(tx.run(UPLOAD_SOURCES_QUERY, workspace_id=workspace))
        chats = list(tx.run(CHAT_SOURCES_QUERY, workspace_id=workspace))
        jira = list(tx.run(JIRA_SOURCES_QUERY, workspace_id=workspace))
        return repos, uploads, chats, jira

    with driver.session() as session:
        repo_records, upload_records, chat_records, jira_records = (
            session.execute_read(work)
        )

    summaries = [
        SourceSummaryPayload(
            repo=str(record["repo"]),
            pull_requests=int(record["pull_requests"]),
            issues=int(record["issues"]),
            total_items=int(record["total_items"]),
        )
        for record in repo_records
    ]
    summaries.extend(
        SourceSummaryPayload(
            repo=str(record["source_ref"]),
            sections=int(record["sections"]),
            # The document node is an indexed item too, alongside its sections.
            total_items=int(record["sections"]) + 1,
            kind="upload",
        )
        for record in upload_records
    )
    summaries.extend(
        SourceSummaryPayload(
            repo=str(record["source_ref"]),
            channels=int(record["channels"]),
            messages=int(record["messages"]),
            kind=record["kind"],
            # A channel is an item the connection contributed, same as a message.
            total_items=int(record["channels"]) + int(record["messages"]),
        )
        for record in chat_records
    )
    summaries.extend(
        SourceSummaryPayload(
            repo=str(record["source_ref"]),
            issues=int(record["issues"]),
            total_items=int(record["issues"]),
            kind="jira",
        )
        for record in jira_records
    )
    summaries.sort(key=lambda summary: (summary.repo.lower(), summary.repo))
    return summaries


def _origin(
    labels: list[str],
    props: dict[str, Any],
    relationship: str | None = None,
    direction: str | None = None,
) -> dict[str, Any] | None:
    url = props.get("html_url")
    if not url:
        return None
    label = _primary_label(labels)
    origin: dict[str, Any] = {
        "key": node_key(labels, props.get("id")),
        "type": label,
        "title": _display_title(label, props),
        "url": url,
        "relationship": relationship,
        "direction": direction,
    }
    return origin


# Presentation metadata is opt-in. IDs remain in the typed navigation fields;
# credentials, hashes, provider references and new properties never flow through
# the generic attributes dictionary to the inspector.
DETAIL_ATTRIBUTE_NAMES = frozenset(
    json.loads(Path(__file__).with_name("detail-attributes.json").read_text())
)


def detail_attributes(props: dict[str, Any]) -> dict[str, str | int | float]:
    return {
        key: value for key, value in props.items()
        if key in DETAIL_ATTRIBUTE_NAMES
        and type(value) in (str, int, float)
        and value != ""
    }


def _details_payload(
    labels: list[str], props: dict[str, Any], connected=()
) -> dict[str, Any]:
    label = _primary_label(labels)
    attributes = detail_attributes(props)
    origins = []
    own_origin = _origin(labels, props)
    if own_origin:
        origins.append(own_origin)
    for item in connected:
        if not item:
            continue
        origin = _origin(
            item["labels"], item["props"], item["relationship"], item["direction"]
        )
        if origin:
            origins.append(origin)
    return {
        "key": node_key(labels, props.get("id")),
        "id": props.get("id"),
        "type": label,
        "title": _display_title(label, props),
        "content": props.get("body"),
        "attributes": attributes,
        "origins": origins,
    }


def fetch_node_details(
    driver: Driver,
    workspace_id: str | uuid.UUID,
    node_type: str,
    node_id: int | str,
) -> dict[str, Any] | None:
    """Fetch a workspace node and its directly connected provenance."""
    workspace = normalise_workspace_id(workspace_id)

    def work(tx):
        return tx.run(
            NODE_DETAILS_QUERY,
            workspace_id=workspace,
            node_type=node_type,
            node_id=node_id,
            origin_limit=DEFAULT_ORIGIN_LIMIT,
        ).single()

    with driver.session() as session:
        record = session.execute_read(work)
    if record is None:
        return None
    return _details_payload(record["labels"], record["props"], record["connected"])


def coerce_node_id(raw: str) -> int | str:
    """Recover a node id's type from its text form.

    GitHub ids are integers in the graph; uploaded-document and chat ids are
    prefixed strings, but a node key is text either way -- and Neo4j will not
    match 42 against "42". Every prefixed id contains a ``/`` (see
    ``app.uploads.graph`` and ``app.sources.chat_graph``), so this attempt fails
    for all of them and succeeds for every GitHub id.
    """
    try:
        return int(raw)
    except ValueError:
        return raw


def _parse_node_key(key: str) -> tuple[str, int | str]:
    node_type, separator, raw_id = key.partition(":")
    if not separator or node_type not in GRAPH_LABELS or not raw_id:
        raise ValueError("Invalid graph node key")
    return node_type, coerce_node_id(raw_id)


def parse_graph_target_key(key: str) -> tuple[str, str | None, str | None]:
    """Validate node/edge shape before splitting or looking up tombstones."""
    import re

    key = key.strip()
    if not key or len(key) > 512:
        raise ValueError("Invalid graph target key")
    parts = key.split("|")
    if len(parts) == 1:
        _parse_node_key(parts[0])
        return parts[0], None, None
    if len(parts) != 3 or re.fullmatch(r"[A-Z][A-Z0-9_]{0,99}", parts[1]) is None:
        raise ValueError("Invalid graph edge key")
    _parse_node_key(parts[0])
    _parse_node_key(parts[2])
    return parts[0], parts[1], parts[2]


def fetch_edge_details(
    driver: Driver,
    workspace_id: str | uuid.UUID,
    source_key: str,
    target_key: str,
    edge_type: str,
) -> dict[str, Any] | None:
    """Fetch one workspace edge and both endpoints."""
    workspace = normalise_workspace_id(workspace_id)
    source_type, source_id = _parse_node_key(source_key)
    target_type, target_id = _parse_node_key(target_key)

    def work(tx):
        return tx.run(
            EDGE_DETAILS_QUERY,
            workspace_id=workspace,
            source_type=source_type,
            source_id=source_id,
            target_type=target_type,
            target_id=target_id,
            edge_type=edge_type,
        ).single()

    with driver.session() as session:
        record = session.execute_read(work)
    if record is None:
        return None

    source = _details_payload(record["source_labels"], record["source_props"])
    target = _details_payload(record["target_labels"], record["target_props"])
    relation_props = record["props"]
    content = relation_props.get("evidence") or relation_props.get("content") or relation_props.get("rationale") or (
        f"{source['title']} is connected to {target['title']} by {record['type']}."
    )
    return {
        "key": f"{source_key}|{record['type']}|{target_key}",
        "type": record["type"],
        "title": record["type"].replace("_", " ").title(),
        "content": content,
        "source": source,
        "target": target,
        "attributes": detail_attributes(relation_props),
        "origins": source["origins"] + target["origins"],
    }


def mutate_graph_edge(driver: Driver, workspace_id, source_key: str, target_key: str,
                      edge_type: str, *, delete: bool, relationship_type: str = "RELATED_TO",
                      rationale: str = "", created_by: str = "") -> bool:
    """Delete a relationship or create a workspace-scoped manual relationship."""
    workspace = normalise_workspace_id(workspace_id)
    source_type, source_id = _parse_node_key(source_key)
    target_type, target_id = _parse_node_key(target_key)
    params = dict(workspace_id=workspace, source_type=source_type, source_id=source_id,
                  target_type=target_type, target_id=target_id)
    with driver.session() as session:
        if delete:
            if edge_type == "AGENT_RELATIONSHIP":
                # Kept as a ``rejected`` tombstone so the agent never re-suggests it.
                from app.graph.mutations import reject_agent_edge_by_endpoints

                return reject_agent_edge_by_endpoints(
                    driver, workspace, source_label=source_type, source_id=source_id,
                    target_label=target_type, target_id=target_id, edge_type=edge_type,
                    user_id=created_by)
            record = session.execute_write(lambda tx: tx.run(
                DELETE_EDGE_QUERY, **params, edge_type=edge_type
            ).single())
            changed = bool(record and record["deleted"])
            action = "edge.removed"
        else:
            record = session.execute_write(lambda tx: tx.run(
                CREATE_MANUAL_EDGE_QUERY, **params, relationship_type=relationship_type,
                rationale=rationale, created_by=created_by,
            ).single())
            changed = record is not None
            action = "edge.created"
    if changed:
        from app.graph.mutations import MutationEvent, record_mutation

        record_mutation(
            MutationEvent(
                workspace,
                f"user:{created_by}" if created_by else "system:unknown",
                action,
                detail={
                    "source_key": source_key,
                    "target_key": target_key,
                    "relationship_type": relationship_type,
                },
            )
        )
    return changed


# ---------------------------------------------------------------------------
# Workspace deletion (US-05)
# ---------------------------------------------------------------------------

# Every label the ingestion pipeline writes. Interpolated into Cypher, which is
# safe only because it is a module constant (see GRAPH_LABELS above).
WORKSPACE_NODE_LABELS: tuple[str, ...] = ("Repository", *GRAPH_LABELS)

DELETE_BATCH_SIZE = 1_000


def _delete_batch_query(label: str | None) -> str:
    match = f"(n:{label} {{workspace_id: $workspace_id}})" if label else (
        "(n {workspace_id: $workspace_id})"
    )
    # DETACH DELETE also removes every relationship, so edges go with their nodes.
    return (
        f"MATCH {match} WITH n LIMIT $batch "
        "DETACH DELETE n RETURN count(*) AS deleted"
    )


def delete_workspace_graph(
    driver: Driver, workspace_id: uuid.UUID | str, *, batch_size: int = DELETE_BATCH_SIZE
) -> int:
    """Remove every node (and its relationships) the workspace owns; return the count.

    Idempotent and resumable: each batch is its own transaction, so a failure
    part-way leaves a smaller graph and calling this again carries on. Batching
    keeps a very large workspace from building one giant transaction.

    Known labels go first because the (label, workspace_id) index makes each
    batch cheap; a final label-less sweep catches anything a future label or a
    hand-written node left behind. Uses the same id normaliser as the writer.
    """
    ws = normalise_workspace_id(workspace_id)
    total = 0
    for label in (*WORKSPACE_NODE_LABELS, None):
        query = _delete_batch_query(label)
        while True:
            with driver.session() as session:
                deleted = session.execute_write(
                    lambda tx: tx.run(query, workspace_id=ws, batch=batch_size).single()[
                        "deleted"
                    ]
                )
            total += deleted
            if deleted < batch_size:
                break
    return total
