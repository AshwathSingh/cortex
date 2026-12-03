import asyncio
import json
import uuid

import httpx
import pytest
from neo4j.exceptions import ServiceUnavailable
from pydantic import ValidationError

from app.api.assistant import get_assistant_provider
from app.config import Settings, settings
from app.services.assistant import AssistantMessage, AssistantProviderError, PlaceholderAssistantProvider
from app.services.assistant_evidence import AssistantEvidence
from app.services.ollama_assistant import (
    MAX_CONTEXT_CHARS, MAX_HISTORY_CHARS, NO_EVIDENCE, NO_READABLE_EVIDENCE, UNSUPPORTED_EVIDENCE, OllamaAssistantProvider, bounded_evidence, bounded_history, quote_options, model_context, model_path,
)

WORKSPACE = uuid.UUID('ccccccc0-0000-4000-8000-00000000c0de')
EVIDENCE = (AssistantEvidence('E1', 'Issue:42', 'OAuth decision', 'Use PKCE for browser login.'),)


class Retriever:
    def __init__(self, evidence=EVIDENCE):
        self.evidence = evidence
        self.calls = []

    def retrieve(self, workspace_id, question):
        self.calls.append((workspace_id, question))
        return self.evidence


def model_response(**changes):
    ids = changes.pop('citation_ids', ['E1'])
    content = {
        'supporting_evidence': [{'citation_id': key, 'quote': 'Use PKCE for browser login.'} for key in ids],
    }
    content.update(changes)
    return {'done': True, 'message': {'content': json.dumps(content)}}


def run(handler, *, retriever=None, question='Why PKCE?', history=(), synthesis=None, check=None):
    def stages(request):
        schema = json.loads(request.content)['format']['properties']
        if 'paragraphs' in schema:
            return synthesis(request) if synthesis else httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'The documented approach is to use PKCE for browser login.', 'citation_ids': ['E1']}]})}})
        if 'supported' in schema:
            return check(request) if check else httpx.Response(200, json={'done': True, 'message': {'content': '{"supported": true}'}})
        return handler(request)
    provider = OllamaAssistantProvider(retriever or Retriever(), base_url='http://localhost:11434',
        model='llama2:latest', timeout_seconds=30, transport=httpx.MockTransport(stages))
    return asyncio.run(provider.answer(workspace_id=WORKSPACE, question=question, history=history))


def test_ollama_request_and_server_owned_citations():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=model_response(citation_ids=['E1', 'E1']))
    retriever = Retriever()
    result = run(handler, retriever=retriever)
    assert retriever.calls == [(WORKSPACE, 'Why PKCE?')]
    assert result.citations[0].id == 'E1'
    assert result.citations[0].node_key == 'Issue:42'
    assert result.citations[0].label == 'OAuth decision'
    assert len(result.citations) == 1
    payload = json.loads(requests[0].content)
    assert str(requests[0].url) == 'http://localhost:11434/api/chat'
    assert payload['model'] == 'llama2:latest'
    assert payload['stream'] is False
    choices = payload['format']['properties']['supporting_evidence']['items']['anyOf']
    assert choices[0]['properties']['citation_id']['const'] == 'E1'
    assert 'Use PKCE for browser login.' in choices[0]['properties']['quote']['enum']
    assert payload['format']['$defs']['SupportingEvidence']['properties']['citation_id']['enum'] == ['E1']
    assert 'OAuth decision' in payload['messages'][-1]['content']
    assert 'Why PKCE?' in payload['messages'][-1]['content']
    assert payload['think'] is False


def test_no_evidence_skips_the_model_entirely():
    def fail(request):
        raise AssertionError('No model request expected')
    result = run(fail, retriever=Retriever(()))
    assert result.answer == NO_EVIDENCE
    assert result.citations == ()


