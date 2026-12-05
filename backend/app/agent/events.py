"""Editor-requested detection only. Ingestion never schedules paid analysis.

One job per workspace in this application process, with no autonomous reruns.
A distributed job lease is needed before running multiple API worker processes.
"""

import logging
import threading
import uuid
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor

from app.config import settings
from app.db.neo4j_driver import get_driver

logger = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="connection-agent")
_guard = threading.Lock()
_states: dict[str, dict] = {}
_agent_factory = None  # set by ``configure``; None means the agent is disabled


def configure(factory) -> None:
    """``factory(driver) -> ConnectionAgent`` (None disables the agent)."""
    global _agent_factory
    _agent_factory = factory


def default_factory(driver):
    from app.services.source_removal import SourceRemovalFence
    from app.agent.service import ConnectionAgent
    from app.agent.store import Neo4jStore
    from app.jev import JevClient

    jev = JevClient(
        settings.jev_api_key.get_secret_value(),
        base_url=settings.jev_base_url,
        model=settings.jev_model,
        timeout_ms=settings.jev_timeout_ms,
        max_retries=settings.jev_max_retries,
    )
    return ConnectionAgent(
        Neo4jStore(driver),
        jev,
        driver,
        threshold=settings.connection_agent_confidence_threshold,
        review_floor=settings.connection_agent_review_floor,
        max_candidates=settings.connection_agent_max_candidates,
        write_guard_factory=SourceRemovalFence,
    )


def detection_state(workspace_id) -> dict:
    with _guard:
        value = _states.get(str(workspace_id), {"status": "idle", "run_id": None, "result": None})
        return {**value, "result": dict(value["result"]) if value.get("result") else None}


def request_analysis(workspace_id, *, max_pairs: int) -> str | None:
    """Claim before submitting, so double clicks never queue a follow-up job."""
    ws = str(workspace_id)
    with _guard:
        if _agent_factory is None:
            raise RuntimeError("Connection agent is not configured")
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
        agent = _agent_factory(get_driver())
        try:
            summary = agent.run(ws, max_pairs=max_pairs)
        finally:
            close = getattr(agent.jev, "close", None)
            if close:
                close()
        with _guard:
            _states[ws].update(status="limited" if summary.limited else "failed" if summary.failed else "complete",
                               result=asdict(summary))
    except Exception:
        logger.exception("connection analysis stopped workspace=%s", ws)
        with _guard:
            _states[ws]["status"] = "failed"
