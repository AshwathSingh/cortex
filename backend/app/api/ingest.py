"""T-7.5 / T-8.1: the endpoints that trigger ingestion, one per provider.

    POST /api/ingest/github   {"repo_url": ..., "workspace_id": ...}
    POST /api/ingest/slack    {"channel_ids": [...], "workspace_id": ...}
    POST /api/ingest/discord  {"channel_ids": [...], "workspace_id": ...}

Each handler does three provider-specific things -- build the adapter, name the
source, shape the response -- and delegates the rest to
``app.sources.pipeline.run_ingestion``, which owns the order the sync record
(US-10) has to be written in. Mapping a provider failure onto an HTTP status is
the only part of that still here, because HTTP is this layer's concern and
nothing below it should know a status code.

The caller's role must carry ``sources.write``; ingestion writes nodes, so a
VIEWER (or any custom role without it) may not trigger it. That check runs
before any network or database call, so an unauthorised caller cannot use these
endpoints to reach a provider or spend the server's rate limit. The source
reference is validated next, and payloads are validated before the write
transaction, so a failed request creates no nodes.

A reference that does not parse is a 422 and records nothing: no real source was
identified, so there is nothing to record. Every failure after that point is
recorded against the source before the error leaves the handler.
"""

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from neo4j import Driver
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.api.jira import get_jira_client_builder, open_jira_client
from app.api.sources import ChatKind, get_chat_client_builder, require_connection
from app.config import settings
from app.db.neo4j_driver import get_driver
from app.github.client import GitHubClient
from app.models import User
from app.permissions import Permission
from app.services.data_sources import SyncInProgress
from app.services.source_removal import SourceChanged
from app.sources.base import (
    InvalidSourceRef,
    SourceAdapter,
    SourceAPIError,
    SourceError,
    SourceNotFound,
    SourceRateLimited,
    SourceUnauthorized,
)
from app.sources.discord import DiscordAdapter
from app.sources.github import GitHubAdapter
from app.services.jira_connections import (
    build_jira_adapter,
    finish_jira_sync,
    set_jira_status,
    status_for_error,
)
from app.sources.pipeline import (
    GraphUnavailable,
    IngestionOutcome,
    WorkspaceGone,
    run_ingestion,
)
from app.sources.slack import SlackAdapter

router = APIRouter(prefix="/api/ingest", tags=["ingest"])

# Ordered: the first match wins, so a subclass must precede its base. GitHub's
# RateLimitExceeded is both a SourceRateLimited and a SourceAPIError, which is
# why rate limiting is tested before the generic API failure.
ERROR_STATUS: tuple[tuple[type[SourceError], int], ...] = (
    (SourceNotFound, 404),
    (SourceRateLimited, 429),
    # 401, not 403: the stored credential is dead, which is a different thing
    # from the caller lacking ``sources.write`` -- that is what 403 means here.
    (SourceUnauthorized, 401),
    (GraphUnavailable, 503),
    (SourceAPIError, 502),
)


class IngestRequest(BaseModel):
    repo_url: str
    # Typed as UUID so a missing, null or malformed workspace is a 422 before any
    # work starts. The mapper re-checks it, for callers that bypass the API.
    workspace_id: uuid.UUID


class ChatIngestRequest(BaseModel):
    """A chat ingestion names the channels to read rather than the whole team.

    A Slack workspace can hold hundreds of channels, most of them irrelevant to
    one project, and US-08's acceptance criteria are explicit that the member
    selects them. The cap is a guard on one synchronous request, not a product
    limit.
    """

    workspace_id: uuid.UUID
    channel_ids: list[str] = Field(min_length=1, max_length=50)


class IngestResponse(BaseModel):
    repo: str
    pull_requests: int
    issues: int


class ChatIngestResponse(BaseModel):
    source: str
    channels: int
    messages: int


def get_github_client() -> Iterator[GitHubClient]:
    client = GitHubClient(token=settings.github_token)
    try:
        yield client
    finally:
        client.close()


def get_neo4j() -> Driver:
    return get_driver()


def _http_error(adapter: SourceAdapter, error: SourceError) -> HTTPException:
    """The status and wording for a provider failure the pipeline re-raised."""
    detail = adapter.describe(error)
    headers = (
        {"Retry-After": str(int(error.wait_seconds))}
        if isinstance(error, SourceRateLimited)
        else None
    )
    for error_type, status_code in ERROR_STATUS:
        if isinstance(error, error_type):
            return HTTPException(
                status_code=status_code, detail=detail, headers=headers
            )
    # Unreachable while every SourceError subclasses one of the five above; a
    # new one defaults to "the provider misbehaved" rather than a 500.
    return HTTPException(status_code=502, detail=detail)


def _ingest(
    adapter: SourceAdapter,
    driver: Driver,
    session: Session,
    *,
    workspace_id: uuid.UUID,
    external_ref: str,
    user: User,
) -> IngestionOutcome:
    """Run the pipeline and translate its failures into HTTP."""
    try:
        return run_ingestion(
            adapter,
            driver,
            session,
            workspace_id=workspace_id,
            external_ref=external_ref,
            user_id=user.id,
        )
    except SourceChanged as error:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(error))
    except SyncInProgress:
        # Server-arbitrated: two ingestions of one source would race to write
        # its final status, and the second would re-spend the provider rate
        # limit the first is already using.
        raise HTTPException(
            status_code=409,
            detail=f"An ingestion of {external_ref} is already running",
        )
    except WorkspaceGone:
        # US-05: deleted mid-ingestion. Nothing was written and nothing was
        # recorded, because the source row went with the workspace.
        raise _workspace_gone()
    except SourceError as error:
        raise _http_error(adapter, error)
    finally:
        adapter.close()


