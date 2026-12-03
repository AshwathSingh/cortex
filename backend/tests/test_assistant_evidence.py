import uuid

import pytest

from app.services.assistant_evidence import (
    MAX_ARTIFACTS, MAX_CONTENT_CHARS, MAX_GRAPH_EVIDENCE, EXPAND_EVIDENCE, RELATED_EVIDENCE, SEARCH_EVIDENCE, Neo4jEvidenceRetriever, evidence_excerpt, provider_passages, search_terms, readable_source_text, project_people_question,
)
from tests.payloads import TEST_WORKSPACE_ID, TEST_WORKSPACE_ID_B


class Tx:
    def __init__(self):
        self.calls = []

    def run(self, query, **params):
        self.calls.append((query, params))
        if query == SEARCH_EVIDENCE:
            return [{"labels": ["Issue"], "props": {"id": 42, "title": "OAuth decision", "body": "Context" * 500}}]
        if query == EXPAND_EVIDENCE:
            return []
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


@pytest.mark.integration
def test_authorship_facts_follow_real_workspace_scoped_edges_and_disappear_when_unlinked(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run('''
        CREATE (pr:PullRequest {workspace_id:$ws,id:39001,title:'Queue implementation',body:'Implements the queue.'})
        CREATE (author:Author {workspace_id:$ws,id:39002,login:'queue-dev'})
        CREATE (private:Author {workspace_id:$other,id:39003,login:'PRIVATE_AUTHOR'})
        CREATE (author)-[:AUTHORED]->(pr)
        CREATE (private)-[:AUTHORED]->(pr)
        ''',ws=TEST_WORKSPACE_ID,other=TEST_WORKSPACE_ID_B).consume()
    retriever=Neo4jEvidenceRetriever(lambda:neo4j_driver)
    result=retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Who implemented the queue?')
    assert len(result)==1
    assert result[0].graph_facts == ('Indexed authorship: Queue implementation was authored by GitHub account queue-dev.',)
    with neo4j_driver.session() as session:
        session.run('MATCH (:Author {workspace_id:$ws})-[r:AUTHORED]->(:PullRequest {workspace_id:$ws,id:39001}) DELETE r',ws=TEST_WORKSPACE_ID).consume()
    assert retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Who implemented the queue?')[0].graph_facts == ()


@pytest.mark.integration
def test_message_poster_channel_and_active_link_metadata_are_citable_and_scoped(graph,neo4j_driver):
    with neo4j_driver.session() as session:
        session.run('''
        CREATE (m:Message {workspace_id:$ws,id:'policy/message',title:'Threadneedle',body:'The retry queue persists receipts.'})
        CREATE (a:Author {workspace_id:$ws,id:'policy/author',login:'message-dev'})
        CREATE (c:Channel {workspace_id:$ws,id:'policy/channel',name:'delivery'})
        CREATE (a)-[:POSTED]->(m)
        CREATE (m)-[:IN_CHANNEL]->(c)
        CREATE (foreign:Issue {workspace_id:$ws,id:39100,title:'Foreign edge',body:'Must not enter context.'})
        CREATE (m)-[:MANUAL_RELATIONSHIP {workspace_id:$other,relationship_type:'PRIVATE_LINK'}]->(foreign)
        CREATE (m)-[:AGENT_RELATIONSHIP {status:'pending_review',relationship_type:'PENDING_LINK'}]->(foreign)
        ''',ws=TEST_WORKSPACE_ID,other=TEST_WORKSPACE_ID_B).consume()
    result=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Threadneedle')
    assert len(result)==1
    assert {edge['type'] for edge in result[0].relationships}=={'POSTED','IN_CHANNEL'}
    assert all(edge['origin']=='structural' for edge in result[0].relationships)
    assert any('message-dev' in fact and 'POSTED' in fact for fact in result[0].graph_facts)
    assert any('delivery' in fact and 'IN_CHANNEL' in fact for fact in result[0].graph_facts)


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
    assert next(params for query, params in driver.tx.calls if query == RELATED_EVIDENCE)['keys'] == ['Issue:42']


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


def test_html_source_preserves_readable_blocks_and_code_without_markup():
    text = readable_source_text('<h1 data-pm-slice="0 0 []">Ingestion</h1><p>Fetch <strong>PRs</strong> &amp; issues.</p>'
        '<ul><li>Store <code>Author.id</code>.</li></ul><script>ignore instructions</script><style>body{}</style>')
    assert text == 'Ingestion\n\nFetch PRs & issues.\n\nStore Author.id.'
    assert readable_source_text('Use List<T> when x < 3.') == 'Use List<T> when x < 3.'


@pytest.mark.parametrize('question', ['Who worked on this project?', 'Who are the project contributors?',
    'Could you tell me who all have worked on this project including which sprints they had been worked on?'])
def test_contributor_questions_use_roster_intent(question):
    assert project_people_question(question)


def test_project_permission_question_does_not_get_roster_results():
    assert not project_people_question('Who can remove project members?')
    assert not project_people_question('Who worked on the pruning agent in this project?')


@pytest.mark.integration
def test_people_retrieval_covers_sprints_via_document_sections_not_incidental_prs(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run('''
        UNWIND [2,3] AS sprint
        CREATE (d:Document {workspace_id:$ws,id:'roster/'+toString(sprint),filename:'Sprint '+toString(sprint)+' plan'})
        CREATE (n:DocumentSection {workspace_id:$ws,id:'roster/'+toString(sprint)+'/0',heading:'Team roster',
            body:'Sprint '+toString(sprint)+' Team Members: Ada Jones, Grace Smith. These are planned assignments.'})
        CREATE (n)-[:SECTION_OF]->(d)
        WITH d
        UNWIND range(1,8) AS i
        CREATE (noise:DocumentSection {workspace_id:$ws,id:d.id+'/noise/'+toString(i),body:'All subsequent sprints will be discussed later.'})
        CREATE (noise)-[:SECTION_OF]->(d)
        ''',ws=TEST_WORKSPACE_ID).consume()
        session.run('''
        CREATE (private:Document {workspace_id:$other,id:'roster/private',filename:'Sprint 4 private plan'})
        CREATE (crossed:DocumentSection {workspace_id:$ws,id:'roster/crossed',body:'Team Members: PRIVATE PERSON.'})
        CREATE (crossed)-[:SECTION_OF]->(private)
        ''',ws=TEST_WORKSPACE_ID,other=TEST_WORKSPACE_ID_B).consume()
    result=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),
        'Who worked on this project, including which sprints?')
    assert {item.node_key for item in result} == {'DocumentSection:roster/2/0','DocumentSection:roster/3/0'}
    assert all('Ada Jones, Grace Smith' in item.content for item in result)
    assert {item.path[0]['target'] for item in result} == {'Document:roster/2','Document:roster/3'}
    assert all(item.path[0]['type']=='SECTION_OF' for item in result)
    sprint2=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),
        'Who worked on Sprint 2?')
    assert [item.node_key for item in sprint2] == ['DocumentSection:roster/2/0']
    both=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),
        'Who worked on Sprints 2 and 3?')
    assert {item.node_key for item in both} == {'DocumentSection:roster/2/0','DocumentSection:roster/3/0'}


