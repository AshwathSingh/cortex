"""T-1.2: connect, inspect and disconnect a workspace's Jira Cloud site.

    PUT    /api/workspaces/{id}/jira   {site_url, email, api_token}
    GET    /api/workspaces/{id}/jira
    DELETE /api/workspaces/{id}/jira   (disconnect, keep ingested data)

Connecting needs ``sources.write``; any member may read the status. The token is
validated against Jira before it is stored, and is never returned.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from neo4j import Driver
from neo4j.exceptions import DriverError, Neo4jError
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.api.rate_limit import RateLimiter
from app.config import settings
from app.db.neo4j_driver import get_driver
from app.jira.client import PROJECT_KEY, JiraClient, normalize_site_url
from app.jira.graph import removal_preview
from app.models import JiraConnection
from app.permissions import Permission
from app.services.jira_connections import (
    JiraNotConnected,
    disconnect_jira_keep_data,
    get_jira_connection,
    save_jira_connection,
    usable_jira_connection,
)
from app.sources.base import (
    InvalidSourceRef,
    SourceAPIError,
    SourceRateLimited,
    SourceUnauthorized,
)

router = APIRouter(tags=["jira"])

# Each connect attempt makes an outbound request, so bound how fast one client
# can use the server to probe sites.
connect_limiter = RateLimiter(settings.oauth_rate_limit_per_minute)

MASKED_TOKEN = "••••"


class JiraConnectRequest(BaseModel):
    site_url: str = Field(max_length=255)
    email: str = Field(min_length=3, max_length=320)
    api_token: str = Field(min_length=1, max_length=2048)


class JiraConnectionResponse(BaseModel):
    site_url: str
    email: str
    #: Always a mask while connected; the real token is never sent back.
    api_token: str | None
    status: str
    selected_project_keys: list[str]
    last_synced_at: datetime | None
    workspace_id: uuid.UUID


def get_neo4j() -> Driver:
    return get_driver()


def get_jira_client_builder():
    """Injectable so tests can supply a client with a mock transport."""
    return JiraClient


def _response(row: JiraConnection) -> JiraConnectionResponse:
    return JiraConnectionResponse(
        site_url=row.site_url,
        email=row.email,
        api_token=MASKED_TOKEN if row.encrypted_api_token else None,
        status=row.status,
        selected_project_keys=list(row.selected_project_keys or []),
        last_synced_at=row.last_synced_at,
        workspace_id=row.workspace_id,
    )


@router.put(
    "/api/workspaces/{workspace_id}/jira",
    response_model=JiraConnectionResponse,
    dependencies=[Depends(connect_limiter)],
)
def connect_jira(
    workspace_id: uuid.UUID,
    body: JiraConnectRequest,
    user: CurrentUser,
    session: DbSession,
    build_client=Depends(get_jira_client_builder),
) -> JiraConnectionResponse:
    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    if settings.token_encryption_key is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Jira is not configured on this server. Ask the person who manages Cortex to enable it.",
        )
    try:
        site_url = normalize_site_url(body.site_url)
    except InvalidSourceRef as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error))

    email = body.email.strip()
    client = build_client(site_url, email, body.api_token)
    try:
        client.validate()
    except SourceUnauthorized as error:
        # 400, not 401: the *session* is fine and the web client signs the user out on a 401.
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error))
    except SourceRateLimited as error:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Jira is rate limiting requests. Try again shortly.",
            headers={"Retry-After": str(int(error.wait_seconds))},
        )
    except SourceAPIError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error))
    finally:
        client.close()

    row = save_jira_connection(
        session,
        workspace_id=workspace_id,
        site_url=site_url,
        email=email,
        api_token=body.api_token,
        user_id=user.id,
    )
    session.commit()
    return _response(row)


@router.get(
    "/api/workspaces/{workspace_id}/jira",
    response_model=JiraConnectionResponse | None,
)
def read_jira(
    workspace_id: uuid.UUID, user: CurrentUser, session: DbSession
) -> JiraConnectionResponse | None:
    load_workspace_for_user(session, user, workspace_id)
    row = get_jira_connection(session, workspace_id)
    return _response(row) if row else None


@router.get("/api/workspaces/{workspace_id}/jira/removal-preview")
def jira_removal_preview(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    driver: Driver = Depends(get_neo4j),
) -> dict[str, int]:
    """What "Disconnect and remove all Jira data" would delete, for the confirmation."""
    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    row = get_jira_connection(session, workspace_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Jira is not connected")
    try:
        return removal_preview(driver, workspace_id=workspace_id, site_url=row.site_url)
    except (Neo4jError, DriverError):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Graph database unavailable")


@router.delete(
    "/api/workspaces/{workspace_id}/jira", status_code=status.HTTP_204_NO_CONTENT
)
def disconnect_jira(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    remove_data: bool = Query(default=False),
    driver: Driver = Depends(get_neo4j),
) -> None:
    """Delete the stored credential and stop syncing.

    By default ingested Jira artifacts and their edges stay in the graph.
    ``remove_data=true`` also deletes every artifact from this connection and
    every edge attached to them, through the shared source-removal path (so the
    audit log records it as ``user:<id>``). The credential is deleted and
    committed first: if the removal is interrupted the user is still
    disconnected, and the Sources page's Remove button finishes it (the removal
    is journalled and resumable).
    """
    from app.services.source_removal import SourceChanged, remove_source

    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    row = get_jira_connection(session, workspace_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Jira is not connected")
    was_connected = disconnect_jira_keep_data(session, workspace_id)
    if not remove_data:
        if not was_connected:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Jira is not connected")
        session.commit()
        return
    # A fresh connection must re-import everything it removed.
    row.last_sync_cursor = None
    row.last_synced_at = None
    session.commit()
    try:
        remove_source(
            session, driver, workspace_id, "jira", row.site_url, actor=f"user:{user.id}"
        )
    except SourceChanged as error:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(error))
    except (Neo4jError, DriverError, SQLAlchemyError):
        session.rollback()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Removal could not finish. Retry to complete cleanup safely.",
        )


class JiraProject(BaseModel):
    key: str
    name: str


class SelectProjectsRequest(BaseModel):
    project_keys: list[str] = Field(min_length=1, max_length=100)


def open_jira_client(
    session: Session, workspace_id: uuid.UUID, build_client
) -> tuple[JiraClient, JiraConnection]:
    """A client for the workspace's connection. The caller closes it."""
    try:
        row = usable_jira_connection(session, workspace_id)
    except JiraNotConnected:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Jira is not connected. Connect it first."
        )
    return build_client(row.site_url, row.email, row.encrypted_api_token), row