def test_feature_authorship_offers_observed_graph_facts_instead_of_feature_boilerplate():
    fact='Indexed authorship: Queue implementation was authored by GitHub account queue-dev.'
    source=AssistantEvidence('E1','PullRequest:7','Queue implementation','Implements the queue.',graph_facts=(fact,))
    assert quote_options(source,'Who implemented the queue?') == [fact]
    assert quote_options(AssistantEvidence('E2','Issue:8','Queue','Implements the queue.'),'Who implemented the queue?') == []
    answer=run(lambda request:httpx.Response(200,json=model_response(supporting_evidence=[{'citation_id':'E1','quote':fact}])),
        retriever=Retriever((source,)),question='Who implemented the queue?',
        synthesis=lambda request:httpx.Response(200,json={'done':True,'message':{'content':json.dumps({'paragraphs':[
            {'text':'GitHub account queue-dev authored the Queue implementation PR. This does not establish sole ownership.','citation_ids':['E1']}]})}}))
    assert answer.citations[0].node_key=='PullRequest:7'
    assert answer.citations[0].description==fact


def test_fabricated_authorship_fact_is_rejected():
    source=AssistantEvidence('E1','PullRequest:7','Queue implementation','Implements the queue.',
        graph_facts=('Indexed authorship: Queue implementation was authored by GitHub account queue-dev.',))
    with pytest.raises(AssistantProviderError):
        run(lambda request:httpx.Response(200,json=model_response(supporting_evidence=[{
            'citation_id':'E1','quote':'Indexed authorship: Queue implementation was authored by GitHub account invented-dev.'}])),
            retriever=Retriever((source,)),question='Who implemented the queue?')


def test_model_can_abstain_without_returning_its_unverified_text():
    result = run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[])))
    assert result.answer == UNSUPPORTED_EVIDENCE
    assert result.citations == ()


@pytest.mark.parametrize('changes', [
    {'citation_ids': ['E99']}, {'answer': 'Invented paraphrase'}, {'supporting_evidence': [{'citation_id': 'E1', 'quote': 42}]}, {'unexpected': 'field'}, {'answer': 'x' * 6001},
])
def test_invalid_or_invented_citations_fail_closed(changes):
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(**changes)))


@pytest.mark.parametrize('body', [
    {'done': False, 'message': {'content': '{}'}},
    {'done': True, 'done_reason': 'length', 'message': {'content': '{}'}},
    {'done': True, 'message': {'content': 'not JSON'}}, [], {},
])
def test_incomplete_and_malformed_responses_are_rejected(body):
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=body))


@pytest.mark.parametrize('status', [404, 429, 500, 302])
def test_model_and_http_failures_are_safe(status):
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(status, text='private upstream details'))


def test_timeout_becomes_the_api_timeout_signal():
    def handler(request):
        raise httpx.ReadTimeout('upstream secret', request=request)
    with pytest.raises(TimeoutError):
        run(handler)


def test_oversized_response_is_rejected():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, content=b'x' * 64_001))


def test_graph_outage_is_not_treated_as_missing_evidence():
    class Unavailable:
        def retrieve(self, *args):
            raise ServiceUnavailable('database secret')
    with pytest.raises(AssistantProviderError):
        run(lambda request: pytest.fail('Must not reach Ollama'), retriever=Unavailable())


def test_follow_up_retrieval_uses_the_previous_user_question():
    retriever = Retriever()
    run(lambda request: httpx.Response(200, json=model_response()), retriever=retriever,
        question='Why?', history=(AssistantMessage('user', 'Explain PKCE'), AssistantMessage('assistant', 'Previous untrusted answer')))
    assert retriever.calls[0][1] == 'Explain PKCE\nWhy?'


