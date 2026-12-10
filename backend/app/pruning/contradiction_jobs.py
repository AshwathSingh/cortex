"""US-30: running the contradiction check in the background, on an editor's request.

Same contract as the Connection Agent's jobs (``app.agent.events``): paid
analysis runs only when an editor asks for it, never during ingestion; one job
per workspace in this process; a second request while one is queued or running
is refused rather than queued. A distributed lease is needed before running
several API worker processes, exactly as there.
"""

import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from app.config import settings
from app.db.neo4j_driver import get_driver

logger = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="contradiction-check")
_guard = threading.Lock()
_states: dict[str, dict] = {}
_check_factory = None  # set by ``configure``; None means the check is disabled


def configure(factory) -> None:
    """``factory(driver) -> ContradictionCheck`` (None disables the check)."""
    global _check_factory
    _check_factory = factory


def is_configured() -> bool:
    return _check_factory is not None


def limits():
    from app.pruning.contradiction_check import Limits

    return Limits(
        threshold=settings.contradiction_confidence_threshold,
        subject_floor=settings.contradiction_subject_floor,
        max_candidates=settings.contradiction_max_candidates,
        max_pairs=settings.contradiction_max_pairs_per_run,
    )


def default_factory(driver):
    from app.db.postgres import get_session_factory
    from app.pruning.artifacts import CheckedArtifactStore
    from app.jev import JevClient
    from app.pruning.contradiction_check import ContradictionCheck

    jev = JevClient(
        settings.jev_api_key.get_secret_value(),
        base_url=settings.jev_base_url,
        model=settings.jev_model,
        timeout_ms=settings.jev_timeout_ms,
        max_retries=settings.jev_max_retries,
    )
    return ContradictionCheck(CheckedArtifactStore(driver), jev, get_session_factory(), limits())


def check_state(workspace_id) -> dict:
    with _guard:
        value = _states.get(str(workspace_id), {"status": "idle", "run_id": None, "result": None})
        return {**value, "result": dict(value["result"]) if value.get("result") else None}


def request_check(workspace_id, *, max_pairs: int) -> str | None:
    """Claim before submitting, so double clicks never queue a follow-up job."""
    ws = str(workspace_id)
    with _guard:
        if _check_factory is None:
            raise RuntimeError("Contradiction check is not configured")
        if _states.get(ws, {}).get("status") in {"queued", "running"}:
            return None
        run_id = str(uuid.uuid4())
        _states[ws] = {"status": "queued", "run_id": run_id, "result": None}
    try:
        _pool.submit(_run, ws, max_pairs)
    except Exception:
        with _guard:
            _states[ws]["status"] = "failed"
        raise
    return run_id


def _run(ws: str, max_pairs: int) -> None:
    with _guard:
        _states[ws]["status"] = "running"
    try:
        check = _check_factory(get_driver())
        try:
            summary = check.run(ws, max_pairs=max_pairs)
        finally:
            close = getattr(check.jev, "close", None)
            if close:
                close()
        status = "limited" if summary.limited else "failed" if summary.failed and not summary.checked else "complete"
        with _guard:
            _states[ws].update(status=status, result=asdict(summary))
    except Exception:
        logger.exception("contradiction check stopped workspace=%s", ws)
        with _guard:
            _states[ws]["status"] = "failed"


def reset_for_tests() -> None:
    with _guard:
        _states.clear()
