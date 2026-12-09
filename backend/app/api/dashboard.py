"""Workspace summary metrics for the dashboard."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.db.neo4j_driver import get_driver
from app.graph.queries import fetch_graph_counts
from app.models import DataSource, JiraConnection, SourceCredential
from app.pruning.detect import detect_flags
from app.pruning.graph import fetch_items

router = APIRouter(prefix="/api/workspaces", tags=["dashboard"])


class DashboardMetrics(BaseModel):
    workspace_id: uuid.UUID
    total_nodes: int
    total_edges: int
    active_flags: int
    connected_sources: int
    flags_truncated: bool
    generated_at: datetime


def get_neo4j() -> Driver:
    """Injectable so endpoint tests can provide a fake driver."""
    return get_driver()


def count_connected_sources(session, workspace_id: uuid.UUID) -> int:
    """Count configured source identities without exposing any credentials.

    Data-source rows represent GitHub repositories, uploads, and chat sources.
    Chat authorisations with no imported items still count as connected. Jira is
    one workspace integration even when it has imported several projects.
    """
    refs = set(
        session.execute(
            select(DataSource.kind, DataSource.external_ref).where(
                DataSource.workspace_id == workspace_id,
                DataSource.kind != "jira",
            )
        ).all()
    )
    refs.update(
        session.execute(
            select(SourceCredential.kind, SourceCredential.external_ref).where(
                SourceCredential.workspace_id == workspace_id
            )
        ).all()
    )
    jira_id = session.scalar(
        select(JiraConnection.id)
        .where(
            JiraConnection.workspace_id == workspace_id,
            JiraConnection.status != "disconnected",
            JiraConnection.encrypted_api_token.is_not(None),
        )
        .limit(1)
    )
    return len(refs) + int(jira_id is not None)


@router.get("/{workspace_id}/dashboard", response_model=DashboardMetrics)
def read_workspace_dashboard(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> DashboardMetrics:
    """Return graph totals, current rule-based flags, and configured sources."""
    load_workspace_for_user(session, user, workspace_id)

    try:
        graph_counts = fetch_graph_counts(driver, workspace_id)
        items, flags_truncated = fetch_items(driver, workspace_id)
    except (Neo4jError, DriverError):
        raise HTTPException(status_code=503, detail="Graph database unavailable")

    return DashboardMetrics(
        workspace_id=workspace_id,
        total_nodes=graph_counts["total_nodes"],
        total_edges=graph_counts["total_edges"],
        active_flags=len(detect_flags(items)),
        connected_sources=count_connected_sources(session, workspace_id),
        flags_truncated=flags_truncated,
        generated_at=datetime.now(timezone.utc),
    )
