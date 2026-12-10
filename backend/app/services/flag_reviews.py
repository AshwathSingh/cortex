"""US-29 to US-32: the flags a workspace currently holds, and what reviewers decided.

``current_flags`` is the one place the review queue's contents come from:

1. the Pruning Agent's rules, run over the current graph (``detect_flags``);
2. Jev's stored contradiction judgements, turned into flags (US-30);
3. each flag's review, applied only while the flag's fingerprint still matches
   the one recorded when it was reviewed (T-32.4).

Both ``GET /flags`` and the workspace dashboard's "active flags" count read from
here, so the two cannot disagree about how much is awaiting review.
"""

import hashlib
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from neo4j import Driver
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agent.candidates import Artifact
from app.graph.mutations import parse_key
from app.models import ContradictionFinding, FlagReview, ReviewDecision, User
from app.pruning import contradictions as rules
from app.pruning.artifacts import fetch_artifacts_by_key
from app.pruning.detect import (
    RULE_LABELS,
    Evidence,
    Flag,
    FlagRule,
    FlagTarget,
    Severity,
    _flag_id,
    _SEVERITY_ORDER,
    detect_flags,
)
from app.pruning.graph import DEFAULT_ITEM_LIMIT, fetch_items

#: Short labels for each of Jev's answers in the evidence list.
ANSWER_LABELS: dict[str, str] = {
    "same_subject": "Same subject",
    "different_choice": "Different choice",
    "reverses": "Reversal",
    "status_conflict": "Status conflict",
    "cannot_both_hold": "Cannot both hold",
}


@dataclass(frozen=True)
class Review:
    decision: ReviewDecision
    reason: str | None
    #: None when the reviewer has since left the workspace or deleted their account.
    reviewed_by_name: str | None
    reviewed_at: datetime


@dataclass(frozen=True)
class ReviewedFlag:
    flag: Flag
    #: Where the finding came from: the deterministic rules, or Jev.
    source: str
    #: The standing review, or None while the flag is awaiting review.
    review: Review | None


@dataclass(frozen=True)
class CurrentFlags:
    flags: list[ReviewedFlag]
    truncated: bool

    @property
    def awaiting(self) -> list[ReviewedFlag]:
        return [entry for entry in self.flags if entry.review is None]


# --- Jev's contradictions as flags ------------------------------------------


def _pct(probability: float) -> str:
    return f"{round(probability * 100)}%"


def _label_of(key: str) -> str:
    return parse_key(key)[0]


def contradiction_flag(
    finding: ContradictionFinding,
    current: dict[str, Artifact],
    *,
    threshold: float,
    subject_floor: float,
) -> Flag:
    """One stored contradiction, as a flag carrying Jev's answers as evidence."""
    a, b = current.get(finding.a_key), current.get(finding.b_key)
    a_title = a.title if a else finding.a_title or finding.a_key
    b_title = b.title if b else finding.b_title or finding.b_key
    answers = dict(finding.answers or {})
    targets = (
        FlagTarget(finding.a_key, _label_of(finding.a_key), a_title, a.url if a else None, a is not None),
        FlagTarget(finding.b_key, _label_of(finding.b_key), b_title, b.url if b else None, b is not None),
    )
    evidence: list[Evidence] = [
        Evidence(
            "Jev's judgement",
            f"Contradiction, {_pct(finding.confidence)} likely",
            threshold=(
                f"Raised at {_pct(threshold)} or more, and only when both are about "
                f"the same subject ({_pct(subject_floor)} or more)"
            ),
        ),
    ]
    for name, sentence, probability in rules.reasons(answers):
        evidence.append(Evidence(ANSWER_LABELS[name], f"{sentence} ({_pct(probability)} likely)"))
    evidence.append(
        Evidence("Compared", f"{a_title} ({targets[0].type}) and {b_title} ({targets[1].type})")
    )
    checked = finding.checked_at.date().isoformat() if finding.checked_at else "an unknown date"
    evidence.append(Evidence("Checked", f"{checked}, by Jev model {finding.model}"))

    missing = [target.title for target in targets if not target.present]
    for title in missing:
        evidence.append(
            Evidence("No longer in the graph", f"{title} has been removed since this was checked")
        )
    if not missing and a and b:
        now = rules.pair_content_hash(a.text, a.key, b.text, b.key)
        if now != finding.content_hash:
            evidence.append(
                Evidence(
                    "May be out of date",
                    "One of these items has changed since Jev checked it. "
                    "Run the contradiction check again to refresh this finding.",
                )
            )

    return Flag(
        id=_flag_id(FlagRule.CONTRADICTED, (finding.a_key, finding.b_key)),
        rule=FlagRule.CONTRADICTED,
        label=RULE_LABELS[FlagRule.CONTRADICTED],
        severity=Severity(rules.severity_for(finding.confidence)),
        summary=f"{a_title} and {b_title} contradict each other: {rules.headline(answers)}.",
        targets=targets,
        evidence=tuple(evidence),
        # The pair's content when judged. The item being removed is not a change
        # to what the finding was about, so a reviewed one stays cleared.
        fingerprint=hashlib.sha256(
            f"jev\x1f{finding.content_hash}".encode("utf-8")
        ).hexdigest(),
    )


