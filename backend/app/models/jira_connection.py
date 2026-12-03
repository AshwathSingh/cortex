"""T-1.2: a workspace's Jira Cloud connection.

Own table rather than ``source_credentials``: Jira needs a site, an email, the
chosen projects and a sync cursor, and that table holds one opaque token. One
row per workspace; disconnecting clears the token but keeps the row, so
reconnecting the same site later re-links to the artifacts already ingested.
"""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.types import EncryptedString

# ``status`` is one of: connected, syncing, auth_error, rate_limited, error,
# disconnected (``syncing`` is reserved; the sync lease already shows it).


class JiraConnection(Base):
    """Must never be serialised into a response (it holds an API token)."""

    __tablename__ = "jira_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", name="uq_jira_connection_workspace"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    site_url: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    #: NULL once disconnected.
    encrypted_api_token: Mapped[str | None] = mapped_column(EncryptedString)
    selected_project_keys: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="connected")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Last fully-successful sync start; only advanced after a complete sync.
    last_sync_cursor: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        # The default repr would include the decrypted token.
        return f"JiraConnection(workspace_id={self.workspace_id!r}, site_url={self.site_url!r})"
