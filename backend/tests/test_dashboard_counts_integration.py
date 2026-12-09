"""T-44.1: dashboard aggregates against a real workspace-scoped Neo4j graph."""

from app.graph.queries import fetch_graph_counts
from tests.payloads import TEST_WORKSPACE_ID


def test_dashboard_graph_counts_match_nodes_and_only_active_edges(graph):
    workspace_id = TEST_WORKSPACE_ID
    with graph.driver.session() as session:
        session.run(
            """
            CREATE (a:Author {id: 44001, workspace_id: $workspace_id, login: 'ada'})
            CREATE (b:Issue {id: 44002, workspace_id: $workspace_id, title: 'Review'})
            CREATE (c:PullRequest {id: 44003, workspace_id: $workspace_id, title: 'Change'})
            CREATE (a)-[:AUTHORED {status: 'active'}]->(b)
            CREATE (a)-[:AGENT_RELATIONSHIP {status: 'pending_review'}]->(c)
            CREATE (a)-[:RELATED_TO {status: 'active'}]->(c)
            """,
            workspace_id=workspace_id,
        ).consume()

    assert fetch_graph_counts(graph.driver, workspace_id) == {
        "total_nodes": 3,
        "total_edges": 2,
    }