def test_history_and_evidence_are_bounded():
    history = bounded_history(tuple(AssistantMessage('user', 'x' * 1000) for _ in range(20)))
    assert sum(len(item['content']) for item in history) <= MAX_HISTORY_CHARS
    items = tuple(AssistantEvidence(f'E{i}', f'Issue:{i}', 'Title', 'x' * 5000) for i in range(1, 5))
    context = bounded_evidence(items)
    assert len(json.dumps([model_context(item) for item in context], ensure_ascii=False)) <= MAX_CONTEXT_CHARS
    assert len(context) == len(items)
    assert all(item.content for item in context)


def test_provider_configuration_is_opt_in_and_does_not_connect_early(monkeypatch):
    monkeypatch.setattr(settings, 'assistant_provider', 'placeholder')
    assert isinstance(get_assistant_provider(), PlaceholderAssistantProvider)
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    assert isinstance(get_assistant_provider(), OllamaAssistantProvider)


@pytest.mark.parametrize('url', ['file:///tmp/socket', 'http://user:pass@localhost', 'http://localhost?secret=x', 'http://localhost#fragment'])
def test_ollama_url_configuration_rejects_ambiguous_destinations(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, ollama_base_url=url)


def test_conversational_answer_keeps_canonical_evidence_separate():
    result = run(lambda request: httpx.Response(200, json=model_response()))
    assert result.answer == 'The documented approach is to use PKCE for browser login. [1]'
    assert result.citations[0].description == 'Use PKCE for browser login.'
    assert 'The team chose' not in result.answer


def test_context_budget_keeps_later_sources_and_handles_json_escaping():
    items = tuple(AssistantEvidence(f'E{i}', f'Issue:{i}', 'Title', '\n"quoted"\n' * 1000) for i in range(1, 5))
    result = bounded_evidence(items)
    assert [item.citation_id for item in result] == ['E1', 'E2', 'E3', 'E4']
    assert all(item.content for item in result)
    assert len(json.dumps([model_context(item) for item in result], ensure_ascii=False)) <= MAX_CONTEXT_CHARS


def test_invented_supporting_quote_is_rejected():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{
            'citation_id': 'E1', 'quote': 'Use a private owner permission that was never documented.',
        }])))


def test_supporting_quote_accepts_markdown_and_whitespace_differences():
    result = run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{
        'citation_id': 'E1', 'quote': 'Use **PKCE** for\n browser login.',
    }])))
    assert result.citations[0].node_key == 'Issue:42'
    assert result.citations[0].description == 'Use PKCE for browser login.'
    assert '**PKCE**' not in result.answer


def test_empty_markdown_is_not_a_supporting_quote():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{
            'citation_id': 'E1', 'quote': '**__``**',
        }])))


def test_quote_in_omitted_provider_section_is_not_accepted_from_history():
    evidence = AssistantEvidence('E1', 'Issue:42', 'Chat setup', 'Slack tokens are encrypted.',
        source_content='Slack tokens are encrypted. Discord requires Message Content Intent.')
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{
            'citation_id': 'E1', 'quote': 'Discord requires Message Content Intent.',
        }])), retriever=Retriever((evidence,)))


def test_quote_cannot_splice_separate_filtered_source_passages():
    evidence = AssistantEvidence('E1', 'Issue:42', 'Chat setup', 'Slack supports channels. Tokens are encrypted.',
        source_content='Slack supports channels. Discord has different requirements. Tokens are encrypted.')
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{
            'citation_id': 'E1', 'quote': 'Slack supports channels. Tokens are encrypted.',
        }])), retriever=Retriever((evidence,)))


def test_excerpt_options_preserve_permission_qualifiers_in_long_sentences():
    sentence = 'The documented removal operation ' + 'requires careful workspace checks ' * 8 + 'and must keep at least one owner.'
    evidence = AssistantEvidence('E1', 'Issue:42', 'Removal policy', sentence)
    assert sentence in quote_options(evidence, 'removal')


def test_freeform_model_prose_is_not_accepted_in_excerpt_mode():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(answer='Slack needs a Discord setting.')))


