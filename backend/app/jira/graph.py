"""T-1.3: writing Jira issues into the graph as ``JiraIssue`` nodes.

Id is ``jira/<site host>/<issue.id>``: the issue id is stable when an issue
moves projects (the key is not), and the prefix keeps it a string so
``coerce_node_id`` never turns it into an int (see ``app/sources/README.md``,
"Graph ids"). The site is part of the id -- not just a ``source_ref``
property -- because issue ids are only unique within one Jira Cloud site:
disconnecting and connecting a *different* site reuses the same low ids, and
without the site in the key the new site's import would silently overwrite
the old site's retained artifacts instead of coexisting beside them. MERGE is
on ``(id, workspace_id)``, so re-importing updates in place and two workspaces
never share a node. ``SET +=`` overwrites every mapped property, a cleared
assignee included, and leaves ``analysis_hash`` (the agent's) alone.
"""

import uuid
from datetime import datetime
from typing import Any

from neo4j import Driver

from app.github.mapper import normalise_workspace_id
from app.jira.adf import adf_to_text

UPSERT_ISSUES = """
UNWIND $rows AS row
MERGE (i:JiraIssue {id: row.id, workspace_id: $workspace_id})
SET i += row.props
"""


def node_id(site_url: str, issue_id: str | int) -> str:
    site = site_url.removeprefix("https://").removeprefix("http://")
    return f"jira/{site}/{issue_id}"


def parse_jira_datetime(value: str | None) -> str | None:
    """Jira writes ``2026-12-01T20:04:04.236-0500``; store ISO-8601 with a colon."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        return None


def issue_row(
    issue: dict[str, Any], *, site_url: str, source_ref: str, connection_id: str
) -> dict[str, Any]:
    fields = issue.get("fields") or {}
    status = fields.get("status") or {}
    url = f'{site_url}/browse/{issue["key"]}'
    return {
        "id": node_id(site_url, issue["id"]),
        "props": {
            "id": node_id(site_url, issue["id"]),
            "external_id": str(issue["id"]),
            "key": issue["key"],
            "title": f'{issue["key"]}: {fields.get("summary") or ""}'.strip(),
            # Plain text, so the Connection Agent, Graph RAG and citations get a
            # clean body. A status-only change leaves title+body, and so the
            # agent's content hash, untouched: it is not re-analysed.
            "body": adf_to_text(fields.get("description")),
            "status": status.get("name"),
            "status_category": (status.get("statusCategory") or {}).get("key"),
            "assignee": (fields.get("assignee") or {}).get("displayName"),
            "issue_type": (fields.get("issuetype") or {}).get("name"),
            "priority": (fields.get("priority") or {}).get("name"),
            "project_key": (fields.get("project") or {}).get("key"),
            "created_at": parse_jira_datetime(fields.get("created")),
            "updated_at": parse_jira_datetime(fields.get("updated")),
            "html_url": url,
            "source_url": url,
            "source": "jira",
            "kind": "jira",
            "source_ref": source_ref,
            "connection_id": connection_id,
        },
    }


def write_jira_graph(
    driver: Driver,
    *,
    workspace_id: str | uuid.UUID,
    rows: list[dict[str, Any]],
    capture_snapshot: bool = False,
) -> Any:
    """All rows in one transaction, so a failed import writes nothing."""
    workspace = normalise_workspace_id(workspace_id)

    from app.graph.queries import fetch_graph_in_transaction

    def work(tx):
        if rows:
            tx.run(UPSERT_ISSUES, rows=rows, workspace_id=workspace)
        return fetch_graph_in_transaction(tx, workspace) if capture_snapshot else None

    with driver.session() as session:
        snapshot = session.execute_write(work)
    return snapshot if capture_snapshot else None


REMOVAL_PREVIEW = """
MATCH (n:JiraIssue {workspace_id: $workspace_id, source_ref: $ref})
OPTIONAL MATCH (n)-[r]-()
RETURN count(DISTINCT n) AS artifacts, count(DISTINCT r) AS edges
"""


def removal_preview(
    driver: Driver, *, workspace_id: str | uuid.UUID, site_url: str
) -> dict[str, int]:
    """How many Jira artifacts, and edges attached to them (agent, manual and
    pending alike), "Disconnect and remove all Jira data" would delete."""
    workspace = normalise_workspace_id(workspace_id)
    with driver.session() as session:
        record = session.execute_read(
            lambda tx: tx.run(
                REMOVAL_PREVIEW, workspace_id=workspace, ref=site_url
            ).single()
        )
    return {"artifacts": int(record["artifacts"]), "edges": int(record["edges"])}