def _jira_http_error(error: Exception) -> HTTPException:
    if isinstance(error, SourceUnauthorized):
        return HTTPException(status.HTTP_502_BAD_GATEWAY, str(error))
    if isinstance(error, SourceRateLimited):
        return HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Jira is rate limiting requests. Try again shortly.",
            headers={"Retry-After": str(int(error.wait_seconds))},
        )
    return HTTPException(status.HTTP_502_BAD_GATEWAY, str(error))


@router.get(
    "/api/workspaces/{workspace_id}/jira/projects",
    response_model=list[JiraProject],
)
def list_jira_projects(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: DbSession,
    build_client=Depends(get_jira_client_builder),
) -> list[JiraProject]:
    """Projects the connected token can browse, for the picker. Calls Jira, so it
    needs ``sources.write`` like every other action that spends the token."""
    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    client, _ = open_jira_client(session, workspace_id, build_client)
    try:
        return [JiraProject(**p) for p in client.list_projects()]
    except (SourceUnauthorized, SourceRateLimited, SourceAPIError) as error:
        raise _jira_http_error(error)
    finally:
        client.close()


@router.put(
    "/api/workspaces/{workspace_id}/jira/projects",
    response_model=JiraConnectionResponse,
)
def select_jira_projects(
    workspace_id: uuid.UUID,
    body: SelectProjectsRequest,
    user: CurrentUser,
    session: DbSession,
    build_client=Depends(get_jira_client_builder),
) -> JiraConnectionResponse:
    """Choose which projects are imported. Each key must be one the token can
    actually see, which also keeps arbitrary text out of the JQL."""
    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    client, row = open_jira_client(session, workspace_id, build_client)
    try:
        known = {p["key"] for p in client.list_projects()}
    except (SourceUnauthorized, SourceRateLimited, SourceAPIError) as error:
        raise _jira_http_error(error)
    finally:
        client.close()
    keys = list(dict.fromkeys(body.project_keys))
    unknown = [k for k in keys if not PROJECT_KEY.fullmatch(k) or k not in known]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unknown Jira project: {', '.join(unknown[:5])}",
        )
    if set(keys) != set(row.selected_project_keys or []):
        # A cursor from the old selection would skip the new project's history.
        row.last_sync_cursor = None
    row.selected_project_keys = keys
    session.commit()
    return _response(row)
