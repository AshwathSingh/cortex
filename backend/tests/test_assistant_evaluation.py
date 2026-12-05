import uuid

import pytest
from pydantic import ValidationError

from app.services.assistant import AssistantAnswer, AssistantCitation
from app.services.assistant_evaluation import EvaluationCase, EvaluationCorpus, evaluate, score_evidence
from app.services.assistant_evidence import AssistantEvidence
from tests.payloads import TEST_WORKSPACE_ID


def case(**overrides):
    return EvaluationCase(id='case', workspace_id=uuid.UUID(TEST_WORKSPACE_ID),
                          question='Why Horizon?', relevant_node_keys=['Issue:1', 'Document:2'], **overrides)


def test_comparison_records_expected_graph_gain_and_latency_without_inference():
    seed = AssistantEvidence('E1', 'Issue:1', 'Horizon', 'Tracked adjustment.')
    linked = AssistantEvidence('E2', 'Document:2', 'Decision', 'Retries prevent loss.', path=(
        {'source': 'Document:2', 'target': 'Issue:1', 'type': 'DECIDED_IN'},))
    class Retriever:
        def __init__(self, graph):
            self.graph = graph
        def retrieve(self, workspace_id, question):
            return (seed, linked) if self.graph else (seed,)
    ticks = iter([0, .1, 1, 1.2])
    corpus = EvaluationCorpus(cases=[case(expected_paths={
        'Document:2': [('Document:2', 'Issue:1', 'DECIDED_IN')]})])
    report = evaluate(corpus, Retriever, clock=lambda: next(ticks))
    assert report['inference_enabled'] is False
    assert report['aggregate']['keyword']['evidence_recall'] == .5
    assert report['aggregate']['graph']['evidence_recall'] == 1
    assert report['aggregate']['graph']['expected_path_accuracy'] == 1
    assert report['aggregate']['keyword']['expected_path_accuracy'] == 0
    assert report['aggregate']['graph']['retrieval_ms'] == 200


def test_unknown_case_reports_empty_result_without_inventing_precision():
    unknown = EvaluationCase(id='unknown', workspace_id=uuid.UUID(TEST_WORKSPACE_ID),
                             question='Unindexed topic?', relevant_node_keys=[])
    metrics = score_evidence(unknown, (), set())
    assert metrics['evidence_recall'] is None
    assert metrics['evidence_precision'] is None
    assert metrics['unknown_question_abstained'] is True
    unrelated = AssistantEvidence('E1', 'Issue:9', 'Noise', 'Unrelated.')
    assert score_evidence(unknown, (unrelated,), {'Issue:9'})['unknown_question_abstained'] is False


def test_discontinuous_paths_and_distractors_are_counted():
    wrong_path = AssistantEvidence('E2', 'Document:2', 'Decision', 'Text', path=(
        {'source': 'Issue:8', 'target': 'Document:2', 'type': 'REFERENCES'},))
    metrics = score_evidence(case(distractor_node_keys=['Document:2']), (wrong_path,), {'Issue:1'})
    assert metrics['path_continuity_accuracy'] == 0
    assert metrics['distractor_rate'] == 1


def test_corpus_rejects_duplicate_ids_and_conflicting_labels():
    with pytest.raises(ValidationError):
        EvaluationCorpus(cases=[case(), case()])
    with pytest.raises(ValidationError):
        EvaluationCorpus(cases=[case(distractor_node_keys=['Issue:1'])])


def test_optional_answer_metrics_use_citations_and_terms_not_claimed_truth():
    class Retriever:
        def retrieve(self, workspace_id, question):
            return ()
    def answerer(case, evidence):
        return AssistantAnswer('Retry after an outage.', (AssistantCitation(
            id='E1', kind='graph', label='Decision', description='Retries prevent loss.', node_key='Document:2'),))
    report = evaluate(EvaluationCorpus(cases=[case(expected_answer_terms=['retry', 'outage'])]),
                      lambda expand: Retriever(), answerer=answerer)
    metrics = report['cases'][0]['runs']['graph']['answer']
    assert metrics['relevant_citation_recall'] == .5
    assert metrics['citation_precision'] == 1
    assert metrics['expected_term_coverage'] == 1
    assert report['inference_enabled'] is True


def test_case_order_and_output_are_stable_while_execution_order_alternates():
    calls = []
    class Retriever:
        def __init__(self, expand):
            self.expand = expand
        def retrieve(self, workspace_id, question):
            calls.append((question, self.expand))
            return ()
    corpus = EvaluationCorpus(cases=[
        EvaluationCase(id=id, workspace_id=uuid.UUID(TEST_WORKSPACE_ID),
                       question=id, relevant_node_keys=[]) for id in ('b', 'a')])
    report = evaluate(corpus, Retriever)
    assert calls == [('a', False), ('a', True), ('b', True), ('b', False)]
    assert [case['id'] for case in report['cases']] == ['a', 'b']
    assert all(list(case['runs']) == ['keyword', 'graph'] for case in report['cases'])
