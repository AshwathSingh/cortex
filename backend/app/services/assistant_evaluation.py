"""Read-only keyword/graph comparison against human-labelled retrieval cases.

Metrics measure annotated evidence coverage, not whether generated prose is true.
No graph writes or model inference occur unless a caller supplies an answerer.
"""
from collections.abc import Callable
from statistics import mean
from time import perf_counter
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.assistant import AssistantAnswer
from app.services.assistant_evidence import AssistantEvidence


class EvaluationCase(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str = Field(min_length=1, max_length=100)
    workspace_id: uuid.UUID
    question: str = Field(min_length=1, max_length=4000)
    relevant_node_keys: list[str]
    distractor_node_keys: list[str] = Field(default_factory=list)
    # Edges retain their stored direction; list order is the discovery path.
    expected_paths: dict[str, list[tuple[str, str, str]]] = Field(default_factory=dict)
    expected_answer_terms: list[str] = Field(default_factory=list)

    @field_validator('relevant_node_keys', 'distractor_node_keys')
    @classmethod
    def distinct_keys(cls, keys):
        if len(keys) != len(set(keys)):
            raise ValueError('Node keys must be distinct')
        return keys


class EvaluationCorpus(BaseModel):
    model_config = ConfigDict(extra='forbid')
    cases: list[EvaluationCase] = Field(min_length=1, max_length=200)

    @field_validator('cases')
    @classmethod
    def unique_cases(cls, cases):
        if len({case.id for case in cases}) != len(cases):
            raise ValueError('Case IDs must be unique')
        for case in cases:
            if set(case.relevant_node_keys) & set(case.distractor_node_keys):
                raise ValueError('Relevant and distractor keys must not overlap')
        return cases


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _continuous_path(item: AssistantEvidence, seeds: set[str]) -> bool:
    if not item.path:
        return item.node_key in seeds
    for seed in seeds:
        current = seed
        visited = {seed}
        for edge in item.path:
            source, target = edge.get('source'), edge.get('target')
            if current == source:
                current = target
            elif current == target:
                current = source
            else:
                break
            if current in visited:
                break
            visited.add(current)
        else:
            if current == item.node_key and len(item.path) <= 2:
                return True
    return False


def score_evidence(case: EvaluationCase, evidence: tuple[AssistantEvidence, ...],
                   seeds: set[str]) -> dict:
    found = {item.node_key for item in evidence}
    relevant = set(case.relevant_node_keys)
    distractors = set(case.distractor_node_keys)
    expected = case.expected_paths
    by_key = {item.node_key: item for item in evidence}
    matched_paths = sum(
        key in by_key and [(edge['source'], edge['target'], edge['type'])
                           for edge in by_key[key].path] == path
        for key, path in expected.items())
    return {
        'node_keys': sorted(found),
        'relevant_found': sorted(found & relevant),
        'missing_relevant': sorted(relevant - found),
        'evidence_recall': _ratio(len(found & relevant), len(relevant)),
        'evidence_precision': _ratio(len(found & relevant), len(found)),
        'distractor_rate': _ratio(len(found & distractors), len(found)),
        'unknown_question_abstained': not found if not relevant else None,
        'path_continuity_accuracy': _ratio(sum(_continuous_path(item, seeds) for item in evidence), len(evidence)),
        # Missing annotated paths count as failures, so a flat search cannot
        # receive perfect path accuracy merely by returning no paths.
        'expected_path_accuracy': _ratio(matched_paths, len(expected)),
    }


def evaluate(corpus: EvaluationCorpus, retriever_factory: Callable,
             *, clock=perf_counter, answerer: Callable | None = None) -> dict:
    """Stable case ordering and JSON structure; latency/model output may vary.
    Single-sample timings are diagnostic, not a statistical benchmark; mode
    order alternates per case to reduce consistently favoring the second mode.

    factory(bool) returns a retriever; answerer(case, evidence) is opt-in and
    returns AssistantAnswer. It receives exactly the measured retrieved context.
    """
    results = []
    for index, case in enumerate(sorted(corpus.cases, key=lambda case: case.id)):
        runs = {}
        modes = [('keyword', False), ('graph', True)]
        for mode, expand in modes if index % 2 == 0 else reversed(modes):
            start = clock()
            evidence = retriever_factory(expand).retrieve(case.workspace_id, case.question)
            elapsed = max(0, clock() - start) * 1000
            seeds = {item.node_key for item in evidence if not item.path}
            metrics = score_evidence(case, evidence, seeds)
            metrics['retrieval_ms'] = round(elapsed, 3)
            if answerer:
                start = clock()
                answer = answerer(case, evidence)
                cited = {citation.node_key for citation in answer.citations if citation.node_key}
                relevant = set(case.relevant_node_keys)
                terms = case.expected_answer_terms
                metrics['answer'] = {
                    'text': answer.answer,
                    'cited_node_keys': sorted(cited),
                    'relevant_citation_recall': _ratio(len(cited & relevant), len(relevant)),
                    'citation_precision': _ratio(len(cited & relevant), len(cited)),
                    'expected_term_coverage': _ratio(sum(term.casefold() in answer.answer.casefold() for term in terms), len(terms)),
                    'citation_free_abstention': not cited if not relevant else None,
                    'latency_ms': round(max(0, clock() - start) * 1000, 3),
                }
            runs[mode] = metrics
        results.append({'id': case.id, 'question': case.question,
                        'runs': {mode: runs[mode] for mode in ('keyword', 'graph')}})
    aggregates = {}
    for mode in ('keyword', 'graph'):
        aggregates[mode] = {}
        for metric in ('evidence_recall', 'evidence_precision', 'distractor_rate',
                       'path_continuity_accuracy', 'expected_path_accuracy',
                       'unknown_question_abstained', 'retrieval_ms'):
            values = [row['runs'][mode][metric] for row in results if row['runs'][mode][metric] is not None]
            aggregates[mode][metric] = mean(values) if values else None
    return {'schema_version': 1, 'inference_enabled': answerer is not None,
            'case_count': len(results), 'aggregate': aggregates, 'cases': results}


def inspect_workspace_readiness(driver, workspace_ids) -> list[dict]:
    """One scoped read per workspace; edge counts explain absent traversal gains."""
    from neo4j import unit_of_work
    from app.services.assistant_evidence import ARTIFACT_LABELS
    from app.graph.queries import active_edge

    @unit_of_work(timeout=10)
    def inspect(tx, workspace):
        counts = tx.run(f'''
            MATCH (source)-[r]->(target)
            WHERE source.workspace_id = $workspace AND target.workspace_id = $workspace
            RETURN type(r) AS type, count(*) AS total,
                   count(CASE WHEN {active_edge('r')}
                     AND type(r) IN ['SECTION_OF', 'REPLY_TO', 'MANUAL_RELATIONSHIP', 'AGENT_RELATIONSHIP']
                     AND any(label IN labels(source) WHERE label IN $labels)
                     AND any(label IN labels(target) WHERE label IN $labels)
                     AND coalesce(r.workspace_id, $workspace) = $workspace
                   THEN 1 END) AS traversable
            ORDER BY type
        ''', workspace=workspace, labels=list(ARTIFACT_LABELS)).data()
        return {'workspace_id': workspace,
                'edges_by_type': {row['type']: row['total'] for row in counts},
                'active_traversable_edges': sum(row['traversable'] for row in counts)}

    with driver.session() as session:
        return [session.execute_read(inspect, str(workspace))
                for workspace in sorted(set(workspace_ids), key=str)]