def _workspace_gone() -> HTTPException:
    return HTTPException(
        status_code=409, detail="This workspace is being deleted; nothing was written"
    )


@router.post("/github", response_model=IngestResponse)
def ingest_github(
    body: IngestRequest,
    user: CurrentUser,
    session: DbSession,
    client: GitHubClient = Depends(get_github_client),
    driver: Driver = Depends(get_neo4j),
) -> IngestResponse:
    load_workspace_for_user(
        session, user, body.workspace_id, permission=Permission.SOURCES_WRITE
    )

    try:
        adapter = GitHubAdapter(client, body.repo_url)
    except InvalidSourceRef as e:
        raise HTTPException(status_code=422, detail=str(e))

    outcome = _ingest(
        adapter,
        driver,
        session,
        workspace_id=body.workspace_id,
        external_ref=adapter.external_ref,
        user=user,
    )
    return IngestResponse(
        repo=outcome.display_ref,
        pull_requests=outcome.counts.get("pull_requests", 0),
        issues=outcome.counts.get("issues", 0),
    )


def _chat_ingest(
    kind: ChatKind,
    body: ChatIngestRequest,
    user,
    session: Session,
    driver: Driver,
    client_builder,
) -> ChatIngestResponse:
    """T-8.3 / T-8.4: both chat providers, which differ only in their adapter."""
    load_workspace_for_user(
        session, user, body.workspace_id, permission=Permission.SOURCES_WRITE
    )
    credential = require_connection(session, body.workspace_id, kind)
    client = client_builder(kind, credential.token)

    if kind == "slack":
        adapter: SourceAdapter = SlackAdapter(
            client,
            team_id=credential.external_ref,
            team_name=credential.display_name,
            channel_ids=body.channel_ids,
        )
    else:
        adapter = DiscordAdapter(
            client,
            guild_id=credential.external_ref,
            guild_name=credential.display_name,
            channel_ids=body.channel_ids,
        )

    outcome = _ingest(
        adapter,
        driver,
        session,
        workspace_id=body.workspace_id,
        external_ref=credential.external_ref,
        user=user,
    )
    return ChatIngestResponse(
        source=outcome.display_ref,
        channels=outcome.counts.get("channels", 0),
        messages=outcome.counts.get("messages", 0),
    )


@router.post("/slack", response_model=ChatIngestResponse)
def ingest_slack(
    body: ChatIngestRequest,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
    client_builder=Depends(get_chat_client_builder),
) -> ChatIngestResponse:
    return _chat_ingest("slack", body, user, session, driver, client_builder)


@router.post("/discord", response_model=ChatIngestResponse)
def ingest_discord(
    body: ChatIngestRequest,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
    client_builder=Depends(get_chat_client_builder),
) -> ChatIngestResponse:
    return _chat_ingest("discord", body, user, session, driver, client_builder)


class JiraIngestRequest(BaseModel):
    workspace_id: uuid.UUID
    #: Re-read every issue instead of only those updated since the last sync.
    full: bool = False


class JiraIngestResponse(BaseModel):
    site: str
    issues: int


@router.post("/jira", response_model=JiraIngestResponse)
def ingest_jira(
    body: JiraIngestRequest,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
    build_client=Depends(get_jira_client_builder),
) -> JiraIngestResponse:
    """Initial import of the selected projects' issues (US-13)."""
    load_workspace_for_user(
        session, user, body.workspace_id, permission=Permission.SOURCES_WRITE
    )
    client, connection = open_jira_client(session, body.workspace_id, build_client)
    try:
        adapter = build_jira_adapter(connection, client, full=body.full)
    except InvalidSourceRef as e:
        client.close()
        raise HTTPException(status_code=422, detail=str(e))

    project_keys = list(connection.selected_project_keys or [])
    started = datetime.now(timezone.utc)
    try:
        outcome = _ingest(
            adapter,
            driver,
            session,
            workspace_id=body.workspace_id,
            external_ref=adapter.external_ref,
            user=user,
        )
    except HTTPException as error:
        # The caller's own session was already accepted above, so a 401 here is
        # Jira rejecting the stored token. Sent as 401 the web client would sign
        # the user out, so it goes out as a bad gateway with the same wording.
        # `_ingest` raises this HTTPException from inside `except SourceError`,
        # so Python's implicit chaining leaves the original error on
        # `__context__`; reuse the same status mapping the scheduler uses
        # instead of re-deriving it from the already-collapsed HTTP code.
        cause = error.__context__
        if isinstance(cause, SourceError):
            set_jira_status(session, body.workspace_id, status_for_error(cause))
        if error.status_code == 401:
            raise HTTPException(status_code=502, detail=error.detail)
        raise
    # Only reached on success (failures raise above), so the cursor never moves
    # past data that was not imported.
    finish_jira_sync(session, connection, started, project_keys)
    return JiraIngestResponse(
        site=outcome.display_ref, issues=outcome.counts.get("issues", 0)
    )
