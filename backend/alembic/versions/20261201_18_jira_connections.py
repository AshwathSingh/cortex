"""Jira Cloud connections (US-13)."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261201_18"
down_revision = "20261126_17"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "jira_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("site_url", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("encrypted_api_token", sa.Text()),
        sa.Column("selected_project_keys", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True)),
        sa.Column("last_sync_cursor", sa.DateTime(timezone=True)),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("workspace_id", name="uq_jira_connection_workspace"),
    )
    op.create_index("ix_jira_connections_workspace_id", "jira_connections", ["workspace_id"])


def downgrade():
    op.drop_index("ix_jira_connections_workspace_id", table_name="jira_connections")
    op.drop_table("jira_connections")
