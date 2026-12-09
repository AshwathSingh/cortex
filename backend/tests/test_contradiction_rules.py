"""T-30.2 / T-30.5: deciding from Jev's answers, without Jev.

Jev answers; the code decides. These pin the decision table -- the threshold,
the same-subject guard, the severity bands -- and the plain-language reasoning
built from the answers, so none of it can drift without a failing test.
"""

from app.pruning import contradictions as rules

THRESHOLD = 0.7
FLOOR = 0.6


def answers(**overrides: float) -> dict[str, float]:
    base = {name: 0.0 for name in rules.QUESTIONS}
    base.update(overrides)
    return base


def judged(**overrides: float) -> rules.Judgement:
    return rules.judge(answers(**overrides), threshold=THRESHOLD, subject_floor=FLOOR)


def test_two_items_that_cannot_both_hold_about_one_subject_contradict():
    # AC1: "Use Postgres for sessions" vs "Move sessions to Redis".
    result = judged(same_subject=0.94, different_choice=0.9, cannot_both_hold=0.88)
    assert result.contradicts is True
    assert result.confidence == 0.88


def test_same_topic_without_a_real_conflict_is_not_a_contradiction():
    # AC3: one item adds rate limiting, another documents it. Same subject,
    # nothing that cannot both be true.
    assert judged(same_subject=0.95, cannot_both_hold=0.12).contradicts is False


def test_a_conflict_between_unrelated_subjects_is_not_raised():
    # The guard against false alarms: a loose "conflict" reading between two
    # items Jev does not think are about the same thing.
    assert judged(same_subject=0.3, cannot_both_hold=0.9).contradicts is False


def test_both_thresholds_are_inclusive():
    assert judged(same_subject=FLOOR, cannot_both_hold=THRESHOLD).contradicts is True
    assert judged(same_subject=FLOOR, cannot_both_hold=THRESHOLD - 0.01).contradicts is False
    assert judged(same_subject=FLOOR - 0.01, cannot_both_hold=THRESHOLD).contradicts is False


def test_missing_answers_count_as_no():
    assert rules.judge({}, threshold=THRESHOLD, subject_floor=FLOOR).contradicts is False


def test_every_answer_is_kept_for_the_evidence():
    result = judged(same_subject=0.9, reverses=0.7, cannot_both_hold=0.8)
    assert set(result.answers) == set(rules.QUESTIONS)
    assert result.answers["reverses"] == 0.7


def test_severity_follows_confidence():
    assert rules.severity_for(0.95) == "HIGH"
    assert rules.severity_for(0.9) == "HIGH"
    assert rules.severity_for(0.85) == "MEDIUM"
    assert rules.severity_for(0.72) == "LOW"


def test_reasoning_lists_only_what_jev_leaned_yes_on_in_plain_words():
    found = rules.reasons(answers(same_subject=0.94, different_choice=0.9, reverses=0.2, cannot_both_hold=0.88))
    names = [name for name, _, _ in found]
    assert names == ["same_subject", "different_choice", "cannot_both_hold"]
    sentences = [sentence for _, sentence, _ in found]
    assert "They choose different options for that decision" in sentences
    assert all(sentence and not sentence.endswith(".") for sentence in sentences)


def test_headline_picks_the_most_specific_reason():
    assert rules.headline(answers(different_choice=0.9, reverses=0.6)) == (
        "they choose different options for that decision"
    )
    assert rules.headline(answers(status_conflict=0.8)).startswith("one treats it as done")


def test_headline_falls_back_to_the_general_reason():
    assert rules.headline(answers(cannot_both_hold=0.9)) == (
        "what they say cannot both be true at the same time"
    )


def test_a_pair_has_one_key_and_one_content_hash_whichever_way_round():
    assert rules.pair_key("Issue:2", "PullRequest:9") == rules.pair_key("PullRequest:9", "Issue:2")
    assert rules.pair_content_hash("x", "Issue:2", "y", "PullRequest:9") == rules.pair_content_hash(
        "y", "PullRequest:9", "x", "Issue:2"
    )


def test_the_content_hash_changes_when_either_side_does():
    before = rules.pair_content_hash("x", "Issue:2", "y", "PullRequest:9")
    assert before != rules.pair_content_hash("x!", "Issue:2", "y", "PullRequest:9")
    assert before != rules.pair_content_hash("x", "Issue:2", "y!", "PullRequest:9")