def _merge(rule_flag: Flag, jev_flag: Flag) -> Flag:
    """The title rule and Jev both flagged the same pair: one flag, both accounts.

    They share an id by construction (same rule, same two keys), so showing both
    would put the same finding in the queue twice.
    """
    severity = min(rule_flag.severity, jev_flag.severity, key=lambda s: _SEVERITY_ORDER[s])
    return replace(
        rule_flag,
        severity=severity,
        evidence=rule_flag.evidence + jev_flag.evidence,
        fingerprint=hashlib.sha256(
            f"{rule_flag.fingerprint}\x1f{jev_flag.fingerprint}".encode("utf-8")
        ).hexdigest(),
    )


# --- the queue ----------------------------------------------------------------


def _reviews(session: Session, workspace_id: uuid.UUID) -> dict[str, tuple[FlagReview, str | None]]:
    rows = session.execute(
        select(FlagReview, User.display_name, User.github_login)
        .outerjoin(User, User.id == FlagReview.reviewed_by)
        .where(FlagReview.workspace_id == workspace_id)
    ).all()
    return {row.flag_id: (row, display or login) for row, display, login in rows}


def current_flags(
    session: Session,
    driver: Driver,
    workspace_id: uuid.UUID,
    *,
    item_limit: int = DEFAULT_ITEM_LIMIT,
    threshold: float,
    subject_floor: float,
) -> CurrentFlags:
    """Every flag the workspace holds right now, each with its review state.

    Raises the driver's errors: "we could not look" must stay distinguishable
    from "nothing needs review", so the caller turns them into a 503.
    """
    items, truncated = fetch_items(driver, workspace_id, limit=item_limit)
    flags: dict[str, tuple[Flag, str]] = {flag.id: (flag, "rule") for flag in detect_flags(items)}

    findings = session.scalars(
        select(ContradictionFinding).where(
            ContradictionFinding.workspace_id == workspace_id,
            ContradictionFinding.contradicts.is_(True),
        )
    ).all()
    if findings:
        keys = {key for finding in findings for key in (finding.a_key, finding.b_key)}
        current = fetch_artifacts_by_key(driver, workspace_id, keys)
        for finding in findings:
            jev_flag = contradiction_flag(
                finding, current, threshold=threshold, subject_floor=subject_floor
            )
            if jev_flag.id in flags:
                flags[jev_flag.id] = (_merge(flags[jev_flag.id][0], jev_flag), "rule+jev")
            else:
                flags[jev_flag.id] = (jev_flag, "jev")

    reviews = _reviews(session, workspace_id)
    entries: list[ReviewedFlag] = []
    for flag, source in flags.values():
        stored = reviews.get(flag.id)
        review = None
        if stored and stored[0].fingerprint == flag.fingerprint:
            row, name = stored
            reviewed_at = row.reviewed_at
            if reviewed_at.tzinfo is None:
                # Stored as UTC; a driver that drops the zone must not make the
                # API hand out a naive time the browser would read as local.
                reviewed_at = reviewed_at.replace(tzinfo=timezone.utc)
            review = Review(
                decision=ReviewDecision(row.decision),
                reason=row.reason,
                reviewed_by_name=name,
                reviewed_at=reviewed_at,
            )
        entries.append(ReviewedFlag(flag=flag, source=source, review=review))

    entries.sort(
        key=lambda entry: (
            _SEVERITY_ORDER[entry.flag.severity],
            entry.flag.rule.value,
            entry.flag.id,
        )
    )
    return CurrentFlags(flags=entries, truncated=truncated)


def record_review(
    session: Session,
    workspace_id: uuid.UUID,
    flag: Flag,
    *,
    decision: ReviewDecision,
    reason: str | None,
    user_id: uuid.UUID,
) -> FlagReview:
    """Replace any standing review of ``flag`` with this one, and commit."""
    row = session.scalar(
        select(FlagReview).where(
            FlagReview.workspace_id == workspace_id, FlagReview.flag_id == flag.id
        )
    )
    if row is None:
        row = FlagReview(workspace_id=workspace_id, flag_id=flag.id)
        session.add(row)
    row.fingerprint = flag.fingerprint
    row.decision = decision.value
    # A resolution needs no justification -- the finding was real and is fixed.
    # A dismissal's reason is what tells the next reader why it was let go.
    row.reason = reason if decision is ReviewDecision.DISMISSED else None
    row.reviewed_by = user_id
    row.reviewed_at = datetime.now(timezone.utc)
    session.commit()
    session.refresh(row)
    return row


def undo_review(session: Session, workspace_id: uuid.UUID, flag_id: str) -> bool:
    """Return a flag to the awaiting list. False if it had no review to undo."""
    result = session.execute(
        delete(FlagReview).where(
            FlagReview.workspace_id == workspace_id, FlagReview.flag_id == flag_id
        )
    )
    session.commit()
    return bool(result.rowcount)


def summarise(entry: ReviewedFlag) -> dict[str, Any]:
    """The JSON shape the API returns for one flag."""
    flag = entry.flag
    return {
        "id": flag.id,
        "rule": flag.rule,
        "label": flag.label,
        "severity": flag.severity,
        "summary": flag.summary,
        "source": entry.source,
        "targets": [
            {
                "key": target.key,
                "type": target.type,
                "title": target.title,
                "url": target.url,
                "present": target.present,
            }
            for target in flag.targets
        ],
        "evidence": [
            {"label": item.label, "detail": item.detail, "threshold": item.threshold}
            for item in flag.evidence
        ],
        "review": None
        if entry.review is None
        else {
            "decision": entry.review.decision,
            "reason": entry.review.reason,
            "reviewed_by_name": entry.review.reviewed_by_name,
            "reviewed_at": entry.review.reviewed_at,
        },
    }
