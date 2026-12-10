"""Track high-severity contradiction emails by flag fingerprint (US-33).

Revision ID: 20261209_20
Revises: 20261209_19
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261209_20"
down_revision: str | None = "20261209_19"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "flag_email_notifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("flag_id", sa.String(length=16), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column(
            "sent_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "workspace_id", "flag_id", "fingerprint", name="uq_flag_email_fingerprint"
        ),
    )
    op.create_index(
        "ix_flag_email_notifications_workspace_id",
        "flag_email_notifications",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_flag_email_notifications_workspace_id",
        table_name="flag_email_notifications",
    )
    op.drop_table("flag_email_notifications")
