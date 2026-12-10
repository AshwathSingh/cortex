"""T-30.2: the contradiction check run -- narrow, skip what is known, ask Jev, store.

    explicit editor request -> every artifact in the workspace -> cheap candidate
    pre-filter (``app.agent.candidates.find_candidates``, same workspace only)
    -> skip pairs already judged at their current content -> ask Jev once per
    pair -> decide in code -> store the judgement, contradiction or not.

Cost is bounded three ways, which is what keeps it quick and cheap as a
workspace grows: only candidate pairs are ever sent (an explicit reference or
enough shared distinctive words, never every pair), each artifact contributes at
most ``contradiction_max_candidates`` of them, and one run sends at most
``contradiction_max_pairs_per_run``. A run that hits the limit stops cleanly and
the next run carries on, because finished pairs are stored and skipped.

Nothing is written to Neo4j. Judgements live in Postgres
(``ContradictionFinding``) and the flags endpoint merges them in on read, so a
contradiction appears in the review queue the same way a rule-based flag does.

Failure isolation, as in the Connection Agent: a failed Jev call stores nothing
for that pair -- "the API was down" must never read as "no contradiction" -- and
the run moves on. A rejected API key stops the run, since every later call
would be rejected too.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.candidates import Artifact, find_candidates
from app.agent.service import _state_item
from app.jev import JevAuthError, JevError
from app.models import ContradictionFinding
from app.pruning import contradictions as rules
from app.services.workspaces import lock_active_workspace

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Limits:
    threshold: float
    subject_floor: float
    max_candidates: int
    max_pairs: int


@dataclass
class RunSummary:
    #: Pairs sent to Jev this run.
    checked: int = 0
    #: Of those, how many were judged contradictions.
    contradictions: int = 0
    #: Candidate pairs skipped because their content was already judged.
    unchanged: int = 0
    #: Pairs whose Jev call failed; nothing was stored for them.
    failed: int = 0
    #: The per-run pair limit was reached before every pair was checked.
    limited: bool = False


@dataclass(frozen=True)
class PendingPair:
    a: Artifact
    b: Artifact
    key: str
    content_hash: str


def _pair_hash(a: Artifact, b: Artifact) -> str:
    return rules.pair_content_hash(a.text, a.key, b.text, b.key)


def known_hashes(session: Session, workspace_id: uuid.UUID) -> dict[str, str]:
    """pair_key -> content hash, for every pair Jev has already judged here."""
    rows = session.execute(
        select(ContradictionFinding.pair_key, ContradictionFinding.content_hash).where(
            ContradictionFinding.workspace_id == workspace_id
        )
    ).all()
    return {pair: content for pair, content in rows}


def pending_pairs(
    pool: list[Artifact], known: dict[str, str], *, max_candidates: int
) -> tuple[list[PendingPair], int]:
    """Candidate pairs whose current content has not been judged yet, plus how
    many candidates were skipped because it had.

    Deterministic order (artifact key, then candidate rank) so a limited run
    and the next one agree on what is left.
    """
    pending: list[PendingPair] = []
    unchanged = 0
    seen: set[str] = set()
    for artifact in sorted(pool, key=lambda item: item.key):
        for other in find_candidates(artifact, pool, max_candidates):
            key = rules.pair_key(artifact.key, other.key)
            if key in seen:
                continue
            seen.add(key)
            content = _pair_hash(artifact, other)
            if known.get(key) == content:
                unchanged += 1
                continue
            first, second = (artifact, other) if artifact.key < other.key else (other, artifact)
            pending.append(PendingPair(first, second, key, content))
    return pending, unchanged


def plan(
    pool: list[Artifact],
    known: dict[str, str],
    limits: Limits,
    *,
    model: str,
    max_retries: int,
) -> dict:
    """What a run would cost, for the editor to consent to before it starts.

    ``revision`` changes whenever the sources or the settings do, so a check
    started from a stale estimate is refused rather than spending more than the
    editor agreed to -- the same contract as the Connection Agent's plan.
    """
    pending, unchanged = pending_pairs(pool, known, max_candidates=limits.max_candidates)
    comparisons = min(len(pending), limits.max_pairs)
    revision = hashlib.sha256(
        json.dumps(
            [
                sorted((pair.key, pair.content_hash) for pair in pending),
                limits.threshold,
                limits.subject_floor,
                limits.max_candidates,
                limits.max_pairs,
                model,
                max_retries,
            ]
        ).encode()
    ).hexdigest()
    return {
        "revision": revision,
        "artifacts": len(pool),
        "candidate_pairs": len(pending),
        "already_checked": unchanged,
        "comparisons": comparisons,
        "max_requests": comparisons * (1 + max_retries),
        "threshold": limits.threshold,
        "subject_floor": limits.subject_floor,
        "run_limit": limits.max_pairs,
    }


def _store(
    session: Session,
    workspace_id: uuid.UUID,
    pair: PendingPair,
    judgement: rules.Judgement,
    model: str,
) -> None:
    existing = session.scalar(
        select(ContradictionFinding).where(
            ContradictionFinding.workspace_id == workspace_id,
            ContradictionFinding.pair_key == pair.key,
        )
    )
    row = existing or ContradictionFinding(
        workspace_id=workspace_id, pair_key=pair.key, a_key=pair.a.key, b_key=pair.b.key
    )
    row.content_hash = pair.content_hash
    row.contradicts = judgement.contradicts
    row.confidence = judgement.confidence
    row.answers = judgement.answers
    row.a_title = pair.a.title
    row.b_title = pair.b.title
    row.model = model
    if existing is None:
        session.add(row)


class ContradictionCheck:
    """One explicit run over a workspace. ``session_factory`` yields a fresh
    SQLAlchemy session; ``store`` reads artifacts (``app.pruning.artifacts.CheckedArtifactStore``:
    the Connection Agent's labels plus chat messages)."""

    def __init__(self, store, jev, session_factory: Callable[[], Session], limits: Limits):
        self.store, self.jev, self.session_factory, self.limits = (
            store,
            jev,
            session_factory,
            limits,
        )

    def run(self, workspace_id: str | uuid.UUID, *, max_pairs: int | None = None) -> RunSummary:
        ws = uuid.UUID(str(workspace_id))
        summary = RunSummary()
        cap = self.limits.max_pairs if max_pairs is None else min(max_pairs, self.limits.max_pairs)
        pool = self.store.fetch_artifacts(str(ws))
        with self.session_factory() as session:
            known = known_hashes(session, ws)
        pending, summary.unchanged = pending_pairs(
            pool, known, max_candidates=self.limits.max_candidates
        )
        high_contradiction_found = False
        for pair in pending:
            if summary.checked + summary.failed >= cap:
                summary.limited = True
                break
            try:
                result = self.jev.ask_nouls(
                    workspace_id=str(ws),
                    item_workspace_ids=(pair.a.workspace_id, pair.b.workspace_id),
                    state={"artifact_a": _state_item(pair.a), "artifact_b": _state_item(pair.b)},
                    questions=dict(rules.QUESTIONS),
                )
            except JevAuthError:
                summary.failed += 1
                logger.error("contradiction check stopped: Jev rejected the key workspace=%s", ws)
                break
            except JevError as error:
                summary.failed += 1
                logger.error(
                    "contradiction check failed workspace=%s error=%s",
                    ws,
                    type(error).__name__,
                )
                continue
            judgement = rules.judge(
                result.nouls,
                threshold=self.limits.threshold,
                subject_floor=self.limits.subject_floor,
            )
            with self.session_factory() as session:
                # A workspace deleted mid-run has no row to attach findings to;
                # stop rather than fail every later insert on its foreign key.
                if not lock_active_workspace(session, ws):
                    session.rollback()
                    logger.info("contradiction check stopped: workspace gone workspace=%s", ws)
                    return summary
                _store(session, ws, pair, judgement, result.model)
                session.commit()
            high_contradiction_found |= (
                judgement.contradicts
                and rules.severity_for(judgement.confidence) == "HIGH"
            )
            summary.checked += 1
            summary.contradictions += judgement.contradicts
        if high_contradiction_found:
            self._notify_high_flags(ws)
        return summary

    def _notify_high_flags(self, workspace_id: uuid.UUID) -> None:
        """Materialize the queue after a high Jev result and dispatch immediately."""
        from app.config import settings
        from app.db.neo4j_driver import get_driver
        from app.services.flag_notifications import notify_high_flags
        from app.services.flag_reviews import current_flags

        if not settings.smtp_host or not settings.smtp_from_email:
            return
        try:
            with self.session_factory() as session:
                result = current_flags(
                    session,
                    get_driver(),
                    workspace_id,
                    threshold=settings.contradiction_confidence_threshold,
                    subject_floor=settings.contradiction_subject_floor,
                )
                notify_high_flags(session, workspace_id, result.flags)
        except Exception:
            # A notification or graph read failure must not turn a completed Jev
            # analysis into a failed check; the queue read can retry delivery.
            logger.exception(
                "could not dispatch high-priority flag email workspace=%s",
                workspace_id,
            )