def test_empty_sections_cannot_turn_relationship_json_into_source_text():
    relation = {"source": "DocumentSection:upload/a/1", "target": "Document:upload/a", "type": "SECTION_OF", "evidence": ""}
    evidence = AssistantEvidence('E1', 'DocumentSection:upload/a/1', 'Jev', '', relationships=(relation,))
    assert quote_options(evidence, 'How is Jev used?') == []
    result = run(lambda request: pytest.fail('Empty sections must not reach the model'), retriever=Retriever((evidence,)), question='How is Jev used?')
    assert result.answer == NO_READABLE_EVIDENCE
    assert not result.citations
    assert 'SECTION_OF' not in result.answer


def test_metadata_cannot_be_selected_as_a_quote_even_when_real_text_exists():
    relation = {"source": "Issue:42", "target": "Document:1", "type": "SECTION_OF"}
    evidence = AssistantEvidence('E1', 'Issue:42', 'OAuth decision', 'Use PKCE for browser login.', relationships=(relation,))
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{'citation_id': 'E1', 'quote': json.dumps(relation)}])), retriever=Retriever((evidence,)))


def test_unknown_explanation_citations_are_rejected():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response()), synthesis=lambda request: httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'Unsupported detail.', 'citation_ids': ['E99']}]})}}))


def test_rejected_explanation_does_not_present_related_quotes_as_an_answer():
    result = run(lambda request: httpx.Response(200, json=model_response()),
        synthesis=lambda request: httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'Only owners can use browser login.', 'citation_ids': ['E1']}]})}}),
        check=lambda request: httpx.Response(200, json={'done': True, 'message': {'content': '{"supported": false}'}}))
    assert 'Only owners' not in result.answer
    assert result.answer == UNSUPPORTED_EVIDENCE
    assert result.citations == ()


def test_html_source_is_cleaned_before_selection_and_stays_verifiable():
    evidence = AssistantEvidence('E1', 'Issue:42', 'OAuth decision',
        '<h1>OAuth decision</h1><p>Use <strong>PKCE</strong> for browser login.</p>',
        source_content='<h1>OAuth decision</h1><p>Use <strong>PKCE</strong> for browser login.</p>')
    requests = []
    def selection(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=model_response())
    result = run(selection, retriever=Retriever((evidence,)))
    assert '<strong>' not in json.dumps(requests)
    assert result.citations[0].description == 'Use PKCE for browser login.'
    assert '<p>' not in result.answer


def test_numeric_fragment_is_not_an_offered_quotation():
    assert quote_options(AssistantEvidence('E1', 'Issue:42', 'Fragment', '3.2 Addi'), 'sprints') == []


def test_contributor_question_offers_roster_and_workload_not_sprint_feature_boilerplate():
    roster = 'Sprint 3 Team Members: Ada Jones and Grace Smith.'
    goal = 'Sprint 3 delivers an assistant and a dashboard.'
    evidence = AssistantEvidence('E1', 'DocumentSection:plan/0', 'Sprint plan', goal + ' ' + roster)
    assert quote_options(evidence, 'Who worked on this project, including which sprints?') == [roster]


def test_markdown_roster_keeps_names_with_the_heading_that_identifies_them():
    evidence = AssistantEvidence('E1', 'DocumentSection:plan/0', 'Sprint plan',
        '## Team members\n- Ada Jones\n- Grace Smith\n\n## Sprint goals\nBuild a dashboard.')
    assert quote_options(evidence, 'Who worked on this project?') == ['Team members\n- Ada Jones\n- Grace Smith']


def test_raw_html_in_generated_answer_is_rejected_even_with_known_citation():
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response()),
            synthesis=lambda request: httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({
                'paragraphs': [{'text': '<p>Use PKCE for browser login.</p>', 'citation_ids': ['E1']}]})}}))


