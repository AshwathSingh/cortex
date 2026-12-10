"""Idempotent dispatch for high-priority flag email notifications."""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models import FlagEmailNotification, User, Workspace, WorkspaceMembership
from app.notifications.contradictions import (
    SmtpConfig,
    is_high_priority,
    review_link,
    send_high_priority_email,
)
from app.services.flag_reviews import ReviewedFlag

logger = logging.getLogger(__name__)


def notify_high_flags(
    session: Session,
    workspace_id: uuid.UUID,
    entries: list[ReviewedFlag],
    *,
    force: bool = False,
) -> None:
    """Email active members about unreviewed high-priority flags.

    Normal queue reads are idempotent per flag fingerprint. The explicit
    Check again action passes ``force=True`` to send a fresh notification each
    time the user asks to recheck the queue.
    """
    smtp = SmtpConfig(
        host=settings.smtp_host,
        port=settings.smtp_port,
        from_email=settings.smtp_from_email,
        username=settings.smtp_username,
        password=(
            settings.smtp_password.get_secret_value()
            if settings.smtp_password
            else None
        ),
        starttls=settings.smtp_starttls,
    )
    candidates = [
        entry.flag
        for entry in entries
        if entry.review is None
        and is_high_priority(getattr(entry.flag, "severity", None))
    ]
    if not smtp.configured or not candidates:
        return

    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        return
    recipients = session.scalars(
        select(User.email)
        .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.status == "active",
            User.is_active.is_(True),
        )
    ).all()
    if not recipients:
        return

    for flag in candidates:
        if force:
            try:
                send_high_priority_email(
                    smtp,
                    list(recipients),
                    workspace_name=workspace.name,
                    summary=flag.summary,
                    link=review_link(
                        settings.cortex_base_url, str(workspace_id), flag.id
                    ),
                )
            except Exception:
                logger.exception(
                    "high-priority flag email delivery failed workspace=%s flag=%s",
                    workspace_id,
                    flag.id,
                )
            continue

        claim = insert(FlagEmailNotification).values(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            flag_id=flag.id,
            fingerprint=flag.fingerprint,
        ).on_conflict_do_nothing(
            index_elements=[
                FlagEmailNotification.workspace_id,
                FlagEmailNotification.flag_id,
                FlagEmailNotification.fingerprint,
            ]
        )
        claimed = session.execute(claim).rowcount == 1
        if not claimed:
            session.commit()
            continue
        try:
            send_high_priority_email(
                smtp,
                list(recipients),
                workspace_name=workspace.name,
                summary=flag.summary,
                link=review_link(
                    settings.cortex_base_url, str(workspace_id), flag.id
                ),
            )
            session.commit()
        except Exception:
            session.rollback()
            logger.exception(
                "high-priority flag email delivery failed workspace=%s flag=%s",
                workspace_id,
                flag.id,
            )
