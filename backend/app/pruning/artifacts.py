"""US-30: the artifacts the contradiction check compares, read out of Neo4j.

The Connection Agent's set (``ARTIFACT_LABELS``: pull requests, issues, document
sections, Jira issues) plus Slack and Discord messages. A decision made in a
chat thread contradicting a merged pull request is exactly the kind of thing
the check is for, so chat has to be in it.

Kept separate from ``app.agent.store`` on purpose: widening the shared
``ARTIFACT_LABELS`` would widen the Connection Agent too, and also the labels
manual relationships may be drawn between. This only changes what *this* check
reads.

A message has no title, so one is made from its opening words, as the canvas
labels it, with its channel in front: a reviewer has to be able to tell two
messages apart in the queue, and "#backend" says where the decision was made.
"""

from typing import Any

from neo4j import Driver

from app.agent.candidates import Artifact
from app.agent.store import ARTIFACT_PAGE_SIZE, BODY_LIMIT, to_artifact
from app.github.mapper import normalise_workspace_id
from app.graph.mutations import ARTIFACT_LABELS, _typed_id, parse_key
from app.graph.queries import node_key

MESSAGE_LABEL = "Message"
#: What the check compares. Labels are interpolated into Cypher, so this must
#: stay a closed set of constants.
CHECKED_LABELS: tuple[str, ...] = (*ARTIFACT_LABELS, MESSAGE_LABEL)
#: Characters of a message's opening used as its title.
MESSAGE_TITLE_LENGTH = 80

_LABEL_PREDICATE = " OR ".join(f"n:{label}" for label in CHECKED_LABELS)

# Authors link by AUTHORED (GitHub, Jira, uploads) or POSTED (chat). A message's
# channel is read for its title.
_ALL = f"""
MATCH (n)
WHERE ({_LABEL_PREDICATE}) AND n.workspace_id = $ws
OPTIONAL MATCH (a:Author {{workspace_id: $ws}})-[:AUTHORED|POSTED]->(n)
OPTIONAL MATCH (n)-[:IN_CHANNEL]->(c:Channel {{workspace_id: $ws}})
RETURN labels(n) AS labels, properties(n) AS props,
       head(collect(DISTINCT a.login)) AS author, head(collect(DISTINCT c.name)) AS channel
ORDER BY props.id
SKIP $skip
LIMIT $limit
"""

_BY_IDS = """
MATCH (n:{label})
WHERE n.workspace_id = $ws AND n.id IN $ids
OPTIONAL MATCH (a:Author {{workspace_id: $ws}})-[:AUTHORED|POSTED]->(n)
OPTIONAL MATCH (n)-[:IN_CHANNEL]->(c:Channel {{workspace_id: $ws}})
RETURN labels(n) AS labels, properties(n) AS props,
       head(collect(DISTINCT a.login)) AS author, head(collect(DISTINCT c.name)) AS channel
"""


def message_title(body: str, channel: str | None) -> str:
    """``#general: We are moving sessions to Redis…`` -- channel, then opening words."""
    text = " ".join((body or "").split()) or "(no text)"
    if len(text) > MESSAGE_TITLE_LENGTH:
        text = text[: MESSAGE_TITLE_LENGTH - 1].rstrip() + "…"
    return f"#{channel}: {text}" if channel else text


def to_checked_artifact(
    labels: list[str], props: dict[str, Any], author: str | None, channel: str | None, workspace_id: str
) -> Artifact:
    if MESSAGE_LABEL not in labels:
        return to_artifact(labels, props, author, workspace_id)
    body = str(props.get("body") or "")
    return Artifact(
        key=node_key([MESSAGE_LABEL], props.get("id")),
        label=MESSAGE_LABEL,
        id=props.get("id"),
        workspace_id=workspace_id,
        title=message_title(body, channel),
        body=body[:BODY_LIMIT],
        url=props.get("html_url"),
        author=author,
        created_at=props.get("created_at"),
    )


def _row(record, ws: str) -> Artifact:
    return to_checked_artifact(record["labels"], record["props"], record["author"], record["channel"], ws)


class CheckedArtifactStore:
    """``fetch_artifacts`` over ``CHECKED_LABELS``, paged like ``Neo4jStore``."""

    def __init__(self, driver: Driver):
        self.driver = driver

    def fetch_artifacts(self, workspace_id) -> list[Artifact]:
        ws = normalise_workspace_id(workspace_id)
        found: list[Artifact] = []
        skip = 0
        with self.driver.session() as session:
            while True:
                page = list(session.execute_read(lambda tx: list(
                    tx.run(_ALL, ws=ws, skip=skip, limit=ARTIFACT_PAGE_SIZE))))
                found.extend(_row(record, ws) for record in page)
                if len(page) < ARTIFACT_PAGE_SIZE:
                    break
                skip += ARTIFACT_PAGE_SIZE
        return found


def fetch_artifacts_by_key(driver: Driver, workspace_id, keys: set[str]) -> dict[str, Artifact]:
    """The current state of each artifact named in ``keys`` that still exists.

    One read per label, drawn only from ``CHECKED_LABELS``. A key whose node has
    gone is simply absent from the result -- that absence is what marks a stored
    finding's item as "no longer in the graph".
    """
    ws = normalise_workspace_id(workspace_id)
    by_label: dict[str, list] = {}
    for key in keys:
        label, raw = parse_key(key)
        if label in CHECKED_LABELS:
            by_label.setdefault(label, []).append(_typed_id(raw))
    found: dict[str, Artifact] = {}
    if not by_label:
        return found
    with driver.session() as session:
        for label, ids in by_label.items():
            query = _BY_IDS.format(label=label)
            rows = session.execute_read(lambda tx: list(tx.run(query, ws=ws, ids=ids)))
            for record in rows:
                artifact = _row(record, ws)
                found[artifact.key] = artifact
    return found