def test_previous_model_answers_do_not_change_evidence_selection_context():
    requests = []
    def selection(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json=model_response())
    run(selection, history=(AssistantMessage('assistant', 'PRIVATE_UNSUPPORTED_HISTORY'),))
    assert 'PRIVATE_UNSUPPORTED_HISTORY' not in json.dumps(requests)


def test_link_origin_and_semantics_reach_selection_synthesis_and_checker():
    edge={'source':'Issue:42','target':'Issue:7','source_title':'OAuth','target_title':'Identity service',
          'type':'DEPENDS_ON','origin':'agent','confidence':'0.99','evidence':'A suggested dependency'}
    source=AssistantEvidence('E1','Issue:42','OAuth decision','Use PKCE for browser login.',relationships=(edge,))
    requests=[]
    def capture(request):
        payload=json.loads(request.content);requests.append(payload)
        props=payload['format']['properties']
        if 'supporting_evidence' in props: return httpx.Response(200,json=model_response())
        if 'supported' in props: return httpx.Response(200,json={'done':True,'message':{'content':'{"supported":true}'}})
        return httpx.Response(200,json={'done':True,'message':{'content':json.dumps({'paragraphs':[{
            'text':'Use PKCE for browser login.','citation_ids':['E1']}]})}})
    run(capture,retriever=Retriever((source,)),synthesis=capture,check=capture)
    assert len(requests)==3
    for payload in requests:
        assert 'source depends on target' in payload['messages'][0]['content']
        assert 'Agent-origin links remain inferred' in payload['messages'][0]['content']
        user=json.loads(payload['messages'][-1]['content']) if 'supporting_evidence' not in payload['format']['properties'] else None
        if user is not None:
            assert user['source_quotations'][0]['relationships'][0]['origin']=='agent'
    assert '"origin": "agent"' in requests[0]['messages'][-1]['content']


@pytest.mark.parametrize('repaired', [False, True])
def test_graph_answer_has_at_most_one_verified_repair_and_server_owned_inference_disclosure(repaired):
    edge={'source':'PullRequest:7','target':'Issue:42','type':'DECIDED_IN','origin':'agent'}
    source=AssistantEvidence('E1','Issue:42','OAuth decision','Use PKCE for browser login.',path=(edge,))
    drafts=[]; checks=[]
    def synthesize(request):
        payload=json.loads(request.content);drafts.append(payload)
        text='Only owners can use browser login.' if len(drafts)==1 else 'Use PKCE for browser login.'
        return httpx.Response(200,json={'done':True,'message':{'content':json.dumps({'paragraphs':[{
            'text':text,'citation_ids':['E1']}]})}})
    def check(request):
        payload=json.loads(json.loads(request.content)['messages'][-1]['content']);checks.append(payload)
        return httpx.Response(200,json={'done':True,'message':{'content':json.dumps({'supported':len(checks)==2 and repaired})}})
    answer=run(lambda request:httpx.Response(200,json=model_response()),retriever=Retriever((source,)),
        synthesis=synthesize,check=check)
    assert len(drafts)==len(checks)==2
    assert all('inferred link' in item['proposed_answer']['paragraphs'][0]['text'] for item in checks)
    repair_data=json.loads(drafts[1]['messages'][-1]['content'])
    assert repair_data['source_quotations'][0]['discovery_link_inferred'] is True
    assert 'graph_path' not in repair_data['source_quotations'][0]
    assert 'Only owners' not in answer.answer
    if repaired:
        assert 'inferred link' in answer.answer and 'PKCE' in answer.answer
    else:
        assert answer.answer==UNSUPPORTED_EVIDENCE and not answer.citations


def test_reason_question_does_not_replace_explanatory_text_with_a_recorded_link():
    quote='The decision was to retry because a transient outage could lose an event.'
    source=AssistantEvidence('E1','Issue:42','Decision',quote,
        graph_facts=('Indexed graph link (agent-inferred): "Worker" --DECIDED_IN--> "Decision".',))
    assert quote_options(source,'Why did Horizon change?') == [quote]


