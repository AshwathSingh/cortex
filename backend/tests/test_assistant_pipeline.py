"""API integration plus an explicitly enabled local Neo4j/Ollama smoke test."""

import json
import os

import httpx
import pytest

from app.api import assistant
from app.api.assistant import assistant_rate_limiter, get_assistant_provider
from app.api.graph import get_neo4j
from app.config import settings
from app.main import app
from app.models import Role
from app.services.assistant_evidence import AssistantEvidence
from app.services.ollama_assistant import OllamaAssistantProvider
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID

URL = f'/api/workspaces/{TEST_WORKSPACE_ID}/assistant/query'


@pytest.fixture(autouse=True)
def cleanup():
    assistant_rate_limiter.reset()
    yield
    app.dependency_overrides.pop(get_assistant_provider, None)
    app.dependency_overrides.pop(get_neo4j, None)
    assistant_rate_limiter.reset()


def provider_with(handler, calls):
    class Retriever:
        def retrieve(self, workspace_id, question):
            calls.append((str(workspace_id), question))
            return (AssistantEvidence('E1', 'Issue:42', 'OAuth decision', 'Use PKCE for browser login.'),)
    def stages(request):
        schema = json.loads(request.content)['format']['properties']
        if 'paragraphs' in schema:
            return httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({'paragraphs': [{'text': 'The documented approach is PKCE for browser login.', 'citation_ids': ['E1']}]})}})
        if 'supported' in schema:
            return httpx.Response(200, json={'done': True, 'message': {'content': '{"supported": true}'}})
        return handler(request)
    return OllamaAssistantProvider(Retriever(), base_url='http://localhost:11434', model='llama2:latest',
                                   timeout_seconds=30, transport=httpx.MockTransport(stages))


@pytest.mark.parametrize('role', [Role.OWNER, Role.EDITOR, Role.VIEWER])
def test_authenticated_pipeline_returns_navigable_citations(api_db, role):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, role)
    calls = []
    provider = provider_with(lambda request: httpx.Response(200, json={
        'done': True, 'message': {'content': json.dumps({
            'supporting_evidence': [{'citation_id': 'E1', 'quote': 'Use PKCE for browser login.'}],
        })},
    }), calls)
    app.dependency_overrides[get_assistant_provider] = lambda: provider
    response = client.post(URL, json={'question': 'Why PKCE?'})
    assert response.status_code == 200
    assert response.json()['citations'][0]['node_key'] == 'Issue:42'
    assert 'PKCE' in response.json()['answer']
    assert calls == [(TEST_WORKSPACE_ID, 'Why PKCE?')]


@pytest.mark.parametrize('signed_in', [False, True])
def test_unauthorized_calls_never_retrieve_or_reach_ollama(api_db, signed_in):
    client, sessions = api_db
    if signed_in:
        sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, None)
    calls = []
    app.dependency_overrides[get_assistant_provider] = lambda: provider_with(
        lambda request: pytest.fail('Unauthorized inference'), calls,
    )
    response = client.post(URL, json={'question': 'Why PKCE?'})
    assert response.status_code == (403 if signed_in else 401)
    assert calls == []


