"""US-29 / US-32: review decisions on flags, and US-30: Jev's contradiction judgements.

Flags themselves are never stored. The Pruning Agent recomputes them on every
read (see ``app.api.flags``), and each carries an id derived from the finding --
rule plus the keys of the items it is about -- so these rows reference a flag by
that id instead of by a foreign key.

``FlagReview`` is one row per reviewed flag. It also keeps the flag's
*fingerprint* at review time: a hash of the information behind the finding (the
items' titles, states and text). The same finding about unchanged items stays
cleared; once the items change, the fingerprint no longer matches and the flag
is raised again as awaiting review (T-32.4).

``ContradictionFinding`` is one row per pair of artifacts Jev has judged, whether
or not it found a contradiction. Storing the negatives is what keeps a re-run
cheap: a pair whose content has not changed since it was judged is not asked
about again (T-30.2).
"""

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.user import User

#: Flag ids are the first 16 hex characters of a SHA-256 (``app.pruning.detect``).
FLAG_ID_LENGTH = 16
#: A dismissal reason is a sentence or two for the next reader, not a document.
MAX_REVIEW_REASON_LENGTH = 1_000
#: Same ceiling as comment targets: ``Label:id``, with prefixed string ids.
MAX_ARTIFACT_KEY_LENGTH = 512


class ReviewDecision(str, enum.Enum):
    """What a reviewer concluded.

    Both clear the flag from the awaiting list. They differ in what they say
    about the finding: *resolved* means it was real and has been dealt with,
    *dismissed* means it was not worth acting on (often with a reason).
    """

    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class FlagReview(Base):
    __tablename__ = "flag_reviews"
    __table_args__ = (
        # One standing decision per flag. Reviewing again replaces it; undo
        # deletes it, which returns the flag to the awaiting list.
        UniqueConstraint("workspace_id", "flag_id", name="uq_flag_review_flag"),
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
    flag_id: Mapped[str] = mapped_column(String(FLAG_ID_LENGTH), nullable=False)
    #: The finding's fingerprint when it was reviewed (T-32.4).
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    # SET NULL, as for comment authors: removing a member must not erase the
    # record that a finding was looked at. It survives as "a former member".
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    reviewer: Mapped["User | None"] = relationship()


class ContradictionFinding(Base):
    __tablename__ = "contradiction_findings"
    __table_args__ = (
        UniqueConstraint("workspace_id", "pair_key", name="uq_contradiction_pair"),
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
    #: ``a_key|b_key`` with the two keys sorted, so a pair has one row whichever
    #: side the candidate search reached it from.
    pair_key: Mapped[str] = mapped_column(
        String(2 * MAX_ARTIFACT_KEY_LENGTH + 1), nullable=False
    )
    a_key: Mapped[str] = mapped_column(String(MAX_ARTIFACT_KEY_LENGTH), nullable=False)
    b_key: Mapped[str] = mapped_column(String(MAX_ARTIFACT_KEY_LENGTH), nullable=False)
    #: Hash of both artifacts' text when Jev judged them. A pair is re-judged
    #: only when this no longer matches, and a stored contradiction whose items
    #: have since changed is reported as possibly out of date.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: True when the code's decision over Jev's answers was "contradiction".
    contradicts: Mapped[bool] = mapped_column(nullable=False)
    #: The headline probability, shown as Jev's confidence.
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    #: Every Noul answer, question id -> probability. Kept so the reasoning shown
    #: to a reviewer is rebuilt from what Jev actually said.
    answers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    #: The artifacts' titles when judged, so a finding whose item has since left
    #: the graph can still say what it was about.
    a_title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    b_title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    #: The Jev model version that answered, for provenance.
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class FlagEmailNotification(Base):
    """A sent high-priority flag email for one fingerprint."""

    __tablename__ = "flag_email_notifications"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "flag_id", "fingerprint", name="uq_flag_email_fingerprint"
        ),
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
    flag_id: Mapped[str] = mapped_column(String(16), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