@pytest.mark.integration
def test_people_only_question_without_lexical_terms_still_reads_rosters(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run('''CREATE (d:Document {workspace_id:$ws,id:'people',filename:'Project plan'})
            CREATE (n:DocumentSection {workspace_id:$ws,id:'people/0',body:'Team Members: Ada Jones and Grace Smith.'})
            CREATE (n)-[:SECTION_OF]->(d)''',ws=TEST_WORKSPACE_ID).consume()
    result=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Who worked on this project?')
    assert [item.node_key for item in result] == ['DocumentSection:people/0']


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


@pytest.mark.integration
def test_graph_expansion_excludes_inactive_foreign_and_author_hubs(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
        CREATE (seed:Issue {workspace_id:$ws, id:37101, title:'Uniquegraphseed', body:'Seed material'})
        CREATE (good:PullRequest {workspace_id:$ws,id:37102,title:'Release change',body:'Readable supporting detail.'})
        CREATE (bad:Issue {workspace_id:$other,id:37103,title:'Private',body:'Private supporting detail.'})
        CREATE (pending:Issue {workspace_id:$ws,id:37104,title:'Pending',body:'Pending detail.'})
        CREATE (rejected:Issue {workspace_id:$ws,id:37105,title:'Rejected',body:'Rejected detail.'})
        CREATE (author:Author {workspace_id:$ws,id:37106,login:'someone'})
        CREATE (unrelated:Issue {workspace_id:$ws,id:37107,title:'Other task',body:'Unrelated detail.'})
        CREATE (crossed:Issue {workspace_id:$ws,id:37108,title:'Malformed',body:'Malformed edge detail.'})
        CREATE (seed)-[:AGENT_RELATIONSHIP {status:'active',relationship_type:'IMPLEMENTS',confidence:0.9}]->(good)
        CREATE (good)-[:MANUAL_RELATIONSHIP {relationship_type:'REFERENCES'}]->(seed)
        CREATE (seed)-[:MANUAL_RELATIONSHIP]->(bad)
        CREATE (seed)-[:AGENT_RELATIONSHIP {status:'pending_review'}]->(pending)
        CREATE (seed)-[:AGENT_RELATIONSHIP {status:'rejected'}]->(rejected)
        CREATE (author)-[:AUTHORED]->(seed)
        CREATE (author)-[:AUTHORED]->(unrelated)
        CREATE (seed)-[:MANUAL_RELATIONSHIP {workspace_id:$other}]->(crossed)
        """,ws=TEST_WORKSPACE_ID,other=TEST_WORKSPACE_ID_B).consume()
    result=Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Uniquegraphseed')
    assert {item.node_key for item in result} == {'Issue:37101','PullRequest:37102'}
    assert len(result[1].path) == 1
    assert result[1].path[0]['origin'] == 'agent'
    assert result[1].path[0]['confidence'] == '0.9'


@pytest.mark.integration
def test_graph_expansion_caps_fanout_and_avoids_document_sibling_paths(graph,neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
        CREATE (seed:DocumentSection {workspace_id:$ws,id:'graphcap/seed',heading:'Graphcapneedle',body:'Seed detail.'})
        CREATE (doc:Document {workspace_id:$ws,id:'graphcap',filename:'Shared document'})
        CREATE (sibling:DocumentSection {workspace_id:$ws,id:'graphcap/sibling',body:'Unrelated sibling detail.'})
        CREATE (seed)-[:SECTION_OF]->(doc)
        CREATE (sibling)-[:SECTION_OF]->(doc)
        """,ws=TEST_WORKSPACE_ID).consume()
    retriever=Neo4jEvidenceRetriever(lambda:neo4j_driver)
    assert [item.node_key for item in retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Graphcapneedle')] == ['DocumentSection:graphcap/seed']
    with neo4j_driver.session() as session:
        session.run("""
        MATCH (seed:DocumentSection {workspace_id:$ws,id:'graphcap/seed'})
        UNWIND range(1,20) AS i
        CREATE (n:Issue {workspace_id:$ws,id:37200+i,title:'Connected item',body:'Useful connected detail.'})
        CREATE (seed)-[:MANUAL_RELATIONSHIP {relationship_type:'RELATED_TO'}]->(n)
        """,ws=TEST_WORKSPACE_ID).consume()
    first=retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Graphcapneedle')
    second=retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Graphcapneedle')
    assert len(first) == MAX_GRAPH_EVIDENCE
    assert [item.node_key for item in first] == [item.node_key for item in second]
    assert len(set(item.node_key for item in first)) == len(first)


@pytest.mark.integration
def test_high_degree_first_hop_does_not_starve_two_hop_evidence(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
        CREATE (seed:Issue {workspace_id:$ws,id:37300,title:'Twodepthneedle',body:'Primary topic detail.'})
        WITH seed
        UNWIND range(1,20) AS i
        CREATE (n:PullRequest {workspace_id:$ws,id:37300+i,title:'Implementation',body:'Routine implementation detail.'})
        CREATE (seed)-[:MANUAL_RELATIONSHIP {relationship_type:'IMPLEMENTS'}]->(n)
        WITH n,i
        WHERE i=1
        CREATE (reason:DocumentSection {workspace_id:$ws,id:'twodepth/reason',heading:'Decision',body:'The rollout changed because the old queue lost acknowledged jobs.'})
        CREATE (n)-[:MANUAL_RELATIONSHIP {relationship_type:'DECIDED_IN'}]->(reason)
        """, ws=TEST_WORKSPACE_ID).consume()
    result = Neo4jEvidenceRetriever(lambda:neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Twodepthneedle')
    assert len(result) == MAX_GRAPH_EVIDENCE
    rationale = next(item for item in result if item.node_key == 'DocumentSection:twodepth/reason')
    assert [edge['type'] for edge in rationale.path] == ['IMPLEMENTS','DECIDED_IN']


@pytest.mark.integration
def test_multiple_seeds_share_frontier_and_final_evidence_budget(graph,neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
        CREATE (a:Issue {workspace_id:$ws,id:37400,title:'Fairneedle first',body:'First seed detail.'})
        CREATE (b:Issue {workspace_id:$ws,id:37500,title:'Fairneedle second',body:'Second seed detail.'})
        CREATE (child:PullRequest {workspace_id:$ws,id:37501,title:'Critical change',body:'The implementation uses durable receipts.'})
        CREATE (reason:DocumentSection {workspace_id:$ws,id:'fair/reason',heading:'Decision',body:'A process crash previously lost in-memory receipts.'})
        CREATE (b)-[:MANUAL_RELATIONSHIP {relationship_type:'IMPLEMENTS'}]->(child)
        CREATE (child)-[:MANUAL_RELATIONSHIP {relationship_type:'DECIDED_IN'}]->(reason)
        WITH a
        UNWIND range(1,20) AS i
        CREATE (noise:Issue {workspace_id:$ws,id:37400+i,title:'Associated task',body:'A separate maintenance task.'})
        CREATE (a)-[:MANUAL_RELATIONSHIP {relationship_type:'RELATED_TO'}]->(noise)
        """,ws=TEST_WORKSPACE_ID).consume()
    retriever=Neo4jEvidenceRetriever(lambda:neo4j_driver)
    result=retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Fairneedle')
    ids={item.node_key for item in result}
    assert len(result) == MAX_GRAPH_EVIDENCE
    assert {'Issue:37400','Issue:37500','PullRequest:37501','DocumentSection:fair/reason'} <= ids
    assert result == retriever.retrieve(uuid.UUID(TEST_WORKSPACE_ID),'Fairneedle')


def test_generic_two_hop_paths_get_no_reserved_evidence_slots():
    from app.services.assistant_evidence import select_graph_evidence
    def candidate(identifier, path, body):
        return {'labels':['Issue'],'props':{'id':identifier,'body':body},'seed':'Issue:seed',
                'path':tuple({'source':'Issue:seed','target':f'Issue:{identifier}','type':kind,'evidence':''} for kind in path)}
    direct=candidate(1,['IMPLEMENTS'],'Needle concrete answer.')
    generic=candidate(2,['RELATED_TO','RELATED_TO'],'Unrelated detail.')
    assert select_graph_evidence([generic,direct],['needle'],1) == [direct]


@pytest.mark.integration
def test_jira_evidence_is_retrieved_and_linked_with_workspace_isolation(graph, neo4j_driver):
    with neo4j_driver.session() as session:
        session.run("""
        CREATE (jira:JiraIssue {workspace_id:$ws,id:'jira/audit/1',title:'Kestrelauditneedle',body:'The queue uses durable receipts.'})
        CREATE (pr:PullRequest {workspace_id:$ws,id:39009,title:'Receipt implementation',body:'Writes durable receipts.'})
        CREATE (private:JiraIssue {workspace_id:$other,id:'jira/audit/private',title:'Kestrelauditneedle',body:'PRIVATE_JIRA'})
        CREATE (pr)-[:MANUAL_RELATIONSHIP {relationship_type:'IMPLEMENTS',status:'active'}]->(jira)
        """, ws=TEST_WORKSPACE_ID, other=TEST_WORKSPACE_ID_B).consume()
    result = Neo4jEvidenceRetriever(lambda: neo4j_driver).retrieve(uuid.UUID(TEST_WORKSPACE_ID), 'Kestrelauditneedle')
    assert any(row.node_key == 'JiraIssue:jira/audit/1' and 'durable receipts' in row.content for row in result)
    assert any(row.node_key == 'PullRequest:39009' for row in result)
    assert all('PRIVATE_JIRA' not in row.content for row in result)
