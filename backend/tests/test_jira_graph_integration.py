"""T-1.6 against a real Neo4j: Jira nodes are upserted without duplicates, and
"remove all Jira data" deletes only this site's artifacts in this workspace,
together with every edge attached to them. Skipped without Neo4j (see conftest)."""

from app.graph.mutations import delete_source_graph
from app.jira.graph import issue_row, write_jira_graph
from tests.payloads import TEST_WORKSPACE_ID as A, TEST_WORKSPACE_ID_B as B

SITE = "https://acme.atlassian.net"
OTHER_SITE = "https://other.atlassian.net"


def row(n, site=SITE):
    issue = {"id": str(n), "key": f"KAN-{n}", "fields": {"summary": f"Task {n}"}}
    return issue_row(issue, site_url=site, source_ref=site, connection_id="c1")


def count(graph, query, **params):
    return graph._one(query, **params)


def test_reimport_updates_in_place_and_removal_is_scoped(graph):
    driver = graph.driver
    write_jira_graph(driver, workspace_id=A, rows=[row(1), row(2)])
    write_jira_graph(driver, workspace_id=A, rows=[row(1), row(2)])  # re-import
    write_jira_graph(driver, workspace_id=A, rows=[row(9, OTHER_SITE)])
    write_jira_graph(driver, workspace_id=B, rows=[row(1)])  # same issue id, other workspace
    n = "MATCH (n:JiraIssue {workspace_id: $ws}) RETURN count(n)"
    assert count(graph, n, ws=A) == 3 and count(graph, n, ws=B) == 1

    with driver.session() as session:  # manual + pending edges, a GitHub issue
        session.run(
            """
            MATCH (a:JiraIssue {id: 'jira/acme.atlassian.net/1', workspace_id: $a}),
                  (b:JiraIssue {id: 'jira/acme.atlassian.net/2', workspace_id: $a}),
                  (o:JiraIssue {id: 'jira/other.atlassian.net/9', workspace_id: $a})
            CREATE (a)-[:MANUAL_RELATIONSHIP {workspace_id: $a}]->(b),
                   (a)-[:AGENT_RELATIONSHIP {workspace_id: $a, status: 'pending_review'}]->(o)
            """,
            a=A,
        ).consume()

    removed = delete_source_graph(
        driver, A, "jira", SITE, None, actor="user:1", operation_id="op"
    )
    assert removed == 2
    assert count(graph, n, ws=A) == 1  # the other site's issue survives
    assert count(graph, n, ws=B) == 1  # other workspace untouched
    assert count(graph, "MATCH ()-[r {workspace_id: $ws}]-() RETURN count(r)", ws=A) == 0


def test_the_same_issue_id_on_two_sites_does_not_collide(graph):
    """Regression (PR #56 review): switching Jira sites must not let the new
    site's import overwrite an old site's retained issue just because Jira
    Cloud instances reuse the same low issue ids."""
    driver = graph.driver
    write_jira_graph(driver, workspace_id=A, rows=[row(1, SITE)])
    write_jira_graph(driver, workspace_id=A, rows=[row(1, OTHER_SITE)])
    n = "MATCH (n:JiraIssue {workspace_id: $ws}) RETURN count(n)"
    assert count(graph, n, ws=A) == 2  # same issue id, different sites -> two nodes
