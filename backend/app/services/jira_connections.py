"""T-1.2: storing a workspace's Jira connection. Callers commit."""

import uuid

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
