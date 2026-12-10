"""US-28 to US-32: the Pruning Agent's findings for a workspace, and reviewing them.

    GET    /api/workspaces/{id}/flags                          any member
    POST   /api/workspaces/{id}/flags/{flag_id}/review         editors (sources.write)
    DELETE /api/workspaces/{id}/flags/{flag_id}/review         editors -- undo
    GET    /api/workspaces/{id}/flags/contradictions/status    any member
    GET    /api/workspaces/{id}/flags/contradictions/plan      editors, read-only
    POST   /api/workspaces/{id}/flags/contradictions/check     editors, explicit consent

Detection still runs on the read rather than on a schedule into a table: a stored
flag goes stale the moment the thing it describes changes, and the rules are one
linear pass over one Cypher read. What *is* stored is what people and Jev decided
about a finding -- a review (US-32) and Jev's contradiction judgements (US-30) --
and both are keyed by the flag's content-derived id, which is why that id was
made stable in the first place.

Any member may read the queue and every flag's evidence (US-28 AC3, US-32 AC3).
Resolving, dismissing and starting a paid contradiction check need
``sources.write``, the same editor permission as approving a Connection Agent
suggestion, enforced here on the server.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.config import settings
from app.db.neo4j_driver import get_driver
from app.models import ReviewDecision
from app.models.flag_review import MAX_REVIEW_REASON_LENGTH
from app.permissions import Permission
from app.pruning import contradiction_jobs
from app.pruning.contradiction_check import known_hashes, plan as check_plan
from app.pruning.detect import FlagRule, Severity
from app.pruning.graph import DEFAULT_ITEM_LIMIT
from app.services.flag_reviews import current_flags, record_review, summarise, undo_review
from app.services.flag_notifications import notify_high_flags

router = APIRouter(prefix="/api/workspaces", tags=["flags"])

FLAG_ID = Path(pattern=r"^[0-9a-f]{16}$", description="A flag's content-derived id")


class FlagEvidence(BaseModel):
    label: str
    detail: str
    #: The line this fact was measured against, when there is one (T-30.4).
    threshold: str | None = None


class FlagTargetResponse(BaseModel):
    key: str
    type: str
    title: str
    url: str | None = None
    #: False when the item has left the graph since the finding was made.
    present: bool = True


class FlagReviewResponse(BaseModel):
    decision: ReviewDecision
    reason: str | None = None
    #: None when the reviewer has since left the workspace.
    reviewed_by_name: str | None = None
    reviewed_at: datetime


class FlagResponse(BaseModel):
    #: Derived from the rule and its targets, so the same finding keeps the same
    #: id across runs even though nothing is stored.
    id: str
    rule: FlagRule
    label: str
    severity: Severity
    summary: str
    #: ``rule`` for the deterministic rules, ``jev`` for a contradiction Jev
    #: found by meaning, ``rule+jev`` when both flagged the same pair.
    source: Literal["rule", "jev", "rule+jev"] = "rule"
    targets: list[FlagTargetResponse]
    #: Exactly what caused this flag, so the reader can judge it (AC4).
    evidence: list[FlagEvidence]
    #: The standing review, or null while the flag is awaiting review.
    review: FlagReviewResponse | None = None


class FlagsResponse(BaseModel):
    workspace_id: uuid.UUID
    #: When the rules ran. They run on this request, so it is "now".
    generated_at: datetime
    flags: list[FlagResponse]
    #: The item ceiling was reached, so the rules saw a subset of the workspace.
    truncated: bool


class ReviewRequest(BaseModel):
    decision: ReviewDecision
    #: Optional, and kept only for a dismissal: it tells the next reader why.
    reason: str | None = Field(default=None, max_length=MAX_REVIEW_REASON_LENGTH)


class ContradictionStatus(BaseModel):
    #: False when no Jev key is configured on this server.
    enabled: bool
    status: str = "idle"
    run_id: str | None = None
    last_run: dict[str, Any] | None = None


class CheckRequest(BaseModel):
    revision: str = Field(min_length=64, max_length=64)


def get_neo4j() -> Driver:
    """Injectable so tests can supply a fake driver (same shape as app.api.graph)."""
    return get_driver()


def _graph_down() -> HTTPException:
    # Not an empty queue: "nothing needs review" and "we could not look" are
    # different answers, and the first one is the dangerous thing to fake.
    return HTTPException(status_code=503, detail="Graph database unavailable")


def _current(session, driver, workspace_id: uuid.UUID, item_limit: int = DEFAULT_ITEM_LIMIT):
    try:
        return current_flags(
            session,
            driver,
            workspace_id,
            item_limit=item_limit,
            threshold=settings.contradiction_confidence_threshold,
            subject_floor=settings.contradiction_subject_floor,
        )
    except (Neo4jError, DriverError):
        raise _graph_down()


@router.get("/{workspace_id}/flags", response_model=FlagsResponse)
def read_workspace_flags(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    item_limit: int = Query(DEFAULT_ITEM_LIMIT, ge=1, le=10_000),
    resend_notifications: bool = Query(False),
    driver: Driver = Depends(get_neo4j),
) -> dict[str, Any]:
    load_workspace_for_user(session, user, workspace_id)
    result = _current(session, driver, workspace_id, item_limit)
    notify_high_flags(session, workspace_id, result.flags, force=resend_notifications)
    return {
        "workspace_id": workspace_id,
        "generated_at": datetime.now(timezone.utc),
        "flags": [summarise(entry) for entry in result.flags],
        "truncated": result.truncated,
    }


# --- the contradiction check (US-30) ----------------------------------------
# Declared before the per-flag routes so the literal "contradictions" segment is
# never read as a flag id (the id pattern would reject it anyway).


def _check_enabled() -> bool:
    return settings.connection_agent_enabled and contradiction_jobs.is_configured()


@router.get(
    "/{workspace_id}/flags/contradictions/status", response_model=ContradictionStatus
)
def read_contradiction_status(
    workspace_id: uuid.UUID, user: CurrentUser, session: DbSession
) -> ContradictionStatus:
    load_workspace_for_user(session, user, workspace_id)
    state = contradiction_jobs.check_state(workspace_id)
    return ContradictionStatus(
        enabled=_check_enabled(),
        status=state["status"],
        run_id=state["run_id"],
        last_run=state["result"],
    )


def _plan(session, driver, workspace_id: uuid.UUID) -> dict[str, Any]:
    from app.pruning.artifacts import CheckedArtifactStore

    try:
        pool = CheckedArtifactStore(driver).fetch_artifacts(str(workspace_id))
    except (Neo4jError, DriverError):
        raise _graph_down()
    return check_plan(
        pool,
        known_hashes(session, workspace_id),
        contradiction_jobs.limits(),
        model=settings.jev_model,
        max_retries=settings.jev_max_retries,
    )


@router.get("/{workspace_id}/flags/contradictions/plan")
def preview_contradiction_check(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> dict[str, Any]:
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    return _plan(session, driver, workspace_id)


@router.post("/{workspace_id}/flags/contradictions/check", status_code=202)
def start_contradiction_check(
    workspace_id: uuid.UUID,
    payload: CheckRequest,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> dict[str, Any]:
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    if not _check_enabled():
        raise HTTPException(status_code=503, detail="The contradiction check is not configured")
    estimate = _plan(session, driver, workspace_id)
    if payload.revision != estimate["revision"]:
        raise HTTPException(
            status_code=409,
            detail="Sources or check settings changed. Review a fresh estimate.",
        )
    if not estimate["comparisons"]:
        return {"status": "no_changes", "run_id": None}
    try:
        run_id = contradiction_jobs.request_check(workspace_id, max_pairs=estimate["comparisons"])
    except Exception:
        raise HTTPException(status_code=503, detail="Could not start the contradiction check")
    if run_id is None:
        raise HTTPException(status_code=409, detail="A contradiction check is already running")
    return {"status": "queued", "run_id": run_id}


# --- reviewing a flag (US-32) -------------------------------------------------


@router.post("/{workspace_id}/flags/{flag_id}/review", response_model=FlagResponse)
def review_flag(
    workspace_id: uuid.UUID,
    payload: ReviewRequest,
    user: CurrentUser,
    session: DbSession,
    flag_id: str = FLAG_ID,
    driver: Driver = Depends(get_neo4j),
) -> dict[str, Any]:
    """Resolve or dismiss a flag the workspace currently holds.

    The flag is recomputed here rather than trusted from the client, because the
    review stores its fingerprint -- the facts it was reviewed against -- and
    only the server knows what those are right now.
    """
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    entry = next(
        (item for item in _current(session, driver, workspace_id).flags if item.flag.id == flag_id),
        None,
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="This flag is no longer raised")
    reason = (payload.reason or "").strip() or None
    record_review(
        session,
        workspace_id,
        entry.flag,
        decision=payload.decision,
        reason=reason,
        user_id=user.id,
    )
    refreshed = next(
        item for item in _current(session, driver, workspace_id).flags if item.flag.id == flag_id
    )
    return summarise(refreshed)


@router.delete("/{workspace_id}/flags/{flag_id}/review", status_code=204)
def undo_flag_review(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    flag_id: str = FLAG_ID,
) -> None:
    """Return a reviewed flag to the awaiting list."""
    load_workspace_for_user(session, user, workspace_id, permission=Permission.SOURCES_WRITE)
    if not undo_review(session, workspace_id, flag_id):
        raise HTTPException(status_code=404, detail="This flag has no review to undo")
