"""T-14.1: the Graph Explorer's bulk read.

    GET /api/workspaces/{workspace_id}/graph

Returns every node and edge in one workspace, for the canvas to lay out. Any
role may read -- a VIEWER is meant to see the graph; only writes need
OWNER/EDITOR. A caller with no role gets the same 403 as a workspace that does
not exist, matching `GET /api/workspaces/{id}`.

Authorisation runs before the graph read, so an unauthorised caller never reaches
Neo4j.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.db.neo4j_driver import get_driver
from app.graph.queries import (
    DEFAULT_EDGE_LIMIT,
    DEFAULT_NODE_LIMIT,
    GRAPH_LABELS,
    coerce_node_id,
    fetch_edge_details,
    fetch_graph,
    fetch_node_details,
    fetch_source_summaries,
    mutate_graph_edge,
)
from app.graph.timeline import list_events as list_graph_timeline_events
from app.graph.timeline import read_event_state as read_graph_timeline_state
from app.models import SyncStatus, SourceRemoval
from sqlalchemy import select
from app.permissions import Permission
from app.services.chat_credentials import list_chat_connections
from app.services.data_sources import build_source_inventory, list_synced_sources

router = APIRouter(prefix="/api/workspaces", tags=["graph"])


class GraphNode(BaseModel):
    key: str  # "PullRequest:42" -- a GitHub id alone is not unique across labels
    id: int | str | None = None
    type: str
    title: str
    url: str | None = None
    state: str | None = None
    repo: str | None = None
    number: int | None = None


class GraphEdge(BaseModel):
    source: str
    target: str
    type: str
    #: US-23: "agent" | "manual" | null (structural edges such as AUTHORED).
    origin: str | None = None
    relationship_type: str | None = None
    confidence: float | None = None
    created_at: str | None = None


class GraphResponse(BaseModel):
    workspace_id: uuid.UUID
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool


class GraphTimelineEvent(BaseModel):
    event_id: str
    occurred_at: str
    actor: str
    action: str
    summary: str


class GraphTimelineResponse(BaseModel):
    workspace_id: uuid.UUID
    events: list[GraphTimelineEvent]


class GraphNodeUpdate(BaseModel):
    before: GraphNode
    after: GraphNode


class GraphEdgeUpdate(BaseModel):
    before: GraphEdge
    after: GraphEdge


class GraphNodeChanges(BaseModel):
    added: list[GraphNode]
    removed: list[GraphNode]
    updated: list[GraphNodeUpdate]


class GraphEdgeChanges(BaseModel):
    added: list[GraphEdge]
    removed: list[GraphEdge]
    updated: list[GraphEdgeUpdate]


class GraphTimelineDiff(BaseModel):
    nodes: GraphNodeChanges
    edges: GraphEdgeChanges


class GraphTimelineState(BaseModel):
    event: GraphTimelineEvent
    graph: GraphResponse
    diff: GraphTimelineDiff


class SourceSummary(BaseModel):
    """One connected source: sync state from Postgres, counts from Neo4j.

    ``repo`` is the source's ``external_ref`` -- ``owner/name`` for GitHub, the
    filename for an uploaded document, the Slack team id or Discord guild id for
    a chat source. The field name predates all three and the Sources page builds
    on it, so it stays. Which counts are meaningful depends on ``kind``: every
    other count is zero.
    """

    repo: str
    kind: str
    status: SyncStatus
    pull_requests: int
    issues: int
    total_items: int
    sections: int = 0
    channels: int = 0
    messages: int = 0
    #: What to call the source on screen when its reference is not its name:
    #: the filename for an upload, the team or server name for a chat source.
    display_name: str | None = None
    last_attempted_at: datetime | None = None
    last_synced_at: datetime | None = None
    last_error: str | None = None
    #: T-12.1: the failure category behind ``last_error``, or null when the
    #: source is not failing. ``app.services.source_failures.FailureCategory``.
    last_error_code: str | None = None
    last_synced_by: uuid.UUID | None = None
    last_synced_by_name: str | None = None


class GraphOrigin(BaseModel):
    key: str
    type: str
    title: str
    url: str
    relationship: str | None = None
    direction: Literal["incoming", "outgoing"] | None = None


class GraphNodeDetails(BaseModel):
    key: str
    id: int | str | None = None
    type: str
    title: str
    content: str | None = None
    attributes: dict[str, Any]
    origins: list[GraphOrigin]


class GraphEndpointDetails(GraphNodeDetails):
    pass


class GraphEdgeDetails(BaseModel):
    key: str
    type: str
    title: str
    content: str
    source: GraphEndpointDetails
    target: GraphEndpointDetails
    attributes: dict[str, Any]
    origins: list[GraphOrigin]


class GraphEdgeMutation(BaseModel):
    source_key: str
    target_key: str
    edge_type: str = Field(default="MANUAL_RELATIONSHIP", min_length=1, max_length=100)
    relationship_type: str = Field(default="RELATED_TO", min_length=1, max_length=100)
    rationale: str = Field(default="", max_length=2000)


def get_neo4j() -> Driver:
    """Injectable so tests can supply a fake driver (same shape as app.api.ingest)."""
    return get_driver()


@router.get("/{workspace_id}/sources", response_model=list[SourceSummary])
def read_workspace_sources(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> list[SourceSummary]:
    """T-10.1: the workspace's sources, with sync status and timestamps.

    ``data_sources`` is the authoritative list -- a repository whose ingestion
    failed has no graph nodes and must still appear, with zero items, so the UI
    can flag it. Neo4j supplies the counts.

    A Neo4j outage is still a 503 rather than a degraded list: the counts would
    read as zero, which is exactly how a failed ingestion looks, and quietly
    showing that is worse than an error the page already offers a retry for.

    Chat sources carry a display name (US-08 AC3): their ``external_ref`` is a
    Slack team id or Discord guild id, and the graph does not hold the team's
    name, so it is read from the connection that was authorised.
    """
    load_workspace_for_user(session, user, workspace_id)

    try:
        summaries = fetch_source_summaries(driver, workspace_id)
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")

    display_names = {
        row.external_ref: row.display_name
        for row in list_chat_connections(session, workspace_id).values()
    }

    inventory = [
        SourceSummary(
            repo=item.repo,
            kind=item.kind,
            status=item.status,
            pull_requests=item.pull_requests,
            issues=item.issues,
            total_items=item.total_items,
            sections=item.sections,
            channels=item.channels,
            messages=item.messages,
            display_name=item.display_name,
            last_attempted_at=item.last_attempted_at,
            last_synced_at=item.last_synced_at,
            last_error=item.last_error,
            last_error_code=item.last_error_code,
            last_synced_by=item.last_synced_by,
            last_synced_by_name=item.last_synced_by_name,
        )
        for item in build_source_inventory(
            list_synced_sources(session, workspace_id), summaries, display_names
        )
    ]

    from app.services.source_removal import canonical_ref

    for removal in session.scalars(
        select(SourceRemoval).where(
            SourceRemoval.workspace_id == workspace_id, SourceRemoval.pending.is_(True)
        )
    ):
        if removal.channel_id is not None:
            # Only that channel is pending, not the whole Slack/Discord source.
            # Preserve a legacy parent row solely so its channel retry is reachable.
            if not any(
                item.kind == removal.kind and item.repo == removal.external_ref
                for item in inventory
            ):
                inventory.append(
                    SourceSummary(
                        repo=removal.external_ref,
                        kind=removal.kind,
                        status=SyncStatus.SUCCESS,
                        pull_requests=0,
                        issues=0,
                        total_items=0,
                    )
                )
            continue
        existing = next(
            (
                item
                for item in inventory
                if item.kind == removal.kind
                and canonical_ref(item.kind, item.repo) == removal.external_ref
            ),
            None,
        )
        if existing:
            existing.status = SyncStatus.FAILED
            existing.last_error = "Removal incomplete. Retry removal to finish cleanup."
        else:
            inventory.append(
                SourceSummary(
                    repo=removal.external_ref,
                    kind=removal.kind,
                    status=SyncStatus.FAILED,
                    pull_requests=0,
                    issues=0,
                    total_items=0,
                    last_error="Removal incomplete. Retry removal to finish cleanup.",
                )
            )
    return inventory


@router.get("/{workspace_id}/graph", response_model=GraphResponse)
def read_workspace_graph(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    node_limit: int = Query(DEFAULT_NODE_LIMIT, ge=1, le=10_000),
    edge_limit: int = Query(DEFAULT_EDGE_LIMIT, ge=1, le=30_000),
    types: list[str] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    driver: Driver = Depends(get_neo4j),
) -> GraphResponse:
    load_workspace_for_user(session, user, workspace_id)

    selected_types = [node_type for node_type in (types or []) if node_type]
    if types is not None and any(node_type not in GRAPH_LABELS for node_type in selected_types):
        raise HTTPException(status_code=422, detail="Invalid graph node type")

    try:
        payload = fetch_graph(
            driver,
            workspace_id,
            node_limit=node_limit,
            edge_limit=edge_limit,
            node_types=selected_types if types is not None else None,
            search_query=q,
        )
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")

    return GraphResponse(
        workspace_id=payload.workspace_id,
        nodes=[GraphNode(**node) for node in payload.nodes],
        edges=[GraphEdge(**edge) for edge in payload.edges],
        truncated=payload.truncated,
    )


@router.get("/{workspace_id}/graph/timeline", response_model=GraphTimelineResponse)
def read_graph_timeline(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> GraphTimelineResponse:
    """List workspace graph changes in chronological order."""
    load_workspace_for_user(session, user, workspace_id)
    try:
        events = list_graph_timeline_events(driver, str(workspace_id))
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph history unavailable")
    return GraphTimelineResponse(workspace_id=workspace_id, events=events)


@router.get(
    "/{workspace_id}/graph/timeline/{event_id}", response_model=GraphTimelineState
)
def read_graph_timeline_state_endpoint(
    workspace_id: uuid.UUID,
    event_id: str,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> GraphTimelineState:
    """Return one exact post-mutation snapshot and its diff from the prior event."""
    load_workspace_for_user(session, user, workspace_id)
    try:
        state = read_graph_timeline_state(driver, str(workspace_id), event_id)
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph history unavailable")
    if state is None:
        raise HTTPException(status_code=404, detail="Graph history event not found")
    return GraphTimelineState(**state)


@router.get(
    # ``:path`` because an uploaded-document or chat node id contains slashes
    # (``upload/4f1c…/3``, ``slack/C0ABC/1730000000.123456``); without it the id
    # would be split across path segments and never match a route.
    "/{workspace_id}/graph/nodes/{node_type}/{node_id:path}",
    response_model=GraphNodeDetails,
)
def read_graph_node_details(
    workspace_id: uuid.UUID,
    node_type: Literal[
        "Author",
        "PullRequest",
        "Issue",
        "Document",
        "DocumentSection",
        "Channel",
        "Message",
        "JiraIssue",
    ],
    node_id: str,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> GraphNodeDetails:
    load_workspace_for_user(session, user, workspace_id)
    if not node_id:
        raise HTTPException(status_code=404, detail="Graph node not found")
    try:
        payload = fetch_node_details(
            driver, workspace_id, node_type, coerce_node_id(node_id)
        )
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")
    if payload is None:
        raise HTTPException(status_code=404, detail="Graph node not found")
    return GraphNodeDetails(**payload)


@router.get("/{workspace_id}/graph/edges", response_model=GraphEdgeDetails)
def read_graph_edge_details(
    workspace_id: uuid.UUID,
    source_key: str,
    target_key: str,
    edge_type: str,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> GraphEdgeDetails:
    load_workspace_for_user(session, user, workspace_id)
    try:
        payload = fetch_edge_details(
            driver, workspace_id, source_key, target_key, edge_type
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid graph node key")
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")
    if payload is None:
        raise HTTPException(status_code=404, detail="Graph edge not found")
    return GraphEdgeDetails(**payload)


@router.delete("/{workspace_id}/graph/edges")
def delete_graph_edge(
    workspace_id: uuid.UUID,
    body: GraphEdgeMutation,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> dict[str, bool]:
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    try:
        _guard_graph_target(session, workspace_id, body.source_key, driver)
        _guard_graph_target(session, workspace_id, body.target_key, driver)
        deleted = mutate_graph_edge(driver, workspace_id, body.source_key, body.target_key,
                                    body.edge_type, delete=True, created_by=str(user.id))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid graph node key")
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")
    if not deleted:
        raise HTTPException(status_code=404, detail="Graph edge not found")
    return {"deleted": True}


@router.post("/{workspace_id}/graph/edges", response_model=GraphEdge)
def create_graph_edge(
    workspace_id: uuid.UUID,
    body: GraphEdgeMutation,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> GraphEdge:
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    try:
        _guard_graph_target(session, workspace_id, body.source_key, driver)
        _guard_graph_target(session, workspace_id, body.target_key, driver)
        created = mutate_graph_edge(driver, workspace_id, body.source_key, body.target_key,
                                    "MANUAL_RELATIONSHIP", delete=False,
                                    relationship_type=body.relationship_type,
                                    rationale=body.rationale, created_by=str(user.id))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid graph node key")
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")
    if not created:
        raise HTTPException(status_code=409, detail="Relationship already exists or node not found")
    return GraphEdge(source=body.source_key, target=body.target_key, type="MANUAL_RELATIONSHIP")


class SourceRemovalRequest(BaseModel):
    kind: Literal["github", "upload", "jira", "slack", "discord"]
    external_ref: str = Field(min_length=1, max_length=512)
    channel_id: str | None = Field(default=None, min_length=1, max_length=512)


@router.delete("/{workspace_id}/sources", status_code=204)
def delete_workspace_source(
    workspace_id: uuid.UUID,
    body: SourceRemovalRequest,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> None:
    from sqlalchemy.exc import SQLAlchemyError
    from app.services.source_removal import SourceChanged, remove_source
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    if body.channel_id and body.kind not in ("slack", "discord"):
        raise HTTPException(status_code=422, detail="Only chat sources have channels.")
    if body.kind == "jira":
        # This generic, no-preview modal is for one-off cleanup of a *stale*
        # Jira source (e.g. leftovers from a site the workspace reconnected
        # away from). The currently-connected site's data is a destructive,
        # whole-connection removal and must go through the dedicated
        # DELETE /workspaces/{id}/jira?remove_data=true flow, which previews
        # the artifact/edge count and requires typed confirmation.
        from app.services.jira_connections import get_jira_connection

        row = get_jira_connection(session, workspace_id)
        if row is not None and row.status != "disconnected" and row.site_url == body.external_ref:
            raise HTTPException(
                status_code=409,
                detail="This is the connected Jira site. Use Disconnect in the Jira panel to remove its data.",
            )
    try:
        remove_source(session, driver, workspace_id, body.kind, body.external_ref, body.channel_id, actor=f"user:{user.id}")
    except SourceChanged as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error))
    except (Neo4jError, DriverError, SQLAlchemyError):
        session.rollback()
        raise HTTPException(status_code=503, detail="Removal could not finish. Retry to complete cleanup safely.")


@router.get("/{workspace_id}/sources/channels")
def read_indexed_channels(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    kind: Literal["slack", "discord"],
    external_ref: str = Query(min_length=1, max_length=512),
    driver: Driver = Depends(get_neo4j),
) -> list[dict]:
    from app.services.source_removal import indexed_channels
    load_workspace_for_user(session, user, workspace_id)
    try:
        return indexed_channels(session, driver, workspace_id, kind, external_ref)
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Unable to load indexed channels. Try again.")


def _guard_graph_target(session, workspace_id, key, driver):
    from app.services.source_removal import SourceChanged, guard_target
    try:
        guard_target(session, workspace_id, key, driver)
    except SourceChanged as error:
        raise HTTPException(status_code=409, detail=str(error))
