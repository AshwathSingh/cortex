"""T-1.5: the scheduled Jira sync.

One daemon thread wakes every ``JIRA_SYNC_INTERVAL_MINUTES`` and syncs each
connected workspace through the same pipeline a manual "Sync now" uses. The
pipeline's ``data_sources`` lease is the per-connection lock: if a manual sync is
running, the scheduled one gets ``SyncInProgress`` and skips that site until the
next tick (and vice versa, the manual one answers 409).

shortcut: in-process thread, so with several API workers every worker ticks.
The lease keeps them from overlapping, but each does the polling; move to a real
scheduler/queue if the app scales out.
"""

import logging
import threading
import uuid

from sqlalchemy import select

from app.config import settings
from app.db.neo4j_driver import get_driver
from app.db.postgres import get_session_factory
from app.jira.client import JiraClient
from app.models import JiraConnection
from app.services.data_sources import SyncInProgress
from app.services.jira_connections import (
    JiraNotConnected,
    build_jira_adapter,
    finish_jira_sync,
    set_jira_status,
    status_for_error,
    usable_jira_connection,
)
from app.sources.base import SourceError
from app.sources.pipeline import WorkspaceGone, run_ingestion

logger = logging.getLogger(__name__)

#: Statuses a schedule keeps retrying. ``auth_error`` waits for the user to fix
#: the token (syncing would only fail again) and ``disconnected`` has no token.
SYNCABLE = ("connected", "error", "rate_limited")

_stop = threading.Event()
_thread: threading.Thread | None = None


def sync_connection(workspace_id: uuid.UUID, *, build_client=JiraClient) -> bool:
    """Incrementally sync one workspace's Jira. True if a sync ran to the end.

    Never raises: this is a background job, and the pipeline has already recorded
    the failure where the Sources page shows it.
    """
    from datetime import datetime, timezone

    with get_session_factory()() as session:
        try:
            row = usable_jira_connection(session, workspace_id)
            if row.last_sync_cursor is None or row.status not in SYNCABLE:
                return False
            client = build_client(row.site_url, row.email, row.encrypted_api_token)
            adapter = build_jira_adapter(row, client)
            project_keys = list(row.selected_project_keys or [])
            started = datetime.now(timezone.utc)
            try:
                run_ingestion(
                    adapter,
                    get_driver(),
                    session,
                    workspace_id=workspace_id,
                    external_ref=adapter.external_ref,
                    user_id=None,
                )
            finally:
                adapter.close()
            finish_jira_sync(session, row, started, project_keys)
            return True
        except (JiraNotConnected, SyncInProgress, WorkspaceGone):
            return False
        except SourceError as error:
            # The pipeline already recorded the failure for the Sources page and
            # its notice; this is what pauses (auth) or keeps retrying the rest.
            set_jira_status(session, workspace_id, status_for_error(error))
            logger.warning(
                "scheduled jira sync failed workspace=%s error=%s",
                workspace_id,
                type(error).__name__,
            )
            return False
        except Exception:
            session.rollback()
            logger.exception("scheduled jira sync crashed workspace=%s", workspace_id)
            return False


def run_due_syncs() -> int:
    """Sync every eligible connection once. Returns how many completed."""
    with get_session_factory()() as session:
        ids = list(
            session.scalars(
                select(JiraConnection.workspace_id).where(
                    JiraConnection.status.in_(SYNCABLE),
                    JiraConnection.last_sync_cursor.is_not(None),
                )
            )
        )
    return sum(sync_connection(workspace_id) for workspace_id in ids)


def _loop(interval_seconds: float) -> None:
    while not _stop.wait(interval_seconds):
        try:
            run_due_syncs()
        except Exception:
            logger.exception("jira sync tick failed")


def start_scheduler() -> None:
    global _thread
    minutes = settings.jira_sync_interval_minutes
    if minutes <= 0 or _thread is not None:
        return
    _stop.clear()
    _thread = threading.Thread(
        target=_loop, args=(minutes * 60,), name="jira-sync", daemon=True
    )
    _thread.start()


def stop_scheduler() -> None:
    global _thread
    _stop.set()
    _thread = None