def test_extractive_repair_cannot_sneak_in_an_unverified_paraphrase():
    edge={'source':'PullRequest:7','target':'Issue:42','type':'DECIDED_IN','origin':'agent'}
    source=AssistantEvidence('E1','Issue:42','OAuth decision','Use PKCE for browser login.',path=(edge,))
    checks=[]
    def bad_draft(request):
        return httpx.Response(200,json={'done':True,'message':{'content':json.dumps({'paragraphs':[{
            'text':'Only owners can use browser login.','citation_ids':['E1']}]})}})
    def check(request):
        checks.append(request)
        return httpx.Response(200,json={'done':True,'message':{'content':'{"supported":false}'}})
    answer=run(lambda request:httpx.Response(200,json=model_response()),retriever=Retriever((source,)),
        synthesis=bad_draft,check=check)
    assert answer.answer==UNSUPPORTED_EVIDENCE and not answer.citations
    assert len(checks)==1  # Repair rejected in code before calling the model checker.


def test_dense_graph_metadata_preserves_source_text_and_citation_paths_within_budget():
    edge={'source':'Issue:1','target':'Issue:2','source_title':'A'*80,'target_title':'B'*80,
          'type':'DECIDED_IN','origin':'agent','confidence':'0.99','evidence':'Reason. '*30}
    fact='Indexed graph link (agent-inferred): "'+'A'*80+'" --DECIDED_IN--> "'+'B'*80+'".'
    sources=tuple(AssistantEvidence(f'E{i}',f'Issue:{i}','Title'*40,'Readable decision text. '*200,
        path=(edge,edge),relationships=(edge,edge),graph_facts=(fact,fact)) for i in range(8))
    items=bounded_evidence(sources)
    assert len(items)==8
    assert all(len(item.content)>=200 for item in items)
    assert all(item.path==(edge,edge) for item in items)
    assert len(json.dumps([model_context(item) for item in items],ensure_ascii=False))<=MAX_CONTEXT_CHARS


def test_how_question_includes_operational_context_beyond_an_introductory_quote():
    intro = 'Jev evaluates candidate relationships between project artifacts.'
    detail = 'The Connection Agent sends candidate pairs to Jev for review.'
    evidence = AssistantEvidence('E1', 'DocumentSection:test/1', 'Jev', intro + ' ' + detail)
    drafts = []
    def draft(request):
        drafts.append(json.loads(json.loads(request.content)['messages'][-1]['content']))
        return httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'The Connection Agent sends candidate pairs to Jev for review.', 'citation_ids': ['E1']}]})}})
    run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{'citation_id': 'E1', 'quote': intro}])),
        retriever=Retriever((evidence,)), question='How is Jev used?', synthesis=draft)
    assert detail in drafts[0]['source_quotations'][0]['quotations']


def test_expanded_source_path_reaches_synthesis_check_and_citation_without_becoming_a_quote():
    path = ({'source': 'PullRequest:7', 'target': 'Issue:42', 'type': 'IMPLEMENTS', 'origin': 'agent', 'evidence': 'Suggested association'},)
    evidence = AssistantEvidence('E1', 'Issue:42', 'OAuth decision', 'Use PKCE for browser login.', path=path)
    requests = []
    def draft(request):
        requests.append(json.loads(json.loads(request.content)['messages'][-1]['content']))
        return httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'Use PKCE for browser login.', 'citation_ids': ['E1']}]})}})
    def check(request):
        requests.append(json.loads(json.loads(request.content)['messages'][-1]['content']))
        return httpx.Response(200, json={'done': True, 'message': {'content': '{"supported": true}'}})
    result = run(lambda request: httpx.Response(200, json=model_response()), retriever=Retriever((evidence,)), synthesis=draft, check=check)
    assert all(payload['source_quotations'][0]['graph_path'] == model_path(evidence) for payload in requests)
    assert result.citations[0].path == path
    assert quote_options(evidence, 'PKCE') == ['Use PKCE for browser login.']


