"""Controlled comparisons: connected evidence must add value over flat search.

These fixtures deliberately keep the question's topic out of the answer-bearing
records. Only stored relationships can connect those passages to the topic.
"""
import asyncio
import os
import uuid

import pytest

from app.config import settings
from app.services.assistant_evidence import Neo4jEvidenceRetriever
from app.services.ollama_assistant import OllamaAssistantProvider
from tests.payloads import TEST_WORKSPACE_ID

QUESTION = 'Why did Horizon change?'
REASON = ('The decision was to retry delivery because a transient outage could '
          'otherwise discard an accepted event.')
SEED = 'Issue:38001'
IMPLEMENTATION = 'PullRequest:38002'
DECISION = 'DocumentSection:upload/graph-benefit/1'


@pytest.fixture
def linked_decision(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run('''
            CREATE (issue:Issue {workspace_id: $ws, id: 38001,
                title: 'Horizon', body: 'The requested adjustment is tracked here.'})
            CREATE (pr:PullRequest {workspace_id: $ws, id: 38002,
                title: 'Delivery worker', body: 'The worker now retries failed deliveries.'})
            CREATE (decision:DocumentSection {workspace_id: $ws,
                id: 'upload/graph-benefit/1', heading: 'Reliability decision', body: $reason})
            CREATE (unrelated:DocumentSection {workspace_id: $ws,
                id: 'upload/graph-benefit/unrelated', heading: 'A separate decision',
                body: 'The old dashboard was removed to lower storage costs.'})
            CREATE (pr)-[:MANUAL_RELATIONSHIP {relationship_type: 'IMPLEMENTS',
                evidence: 'This delivery worker implements the tracked adjustment.'}]->(issue)
            CREATE (pr)-[:AGENT_RELATIONSHIP {status: 'active',
                relationship_type: 'DECIDED_IN', confidence: 0.94,
                evidence: 'The delivery worker is based on the reliability decision.'}]->(decision)
        ''', ws=TEST_WORKSPACE_ID, reason=REASON).consume()
    return neo4j_driver


def retrieve(driver, *, expand_graph=True):
    return Neo4jEvidenceRetriever(lambda: driver, expand_graph=expand_graph).retrieve(
        uuid.UUID(TEST_WORKSPACE_ID), QUESTION)


@pytest.mark.integration
def test_two_hop_traversal_recovers_answer_flat_keyword_search_cannot_find(linked_decision):
    baseline = retrieve(linked_decision, expand_graph=False)
    expanded = retrieve(linked_decision)

    assert [item.node_key for item in baseline] == [SEED]
    assert REASON not in '\n'.join(item.content for item in baseline)
    assert {item.node_key for item in expanded} == {SEED, IMPLEMENTATION, DECISION}
    answer_source = next(item for item in expanded if item.node_key == DECISION)
    assert answer_source.content == REASON
    # Two source records have no lexical topic match: their relationship is what
    # made their content available, not a larger arbitrary search sample.
    assert all('horizon' not in item.content.casefold() for item in expanded)


@pytest.mark.integration
def test_two_hop_provenance_preserves_stored_direction_and_inferred_origin(linked_decision):
    decision = next(item for item in retrieve(linked_decision) if item.node_key == DECISION)
    assert [(edge['source'], edge['target'], edge['type']) for edge in decision.path] == [
        (IMPLEMENTATION, SEED, 'IMPLEMENTS'),
        (IMPLEMENTATION, DECISION, 'DECIDED_IN'),
    ]
    assert decision.path[1]['origin'] == 'agent'
    assert float(decision.path[1]['confidence']) == pytest.approx(0.94)
    assert all(edge['evidence'] for edge in decision.path)


@pytest.mark.integration
def test_disconnecting_answer_source_removes_it_from_graph_retrieval(linked_decision):
    assert DECISION in {item.node_key for item in retrieve(linked_decision)}
    with linked_decision.session() as session:
        session.run('''MATCH (n:DocumentSection {workspace_id: $ws,
            id: 'upload/graph-benefit/1'})<-[r:AGENT_RELATIONSHIP]-() DELETE r''',
            ws=TEST_WORKSPACE_ID).consume()
    assert DECISION not in {item.node_key for item in retrieve(linked_decision)}
    assert DECISION not in {item.node_key for item in retrieve(linked_decision, expand_graph=False)}


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1',
                    reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
def test_live_answer_uses_reason_discovered_through_two_graph_hops(linked_decision):
    provider = OllamaAssistantProvider(
        Neo4jEvidenceRetriever(lambda: linked_decision),
        base_url=settings.ollama_base_url, model=settings.ollama_model,
        timeout_seconds=90,
    )
    answer = asyncio.run(provider.answer(workspace_id=uuid.UUID(TEST_WORKSPACE_ID),
                                        question=QUESTION, history=()))
    assert 'outage' in answer.answer.casefold(), answer.answer
    assert 'inferred link' in answer.answer.casefold(), answer.answer
    assert any(citation.node_key == DECISION for citation in answer.citations)
    assert 'storage costs' not in answer.answer.casefold()


@pytest.mark.integration
def test_curated_corpus_compares_decisions_prs_threads_distractors_and_unknowns(linked_decision):
    from app.services.assistant_evaluation import EvaluationCase, EvaluationCorpus, evaluate
    with linked_decision.session() as session:
        session.run('''
            CREATE (root:Message {workspace_id: $ws, id: 'slack/eval/root',
                title: 'Beacon', body: 'The recovery approach is discussed in this thread.'})
            CREATE (reply:Message {workspace_id: $ws, id: 'slack/eval/reply',
                body: 'Use a per-channel cursor to resume after an interruption.'})
            CREATE (reply)-[:REPLY_TO]->(root)
        ''', ws=TEST_WORKSPACE_ID).consume()
    def labelled(id, question, relevant, **kwargs):
        return EvaluationCase(id=id, workspace_id=uuid.UUID(TEST_WORKSPACE_ID),
                              question=question, relevant_node_keys=relevant, **kwargs)
    distractor = 'DocumentSection:upload/graph-benefit/unrelated'
    corpus = EvaluationCorpus(cases=[
        labelled('decision', QUESTION, [SEED, IMPLEMENTATION, DECISION],
                 distractor_node_keys=[distractor], expected_paths={DECISION: [
                     (IMPLEMENTATION, SEED, 'IMPLEMENTS'),
                     (IMPLEMENTATION, DECISION, 'DECIDED_IN')]}),
        labelled('implementation', 'How does the Delivery worker work?', [SEED, IMPLEMENTATION, DECISION],
                 distractor_node_keys=[distractor]),
        labelled('thread', 'How does Beacon work?', ['Message:slack/eval/root', 'Message:slack/eval/reply'],
                 expected_paths={'Message:slack/eval/reply': [
                     ('Message:slack/eval/reply', 'Message:slack/eval/root', 'REPLY_TO')]}),
        labelled('separate', 'Why was the dashboard removed?', [distractor],
                 distractor_node_keys=[DECISION]),
        labelled('unknown', 'Explain unobtainium', []),
    ])
    result = evaluate(corpus, lambda expand: Neo4jEvidenceRetriever(
        lambda: linked_decision, expand_graph=expand))
    report_path = os.environ.get('CORTEX_EVALUATION_REPORT')
    if report_path:
        import json
        from pathlib import Path
        Path(report_path).write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    assert result['case_count'] == 5
    assert result['aggregate']['graph']['evidence_recall'] == 1
    assert result['aggregate']['keyword']['evidence_recall'] < 1
    assert result['aggregate']['graph']['distractor_rate'] == 0
    assert result['aggregate']['graph']['expected_path_accuracy'] == 1
    unknown = next(case for case in result['cases'] if case['id'] == 'unknown')
    assert unknown['runs']['graph']['unknown_question_abstained'] is True


@pytest.mark.integration
def test_readiness_counts_only_active_content_bridges(linked_decision):
    from app.services.assistant_evaluation import inspect_workspace_readiness
    with linked_decision.session() as session:
        session.run('''MATCH (issue:Issue {workspace_id: $ws, id: 38001})
            CREATE (author:Author {workspace_id: $ws, id: 38004})
            CREATE (author)-[:AUTHORED]->(issue)
            CREATE (issue)-[:AGENT_RELATIONSHIP {status: 'rejected'}]->(author)
        ''', ws=TEST_WORKSPACE_ID).consume()
    result = inspect_workspace_readiness(linked_decision, [uuid.UUID(TEST_WORKSPACE_ID)])
    assert result[0]['active_traversable_edges'] == 2
    assert result[0]['edges_by_type'] == {
        'AGENT_RELATIONSHIP': 2, 'AUTHORED': 1, 'MANUAL_RELATIONSHIP': 1}
