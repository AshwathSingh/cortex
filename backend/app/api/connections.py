"""US-23: Connection Agent review queue, analysis status and retry.

    GET  /api/workspaces/{id}/connections/summary               any member
    GET  /api/workspaces/{id}/connections/suggestions           any member (read-only list)
    POST /api/workspaces/{id}/connections/suggestions/{edge}/approve|reject   editors
    POST /api/workspaces/{id}/connections/retry                 editors
    GET  /api/workspaces/{id}/connections/plan                  editors, read-only
    POST /api/workspaces/{id}/connections/detect                editors, explicit consent

Approve/reject need ``sources.write`` (the same editor permission as drawing or
removing a relationship), enforced here on the server; viewers get 403.
"""

import uuid
import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field

from app.agent import events
from app.agent.store import Neo4jStore
from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.config import settings
from app.db.neo4j_driver import get_driver
from app.graph.mutations import review_agent_edge
from app.permissions import Permission

router = APIRouter(prefix="/api/workspaces", tags=["connections"])


class Endpoint(BaseModel):
    key: str
    type: str
    title: str
    url: str | None = None


class Suggestion(BaseModel):
    id: str
    relationship_type: str
    confidence: float
    evidence: str | None = None
    created_at: str | None = None
    source: Endpoint
    target: Endpoint


class ConnectionSummary(BaseModel):
    enabled: bool
    pending_review: int
    #: artifacts by analysis status: pending | running | done | failed | unanalysed
    analysis: dict[str, int]
    detection_status: str = "idle"
    run_id: str | None = None
    last_run: dict[str, Any] | None = None


def get_neo4j() -> Driver:
    return get_driver()


def _graph_down() -> HTTPException:
    return HTTPException(status_code=503, detail="Graph database unavailable")


@router.get("/{workspace_id}/connections/summary", response_model=ConnectionSummary)
def read_summary(workspace_id: uuid.UUID, user: CurrentUser, session: DbSession,
                 driver: Driver = Depends(get_neo4j)) -> ConnectionSummary:
    load_workspace_for_user(session, user, workspace_id)
    try:
        counts = Neo4jStore(driver).analysis_summary(str(workspace_id))
    except (Neo4jError, DriverError):
        raise _graph_down()
    pending = counts.pop("pending_review", 0)
    state = events.detection_state(workspace_id)
    return ConnectionSummary(enabled=settings.connection_agent_enabled,
                             pending_review=pending, analysis=counts,
                             detection_status=state["status"], run_id=state["run_id"], last_run=state["result"])


@router.get("/{workspace_id}/connections/suggestions", response_model=list[Suggestion])
def read_suggestions(workspace_id: uuid.UUID, user: CurrentUser, session: DbSession,
                     driver: Driver = Depends(get_neo4j)) -> list[dict[str, Any]]:
    load_workspace_for_user(session, user, workspace_id)
    try:
        return Neo4jStore(driver).list_suggestions(str(workspace_id))
    except (Neo4jError, DriverError):
        raise _graph_down()


def _review(workspace_id: uuid.UUID, edge_id: str, user, session, driver, *, approve: bool):
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    try:
        done = review_agent_edge(driver, str(workspace_id), edge_id=edge_id,
                                 approve=approve, user_id=str(user.id))
    except (Neo4jError, DriverError):
        raise _graph_down()
    if not done:
        raise HTTPException(status_code=404, detail="Suggestion not found or already reviewed")
    return {"status": "active" if approve else "rejected"}


@router.post("/{workspace_id}/connections/suggestions/{edge_id}/approve")
def approve_suggestion(workspace_id: uuid.UUID, edge_id: str, user: CurrentUser,
                       session: DbSession, driver: Driver = Depends(get_neo4j)):
    return _review(workspace_id, edge_id, user, session, driver, approve=True)


@router.post("/{workspace_id}/connections/suggestions/{edge_id}/reject")
def reject_suggestion(workspace_id: uuid.UUID, edge_id: str, user: CurrentUser,
                      session: DbSession, driver: Driver = Depends(get_neo4j)):
    return _review(workspace_id, edge_id, user, session, driver, approve=False)


def detection_plan(workspace_id, driver):
    from app.agent.candidates import find_candidates
    from app.agent.service import content_hash
    pool = Neo4jStore(driver).fetch_artifacts(str(workspace_id))
    todo = [item for item in pool if item.analysis_hash != content_hash(item)]
    pairs = {tuple(sorted((item.key, other.key))) for item in todo
             for other in find_candidates(item, pool, settings.connection_agent_max_candidates)}
    revision = hashlib.sha256(json.dumps([
        sorted((item.key, content_hash(item), item.analysis_hash) for item in pool),
        settings.connection_agent_max_candidates, settings.connection_agent_max_pairs_per_run,
        settings.connection_agent_confidence_threshold, settings.connection_agent_review_floor,
        settings.jev_max_retries, settings.jev_model,
    ]).encode()).hexdigest()
    comparisons = min(len(pairs), settings.connection_agent_max_pairs_per_run)
    return {"revision": revision, "artifacts": len(todo), "candidate_pairs": len(pairs),
            "comparisons": comparisons, "max_requests": comparisons * (1 + settings.jev_max_retries),
            "auto_add_above": settings.connection_agent_confidence_threshold,
            "review_floor": settings.connection_agent_review_floor,
            "run_limit": settings.connection_agent_max_pairs_per_run}


@router.get("/{workspace_id}/connections/plan")
def preview_detection(workspace_id: uuid.UUID, user: CurrentUser, session: DbSession,
                      driver: Driver = Depends(get_neo4j)):
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    try:
        return detection_plan(workspace_id, driver)
    except (Neo4jError, DriverError):
        raise _graph_down()


class DetectionRequest(BaseModel):
    revision: str = Field(min_length=64, max_length=64)


def _start_detection(workspace_id, driver, revision=None):
    if not settings.connection_agent_enabled:
        raise HTTPException(status_code=503, detail="Connection agent is not configured")
    try:
        plan = detection_plan(workspace_id, driver)
    except (Neo4jError, DriverError):
        raise _graph_down()
    if revision is not None and revision != plan["revision"]:
        raise HTTPException(status_code=409, detail="Sources or detection settings changed. Review a fresh estimate.")
    if not plan["comparisons"]:
        return {"status": "no_changes", "run_id": None}
    try:
        run_id = events.request_analysis(workspace_id, max_pairs=plan["comparisons"])
    except Exception:
        raise HTTPException(status_code=503, detail="Could not start relationship detection")
    if run_id is None:
        raise HTTPException(status_code=409, detail="Relationship detection is already running")
    return {"status": "queued", "run_id": run_id}


@router.post("/{workspace_id}/connections/detect", status_code=202)
def detect_relationships(workspace_id: uuid.UUID, payload: DetectionRequest, user: CurrentUser,
                         session: DbSession, driver: Driver = Depends(get_neo4j)):
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    return _start_detection(workspace_id, driver, payload.revision)


@router.post("/{workspace_id}/connections/retry", status_code=202)
def retry_analysis(workspace_id: uuid.UUID, user: CurrentUser, session: DbSession,
                   driver: Driver = Depends(get_neo4j)):
    """Legacy explicit retry; bounded by the same run limit, never called by sync."""
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    return _start_detection(workspace_id, driver)