@pytest.mark.parametrize('failure, expected', [('timeout', 504), ('offline', 503), ('citation', 503)])
def test_api_handles_provider_failures_without_leaking_details(api_db, failure, expected):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    def handler(request):
        if failure == 'timeout':
            raise httpx.ReadTimeout('PRIVATE_ERROR', request=request)
        if failure == 'offline':
            raise httpx.ConnectError('PRIVATE_ERROR', request=request)
        return httpx.Response(200, json={'done': True, 'message': {'content': json.dumps({
            'supporting_evidence': [{'citation_id': 'E999', 'quote': 'Use PKCE for browser login.'}],
        })}})
    app.dependency_overrides[get_assistant_provider] = lambda: provider_with(handler, [])
    response = client.post(URL, json={'question': 'Why PKCE?'})
    assert response.status_code == expected
    assert 'PRIVATE_ERROR' not in response.text


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1', reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
def test_live_ollama_answer_resolves_to_real_node_evidence(api_db, graph, neo4j_driver, monkeypatch):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    with neo4j_driver.session() as session:
        session.run('''
            CREATE (:Issue {workspace_id: $ws, id: 37001, title: 'OAuth browser login decision',
                body: 'Use PKCE for browser login to protect authorization codes against interception.',
                html_url: 'https://github.com/cortex-demo/project/issues/37'})
        ''', ws=TEST_WORKSPACE_ID).consume()
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    monkeypatch.setattr(settings, 'assistant_timeout_seconds', 90)
    monkeypatch.setattr(assistant, 'get_driver', lambda: neo4j_driver)
    app.dependency_overrides[get_neo4j] = lambda: neo4j_driver

    response = client.post(URL, json={'question': 'Why did the team choose PKCE for browser login?'})
    assert response.status_code == 200, response.text
    body = response.json()
    assert 'PKCE' in body['answer']
    assert body['citations'][0]['node_key'] == 'Issue:37001'
    details = client.get(f'/api/workspaces/{TEST_WORKSPACE_ID}/graph/nodes/Issue/37001')
    assert details.status_code == 200
    assert 'authorization codes' in details.json()['content']
    assert details.json()['origins'][0]['url'].endswith('/issues/37')


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1', reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
def test_live_member_removal_answer_explains_policy_instead_of_echoing(api_db, graph, neo4j_driver, monkeypatch):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    with neo4j_driver.session() as session:
        session.run('''
            CREATE (:PullRequest {workspace_id: $ws, id: 37001, title: 'Remove members from a workspace',
                body: 'Use DELETE /api/workspaces/{id}/members/{user_id}. Callers with members.manage can remove non-owners. Only an owner can remove another owner. Any member can leave without members.manage. Removing or leaving as the last owner is prohibited (409). Removal takes effect on the removed user next request.'})
            CREATE (:PullRequest {workspace_id: $ws, id: 37002, title: 'Initial setup',
                body: 'Remove old assets and use workspace memberships for authorization.'})
        ''', ws=TEST_WORKSPACE_ID).consume()
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    monkeypatch.setattr(settings, 'assistant_timeout_seconds', 90)
    monkeypatch.setattr(assistant, 'get_driver', lambda: neo4j_driver)
    question = 'Could you tell me how we remove members?'
    response = client.post(URL, json={'question': question})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['answer'] != question
    assert 'Source excerpts from indexed records:' not in body['answer']
    assert any(fragment in body['answer'] for fragment in ('members.manage', 'DELETE', 'last owner'))
    assert 'owners.manage' not in body['answer']
    assert 'gitlab' not in body['answer'].casefold()
    assert [item['node_key'] for item in body['citations']] == ['PullRequest:37001']


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1', reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
def test_live_graph_walkthrough_uses_later_source_passage(api_db, graph, neo4j_driver, monkeypatch):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    source = ('Unrelated setup notes. ' * 100 + '\n\n'
              'Graph Explorer is a force-directed canvas. The backend reads the Neo4j database for the workspace. '
              'GET /api/workspaces/{id}/graph checks workspace membership before querying Neo4j. '
              'It returns JSON with nodes and edges keyed by type, for example PullRequest:42. '
              'The frontend draws these nodes and edges on the graph canvas. '
              'These notes do not specify the database driver or wire protocol.')
    with neo4j_driver.session() as session:
        session.run('''CREATE (:PullRequest {workspace_id: $ws, id: 37001,
            title: 'Graph Explorer data flow', body: $body})''', ws=TEST_WORKSPACE_ID, body=source).consume()
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    monkeypatch.setattr(settings, 'assistant_timeout_seconds', 90)
    monkeypatch.setattr(assistant, 'get_driver', lambda: neo4j_driver)
    question = 'Could you walk me through how the neo4j database communicates with the graph'
    response = client.post(URL, json={'question': question})
    assert response.status_code == 200, response.text
    body = response.json()
    assert 'Source excerpts from indexed records:' not in body['answer']
    assert any(word in body['answer'].casefold() for word in ('backend', 'frontend', 'canvas'))
    assert [item['node_key'] for item in body['citations']] == ['PullRequest:37001']


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1', reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
def test_live_slack_answer_does_not_borrow_discord_requirements(api_db, graph, neo4j_driver, monkeypatch):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    source = (
        '## What\nAdds Slack and Discord as ingestable sources alongside GitHub.\n'
        'A workspace can connect a Slack workspace or Discord server, pick channels, and ingest messages and people into the graph.\n\n'
        '## Notes\n'
        '- GitHub ingestion uses a shared SourceAdapter pipeline for all three providers.\n'
        '- Discord uses a bot token and an invite flow. Message text is blank unless Message Content Intent is on, which .env.example documents.\n'
        '- Chat ids are provider-prefixed (slack/U1ABCDEF, discord/912) because Author is shared and a Slack user id is not a GitHub id.\n'
        '- Slack tokens are encrypted per workspace. Discord rows carry a guild id and no token.\n'
    )
    with neo4j_driver.session() as session:
        session.run('''CREATE (:PullRequest {workspace_id: $ws, id: 37001,
            title: 'Slack and Discord as ingestable sources', body: $body})''', ws=TEST_WORKSPACE_ID, body=source).consume()
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    monkeypatch.setattr(settings, 'assistant_timeout_seconds', 90)
    monkeypatch.setattr(assistant, 'get_driver', lambda: neo4j_driver)
    question = 'How does the Slack connection work, and how are its tokens stored?'
    response = client.post(URL, json={
        'question': question,
        'history': [
            {'role': 'user', 'content': question},
            {'role': 'assistant', 'content': 'Slack message text needs Message Content Intent enabled in .env.example.'},
        ],
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert 'slack' in result['answer'].casefold()
    assert 'encrypted' in result['answer'].casefold()
    assert 'message content intent' not in result['answer'].casefold()
    assert '.env.example' not in result['answer']
    assert [item['node_key'] for item in result['citations']] == ['PullRequest:37001']


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get('CORTEX_TEST_OLLAMA') != '1', reason='Opt-in local model test: CORTEX_TEST_OLLAMA=1')
@pytest.mark.parametrize('question', [
    'Could you tell me the details about how jev is being utilised in this application',
    'How is jev being used',
])
def test_live_jev_rephrasing_gets_a_cited_explanation(api_db, graph, neo4j_driver, monkeypatch, question):
    client, sessions = api_db
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    with neo4j_driver.session() as session:
        session.run("""CREATE (:DocumentSection {workspace_id: $ws, id: 'upload/test/1', heading: 'Jev',
            body: 'Jev evaluates candidate relationships between project artifacts. The Connection Agent sends candidate pairs to Jev and uses probability thresholds to activate supported links or send uncertain links for review. Jev does not generate chat answers; the assistant uses Ollama.'})""", ws=TEST_WORKSPACE_ID).consume()
    monkeypatch.setattr(settings, 'assistant_provider', 'ollama')
    monkeypatch.setattr(settings, 'assistant_timeout_seconds', 90)
    monkeypatch.setattr(assistant, 'get_driver', lambda: neo4j_driver)
    response = client.post(URL, json={'question': question})
    assert response.status_code == 200, response.text
    result = response.json()
    assert 'jev' in result['answer'].casefold()
    assert any(word in result['answer'].casefold() for word in ('relationship', 'connection agent'))
    assert 'Source excerpts from indexed records' not in result['answer']
    assert 'SECTION_OF' not in result['answer']
    assert result['citations'][0]['node_key'] == 'DocumentSection:upload/test/1'
