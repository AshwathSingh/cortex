"""T-1.2: connect, inspect and disconnect a workspace's Jira Cloud site.

    PUT    /api/workspaces/{id}/jira   {site_url, email, api_token}
    GET    /api/workspaces/{id}/jira
    DELETE /api/workspaces/{id}/jira   (disconnect, keep ingested data)

Connecting needs ``sources.write``; any member may read the status. The token is
validated against Jira before it is stored, and is never returned.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, DbSession, load_workspace_for_user
from app.api.rate_limit import RateLimiter
from app.config import settings
from app.jira.client import JiraClient, normalize_site_url
from app.models import JiraConnection
from app.permissions import Permission
from app.services.jira_connections import (
    disconnect_jira_keep_data,
    get_jira_connection,
    save_jira_connection,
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


@router.delete(
    "/api/workspaces/{workspace_id}/jira", status_code=status.HTTP_204_NO_CONTENT
)
def disconnect_jira(
    workspace_id: uuid.UUID, user: CurrentUser, session: DbSession
) -> None:
    """Delete the stored credential and stop syncing. Ingested Jira artifacts and
    their edges stay in the graph."""
    load_workspace_for_user(
        session, user, workspace_id, permission=Permission.SOURCES_WRITE
    )
    if not disconnect_jira_keep_data(session, workspace_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Jira is not connected")
    session.commit()
