"""T-30.1 / T-30.2: what Jev is asked about a pair, and how the answers are decided.

The title rule in ``app.pruning.detect`` only sees a contradiction when two items
have the same title once it is normalised. "Use Postgres for sessions" and "Move
sessions to Redis" contradict each other and share no title at all, which is the
case this check exists for.

Jev is a decision model: it answers typed yes/no questions with calibrated
probabilities and never writes free text. So the reasoning a reviewer reads is
built here, in code, from several narrow questions -- each one a single
observable judgement -- rather than generated as prose. Nothing in the
explanation can say more than Jev actually answered.

All question wording lives here, and every decision is a plain function, so the
thresholds and the reasoning are testable without Jev or Neo4j. As with the
Connection Agent (``app.agent.relationships``), Jev answers and the code decides.
"""

import hashlib
from dataclasses import dataclass

#: Question id -> instructions. ``artifact_a`` and ``artifact_b`` are the state
#: paths the two items are sent under. Order matters for the reasoning: the
#: specific explanations come before the general "cannot both be true".
QUESTIONS: dict[str, str] = {
    "same_subject": (
        "Are `artifact_a` and `artifact_b` about the same specific decision, "
        "component, behaviour or requirement?"
    ),
    "different_choice": (
        "Do `artifact_a` and `artifact_b` choose different options for the same "
        "decision, such as a different tool, technology, value, owner or approach?"
    ),
    "reverses": (
        "Does one of `artifact_a` or `artifact_b` undo, reverse or replace a "
        "decision or change that the other one describes?"
    ),
    "status_conflict": (
        "Does one of `artifact_a` or `artifact_b` describe something as done, "
        "accepted or in place while the other describes the same thing as not "
        "done, rejected or still needed?"
    ),
    "cannot_both_hold": (
        "Do `artifact_a` and `artifact_b` state things that cannot both be true, "
        "or cannot both be followed, at the same time?"
    ),
}

#: An answer at or above this is mentioned in the reasoning. Below it, Jev
#: leaned towards "no" and saying it would put words in its mouth.
REASON_FLOOR = 0.5

#: How each answer reads in an explanation, in plain language (AC1).
REASONS: dict[str, str] = {
    "same_subject": "Both are about the same decision or component",
    "different_choice": "They choose different options for that decision",
    "reverses": "One undoes or replaces what the other describes",
    "status_conflict": "One treats it as done or accepted while the other treats it as still needed or rejected",
    "cannot_both_hold": "What they say cannot both be true at the same time",
}

#: The specific explanations, strongest-first, for the one-line summary.
_SPECIFIC = ("different_choice", "reverses", "status_conflict")

#: Severity by confidence. A contradiction Jev is near-certain of is the one a
#: reviewer should see first; anything raised at all is at least worth a look.
HIGH_CONFIDENCE = 0.9
MEDIUM_CONFIDENCE = 0.8


@dataclass(frozen=True)
class Judgement:
    contradicts: bool
    #: The headline probability, ``cannot_both_hold``.
    confidence: float
    #: Every answer, as returned.
    answers: dict[str, float]


def judge(answers: dict[str, float], *, threshold: float, subject_floor: float) -> Judgement:
    """Decide from Jev's answers whether a pair contradicts.

    Two conditions, both inclusive. Jev must think the pair cannot both hold
    (``threshold``) *and* that the two are about the same subject
    (``subject_floor``). The second is the guard for AC3: two items that only
    share a topic -- one about adding a feature, one about documenting it --
    can still score highly on a loose "conflict" reading, and raising those
    would fill the queue with false alarms nobody trusts.
    """
    confidence = float(answers.get("cannot_both_hold", 0.0))
    subject = float(answers.get("same_subject", 0.0))
    return Judgement(
        contradicts=confidence >= threshold and subject >= subject_floor,
        confidence=confidence,
        answers={name: float(answers.get(name, 0.0)) for name in QUESTIONS},
    )


def severity_for(confidence: float) -> str:
    """``HIGH`` / ``MEDIUM`` / ``LOW``, matching ``app.pruning.detect.Severity``."""
    if confidence >= HIGH_CONFIDENCE:
        return "HIGH"
    if confidence >= MEDIUM_CONFIDENCE:
        return "MEDIUM"
    return "LOW"


def reasons(answers: dict[str, float]) -> list[tuple[str, str, float]]:
    """``(question id, plain-language reason, probability)`` for every answer Jev
    leaned "yes" on, in ``QUESTIONS`` order."""
    return [
        (name, REASONS[name], float(answers[name]))
        for name in QUESTIONS
        if float(answers.get(name, 0.0)) >= REASON_FLOOR
    ]


def headline(answers: dict[str, float]) -> str:
    """The single most specific thing Jev agreed with, for the summary line."""
    best = max(_SPECIFIC, key=lambda name: float(answers.get(name, 0.0)))
    if float(answers.get(best, 0.0)) >= REASON_FLOOR:
        return REASONS[best][0].lower() + REASONS[best][1:]
    return REASONS["cannot_both_hold"][0].lower() + REASONS["cannot_both_hold"][1:]


def pair_key(a_key: str, b_key: str) -> str:
    """One key per unordered pair, so a pair is stored once."""
    first, second = sorted((a_key, b_key))
    return f"{first}|{second}"


def pair_content_hash(a_text: str, a_key: str, b_text: str, b_key: str) -> str:
    """Hash of both items' text, independent of which side is which."""
    sides = sorted(((a_key, a_text), (b_key, b_text)))
    joined = "\x1e".join(f"{key}\x1f{text}" for key, text in sides)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()
