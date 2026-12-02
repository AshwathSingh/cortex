import uuid

import pytest

from app.services.assistant_evidence import (
    MAX_ARTIFACTS, MAX_CONTENT_CHARS, RELATED_EVIDENCE, SEARCH_EVIDENCE, Neo4jEvidenceRetriever, evidence_excerpt, provider_passages, search_terms,
)
from tests.payloads import TEST_WORKSPACE_ID, TEST_WORKSPACE_ID_B


class Tx:
    def __init__(self):
        self.calls = []

    def run(self, query, **params):
        self.calls.append((query, params))
        if query == SEARCH_EVIDENCE:
            return [{"labels": ["Issue"], "props": {"id": 42, "title": "OAuth decision", "body": "Context" * 500}}]
        return [{"source_labels": ["Issue"], "source_id": 42, "target_labels": ["PullRequest"],
                 "target_id": 99, "type": "MANUAL_RELATIONSHIP", "relationship_type": "IMPLEMENTS", "evidence": "Related change"}]


class Driver:
    def __init__(self):
        self.tx = Tx()

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute_read(self, callback):
        return callback(self.tx)


def test_search_terms_are_bounded_values_and_strip_question_filler():
    assert search_terms("Why did we choose OAuth for issue 42?") == ["choose", "oauth", "issue", "42"]
    assert len(search_terms(" ".join(f"term{i}" for i in range(100)))) == 12
    assert search_terms("OAuth oauth OAUTH") == ["oauth"]


def test_retriever_assigns_citation_ids_and_caps_content():
    driver = Driver()
    result = Neo4jEvidenceRetriever(lambda: driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), "OAuth")
    assert result[0].citation_id == "E1"
    assert result[0].node_key == "Issue:42"
    assert result[0].title == "OAuth decision"
    assert len(result[0].content) == MAX_CONTENT_CHARS
    assert result[0].relationships[0]["target"] == "PullRequest:99"
    assert driver.tx.calls[0][1]["limit"] == MAX_ARTIFACTS
    assert all(params["workspace_id"] == TEST_WORKSPACE_ID for _, params in driver.tx.calls)


def test_no_search_terms_does_not_fetch_arbitrary_workspace_data():
    def fail():
        raise AssertionError("Must not touch Neo4j")
    assert Neo4jEvidenceRetriever(fail).retrieve(uuid.UUID(TEST_WORKSPACE_ID), "Why?") == ()


@pytest.mark.integration
def test_real_retrieval_scopes_matches_and_relationships(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
            CREATE (a:Issue {workspace_id: $ws, id: 37001, title: 'OAuth migration', body: 'Use PKCE for login'})
            CREATE (b:PullRequest {workspace_id: $ws, id: 37002, title: 'OAuth implementation'})
            CREATE (private:Issue {workspace_id: $other, id: 37003, title: 'OAuth private secret'})
            CREATE (a)-[:AGENT_RELATIONSHIP {status: 'active', relationship_type: 'IMPLEMENTS'}]->(b)
            CREATE (a)-[:AGENT_RELATIONSHIP {status: 'rejected', relationship_type: 'REJECTED'}]->(b)
            CREATE (a)-[:AGENT_RELATIONSHIP {status: 'pending_review', relationship_type: 'PENDING'}]->(b)
            CREATE (a)-[:MANUAL_RELATIONSHIP]->(private)
        """, ws=TEST_WORKSPACE_ID, other=TEST_WORKSPACE_ID_B).consume()
    result = Neo4jEvidenceRetriever(lambda: neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), "OAuth")
    assert {item.node_key for item in result} == {"Issue:37001"}
    # The empty neighbor is relationship context, not standalone source text.
    assert result[0].relationships[0]["target"] == "PullRequest:37002"
    assert all(edge["type"] == "IMPLEMENTS" for item in result for edge in item.relationships)
    assert any(item.relationships for item in result)
    assert all("private" not in item.title for item in result)
    assert Neo4jEvidenceRetriever(lambda: neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), "unmatchedterm") == ()
    assert len(Neo4jEvidenceRetriever(lambda: neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), "Summarize this workspace")) == 2


def test_weak_incidental_matches_do_not_crowd_a_strong_title_match():
    class RankedTx(Tx):
        def run(self, query, **params):
            if query == SEARCH_EVIDENCE:
                return [
                    {"labels": ["Issue"], "score": 8, "props": {"id": 42, "title": "Remove members", "body": "Use members.manage"}},
                    {"labels": ["Issue"], "score": 2, "props": {"id": 43, "title": "Initial setup", "body": "Remove old assets and use workspace memberships"}},
                ]
            self.calls.append((query, params))
            return []
    driver = Driver()
    driver.tx = RankedTx()
    result = Neo4jEvidenceRetriever(lambda: driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), 'Remove members')
    assert [item.node_key for item in result] == ['Issue:42']
    assert driver.tx.calls[-1][1]['keys'] == ['Issue:42']


def test_excerpt_finds_relevant_context_beyond_the_document_prefix():
    body = 'Unrelated setup notes. ' * 150 + '\nNeo4j sends nodes and edges through the graph API to the canvas.\n' + 'Other notes. ' * 200
    excerpt = evidence_excerpt(body, ['neo4j', 'graph', 'canvas'])
    assert 'Neo4j sends nodes and edges' in excerpt
    assert len(excerpt) <= MAX_CONTENT_CHARS


def test_excerpt_omits_image_markup_but_keeps_the_source_response_example():
    body = '<img src="https://example.test/' + 'x' * 1000 + '" />\nThe graph API responds with {"nodes": [], "edges": []}.'
    excerpt = evidence_excerpt(body, ['graph'])
    assert '<img' not in excerpt
    assert '"nodes"' in excerpt and '"edges"' in excerpt


def test_walkthrough_filler_does_not_distort_topic_search():
    assert search_terms('Could you walk me through how Neo4j works with the graph?') == ['neo4j', 'graph']


def test_provider_passages_keep_discord_requirements_out_of_slack_context():
    notes = ('# Chat sources\nConnect a Slack workspace or Discord server.\n\n## Notes\n'
             '- Discord uses a bot invite. Message text is blank without Message Content Intent.\n'
             '- Slack tokens are encrypted per workspace.\n')
    slack = provider_passages(notes, ['slack', 'connection'])
    assert 'Slack tokens are encrypted' in slack
    assert 'Message Content Intent' not in slack
    assert 'Discord uses a bot invite' not in slack
    both = provider_passages(notes, ['slack', 'discord'])
    assert 'Message Content Intent' in both and 'Slack tokens are encrypted' in both


def test_provider_headings_scope_following_paragraphs_and_reset_at_shared_heading():
    notes = ('## Slack\n\nSlack supports channel selection.\n\nTokens are encrypted.\n\n'
             '## Discord\n\nDiscord requires an invite.\n\nMessage text needs an intent.\n\n'
             '## Shared pipeline\n\nBoth are written to the graph.')
    slack = provider_passages(notes, ['slack'])
    assert 'Tokens are encrypted' in slack
    assert 'Both are written to the graph' in slack
    assert 'Discord requires' not in slack and 'Message text needs' not in slack
    assert provider_passages(notes, ['graph']) == notes


def test_connection_question_discards_generic_work_filler():
    assert search_terms('Could you tell me how does the slack connection work in this project?') == ['slack', 'connection']


@pytest.mark.parametrize("question", [
    "Could you tell me the details about how jev is being utilised in this application",
    "How is jev being used", "How is Jev utilized in the app?",
])
def test_jev_question_paraphrases_have_the_same_retrieval_topic(question):
    assert search_terms(question) == ["jev"]
