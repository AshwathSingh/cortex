"""Review decisions on flags, and Jev's stored contradiction judgements (US-29 to US-32).

Revision ID: 20261209_19
Revises: 20261201_18
Create Date: 2026-12-09

Flags are recomputed on every read and never stored, so ``flag_reviews`` refers
to a flag by its content-derived id rather than by a foreign key. The row keeps
the flag's fingerprint at review time: while the items behind the finding are
unchanged it stays cleared, and once they change the flag is raised again.

``contradiction_findings`` holds one row per artifact pair Jev has judged,
negatives included, so an unchanged pair is never paid for twice.

``flag_reviews.reviewed_by`` is ON DELETE SET NULL, like comment authors: a
removed member's reviews survive unattributed. Both tables cascade from
``workspaces`` for US-05's workspace delete.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261209_19"
down_revision: str | None = "20261201_18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "flag_reviews",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("flag_id", sa.String(length=16), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "reviewed_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "reviewed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("workspace_id", "flag_id", name="uq_flag_review_flag"),
        sa.CheckConstraint(
            "decision IN ('resolved', 'dismissed')", name="ck_flag_reviews_decision"
        ),
    )
    op.create_index("ix_flag_reviews_workspace_id", "flag_reviews", ["workspace_id"])
    op.create_index("ix_flag_reviews_reviewed_by", "flag_reviews", ["reviewed_by"])

    op.create_table(
        "contradiction_findings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("pair_key", sa.String(length=1025), nullable=False),
        sa.Column("a_key", sa.String(length=512), nullable=False),
        sa.Column("b_key", sa.String(length=512), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("contradicts", sa.Boolean(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("a_title", sa.Text(), nullable=False, server_default=""),
        sa.Column("b_title", sa.Text(), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column(
            "checked_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("workspace_id", "pair_key", name="uq_contradiction_pair"),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_contradiction_findings_confidence",
        ),
    )
    op.create_index(
        "ix_contradiction_findings_workspace_id",
        "contradiction_findings",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_contradiction_findings_workspace_id", table_name="contradiction_findings"
    )
    op.drop_table("contradiction_findings")
    op.drop_index("ix_flag_reviews_reviewed_by", table_name="flag_reviews")
    op.drop_index("ix_flag_reviews_workspace_id", table_name="flag_reviews")
    op.drop_table("flag_reviews")