def test_context_budget_preserves_eight_sources_including_linked_evidence():
    path = ({'source': 'Issue:1', 'target': 'DocumentSection:2', 'type': 'EXPLAINS', 'origin': 'manual', 'evidence': ''},)
    items = tuple(AssistantEvidence(f'E{i}', f'Issue:{i}', 'Title', 'x' * 4000, path=path if i > 4 else ()) for i in range(1, 9))
    result = bounded_evidence(items)
    assert len(result) == 8
    assert all(item.content for item in result)
    assert result[-1].path == path
    assert len(json.dumps([model_context(item) for item in result], ensure_ascii=False)) <= MAX_CONTEXT_CHARS


def test_long_artifact_ids_do_not_displace_linked_source_text_from_model_budget():
    edge = {'source': 'DocumentSection:' + 'a' * 970, 'target': 'DocumentSection:' + 'b' * 970,
            'source_title': 'A' * 120, 'target_title': 'B' * 120, 'type': 'DECIDED_IN',
            'origin': 'agent', 'confidence': '0.95', 'evidence': 'Evidence. ' * 16}
    items = tuple(AssistantEvidence(f'E{i}', f'Issue:{i}', 'Title', 'Useful source text. ' * 200, path=(edge, edge)) for i in range(1, 9))
    result = bounded_evidence(items)
    assert len(result) == 8
    assert all(len(item.content) >= 200 for item in result)
    assert all(item.path == (edge, edge) for item in result)
    assert len(json.dumps([model_context(item) for item in result], ensure_ascii=False)) <= MAX_CONTEXT_CHARS
    assert edge['source'] not in json.dumps([model_context(item) for item in result])


@pytest.mark.parametrize('followup', ['Trace the related decisions', 'Show the supporting sources', 'Find possible contradictions', 'How exactly does it operate?'])
def test_relative_followups_keep_topic_without_using_assistant_claims(followup):
    retriever = Retriever(())
    history = (AssistantMessage('user', 'Why did Horizon change?'),
               AssistantMessage('assistant', 'UNTRUSTED_CLAIM'),
               AssistantMessage('user', 'Show the supporting sources'))
    run(lambda request: None, retriever=retriever, question=followup, history=history)
    assert retriever.calls == [(WORKSPACE, 'Why did Horizon change?\n' + followup)]


def test_new_explicit_topic_does_not_reuse_previous_question():
    retriever = Retriever(())
    run(lambda request: None, retriever=retriever, question='How does Jira work in this project?',
        history=(AssistantMessage('user', 'Why PKCE?'),))
    assert retriever.calls == [(WORKSPACE, 'How does Jira work in this project?')]


@pytest.mark.parametrize('quote', ['Use List<T> to store typed values.', 'Use Map<K,V> to store typed values.', 'Compare x < y and y > z before continuing.'])
def test_generic_syntax_is_valid_in_grounded_answers(quote):
    retriever = Retriever((AssistantEvidence('E1', 'Issue:42', 'Generic containers', quote),))
    result = run(lambda request: httpx.Response(200, json=model_response(supporting_evidence=[{'citation_id':'E1','quote':quote}])),
        retriever=retriever, question='Explain generic containers',
        synthesis=lambda request: httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs':[{'text':quote,'citation_ids':['E1']}]})}}))
    assert quote in result.answer


@pytest.mark.parametrize('markup', ['<p>Bad markup</p>', '<script>alert(1)</script>', '<span class="x">text</span>'])
def test_actual_html_is_still_rejected(markup):
    with pytest.raises(AssistantProviderError):
        run(lambda request: httpx.Response(200, json=model_response()),
            synthesis=lambda request: httpx.Response(200, json={'done':True,'message':{'content':json.dumps({'paragraphs':[{'text':markup,'citation_ids':['E1']}]})}}))
