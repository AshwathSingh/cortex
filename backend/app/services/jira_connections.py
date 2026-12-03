"""T-1.2: storing a workspace's Jira connection. Callers commit."""

import uuid

from cryptography.fernet import InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JiraConnection


def get_jira_connection(session: Session, workspace_id: uuid.UUID) -> JiraConnection | None:
    return session.scalar(
        select(JiraConnection).where(JiraConnection.workspace_id == workspace_id)
    )


def save_jira_connection(
    session: Session,
    *,
    workspace_id: uuid.UUID,
    site_url: str,
    email: str,
    api_token: str,
    user_id: uuid.UUID | None,
) -> JiraConnection:
    """Create or replace this workspace's connection.

    Reconnecting the *same* site keeps the chosen projects and the sync cursor, so
    the next sync resumes and re-links to artifacts already ingested (they are
    keyed by issue id). A different site starts clean: its issue ids mean nothing
    against the old site's artifacts.
    """
    row = get_jira_connection(session, workspace_id)
    if row is None:
        row = JiraConnection(workspace_id=workspace_id, created_by=user_id)
        session.add(row)
    elif row.site_url != site_url:
        row.selected_project_keys = []
        row.last_sync_cursor = None
        row.last_synced_at = None
    row.site_url = site_url
    row.email = email
    row.encrypted_api_token = api_token
    row.status = "connected"
    return row


def disconnect_jira_keep_data(session: Session, workspace_id: uuid.UUID) -> bool:
    """Delete the credential and stop syncing; ingested artifacts stay. True if
    there was an active connection."""
    row = get_jira_connection(session, workspace_id)
    if row is None or row.status == "disconnected":
        return False
    row.encrypted_api_token = None
    row.status = "disconnected"
    return True


class JiraNotConnected(Exception):
    """No usable credential: never connected, disconnected, or encrypted under a
    key that is no longer configured. Reconnecting is the only fix."""


def usable_jira_connection(session: Session, workspace_id: uuid.UUID) -> JiraConnection:
    """The workspace's connection with a token ready to use, or ``JiraNotConnected``."""
    try:
        row = get_jira_connection(session, workspace_id)
        if row is None or row.status == "disconnected" or not row.encrypted_api_token:
            raise JiraNotConnected()
    except InvalidToken:
        session.rollback()
        raise JiraNotConnected() from None
    return row


def build_jira_adapter(row: JiraConnection, client, *, full: bool = False):
    """The adapter for one sync: incremental from the cursor, or a full import
    when there is no cursor yet or ``full`` is set. Raises ``InvalidSourceRef``
    if no project is selected."""
    from app.sources.jira import JiraAdapter

    return JiraAdapter(
        client,
        connection_id=row.id,
        project_keys=list(row.selected_project_keys or []),
        since=None if full else row.last_sync_cursor,
    )


def finish_jira_sync(
    session: Session, row: JiraConnection, started, project_keys: list[str]
) -> None:
    """Advance the cursor to when this sync *began*. Called only after the whole
    sync succeeded, so a failed or partial run leaves it where it was and the
    next one re-reads everything it missed.

    ``project_keys`` is the selection this sync actually ran against (captured
    before the fetch started). If the user changed the selection while it was
    in flight, ``select_jira_projects`` already reset the cursor so the next
    sync re-imports the new project's history from scratch -- this must not
    overwrite that reset with a cursor from a run that only covers the old
    selection, or the new project's older issues would never be imported.
    """
    from datetime import datetime, timezone

    # The row was loaded before the sync began; the user may have disconnected
    # (or removed the data, or changed the project selection) since, and that
    # must win.
    session.refresh(row)
    if row.status == "disconnected":
        session.commit()
        return
    if set(row.selected_project_keys or []) != set(project_keys):
        session.commit()
        return
    row.last_synced_at = datetime.now(timezone.utc)
    row.last_sync_cursor = started
    row.status = "connected"
    session.commit()


def set_jira_status(session: Session, workspace_id: uuid.UUID, status: str) -> None:
    """Record why syncing stopped or resumed (``auth_error`` pauses the schedule).
    A disconnected connection stays disconnected."""
    row = get_jira_connection(session, workspace_id)
    if row is not None and row.status != "disconnected" and row.status != status:
        row.status = status
        session.commit()


def status_for_error(error: BaseException) -> str:
    from app.sources.base import SourceRateLimited, SourceUnauthorized

    if isinstance(error, SourceUnauthorized):
        return "auth_error"
    if isinstance(error, SourceRateLimited):
        return "rate_limited"
    return "error"
