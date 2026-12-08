"""US-15/16 unit tests for workspace-scoped graph detail and provenance reads."""

import pytest

from app.api.graph import get_neo4j
from app.graph.queries import EDGE_DETAILS_QUERY, NODE_DETAILS_QUERY, fetch_edge_details, fetch_node_details
from app.main import app
from app.models import Role
from tests.authz import sign_in_with_role
from tests.payloads import TEST_WORKSPACE_ID


AUTHOR = {
    "labels": ["Author"],
    "props": {"id": 1, "login": "alice", "html_url": "https://github.com/alice", "workspace_id": TEST_WORKSPACE_ID},
}
PULL_REQUEST = {
    "labels": ["PullRequest"],
    "props": {
        "id": 20, "number": 3, "title": "Add graph details", "body": "The full body",
        "html_url": "https://github.com/acme/repo/pull/3", "state": "open",
        "repo": "acme/repo", "workspace_id": TEST_WORKSPACE_ID,
    },
}


class Result:
    def __init__(self, record):
        self.record = record

    def single(self):
        return self.record


class Tx:
    def __init__(self, record=None):
        self.record = record
        self.calls = []

    def run(self, query, **params):
        self.calls.append((query, params))
        return Result(self.record)


class Session:
    def __init__(self, tx):
        self.tx = tx

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute_read(self, callback):
        return callback(self.tx)

    def execute_write(self, callback):
        return callback(self.tx)


class Driver:
    def __init__(self, record=None):
        self.tx = Tx(record)
        self.opened = 0

    def session(self):
        self.opened += 1
        return Session(self.tx)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.pop(get_neo4j, None)


def test_node_query_traverses_edges_both_directions_and_is_workspace_scoped():
    assert "OPTIONAL MATCH (n)-[r]-(related)" in NODE_DETAILS_QUERY
    assert "related.workspace_id = $workspace_id" in NODE_DETAILS_QUERY
    assert "n.workspace_id = $workspace_id" in NODE_DETAILS_QUERY

    record = {
        "labels": PULL_REQUEST["labels"],
        "props": PULL_REQUEST["props"],
        "connected": [{
            "labels": AUTHOR["labels"], "props": AUTHOR["props"],
            "relationship": "AUTHORED", "direction": "incoming",
        }],
    }
    driver = Driver(record)
    details = fetch_node_details(driver, TEST_WORKSPACE_ID, "PullRequest", 20)

    assert driver.tx.calls[0][1] == {
        "workspace_id": TEST_WORKSPACE_ID, "node_type": "PullRequest", "node_id": 20,
        "origin_limit": 100,
    }
    assert details["title"] == "#3 Add graph details"
    assert details["content"] == "The full body"
    assert "workspace_id" not in details["attributes"]
    assert details["origins"] == [
        {"key": "PullRequest:20", "type": "PullRequest", "title": "#3 Add graph details", "url": PULL_REQUEST["props"]["html_url"], "relationship": None, "direction": None},
        {"key": "Author:1", "type": "Author", "title": "alice", "url": AUTHOR["props"]["html_url"], "relationship": "AUTHORED", "direction": "incoming"},
    ]


def test_edge_query_fetches_both_workspace_endpoints_and_provenance():
    assert "source.workspace_id = $workspace_id" in EDGE_DETAILS_QUERY
    assert "target.workspace_id = $workspace_id" in EDGE_DETAILS_QUERY
    record = {
        "source_labels": AUTHOR["labels"], "source_props": AUTHOR["props"],
        "target_labels": PULL_REQUEST["labels"], "target_props": PULL_REQUEST["props"],
        "type": "AUTHORED", "props": {},
    }
    driver = Driver(record)
    details = fetch_edge_details(
        driver, TEST_WORKSPACE_ID, "Author:1", "PullRequest:20", "AUTHORED"
    )

    params = driver.tx.calls[0][1]
    assert params == {
        "workspace_id": TEST_WORKSPACE_ID,
        "source_type": "Author", "source_id": 1,
        "target_type": "PullRequest", "target_id": 20,
        "edge_type": "AUTHORED",
    }
    assert details["source"]["key"] == "Author:1"
    assert details["target"]["key"] == "PullRequest:20"
    assert details["origins"][0]["url"] == AUTHOR["props"]["html_url"]
    assert details["origins"][1]["url"] == PULL_REQUEST["props"]["html_url"]
    assert details["content"]


def test_invalid_edge_key_is_rejected_before_database_read():
    driver = Driver()
    with pytest.raises(ValueError):
        fetch_edge_details(driver, TEST_WORKSPACE_ID, "Other:1", "Issue:2", "LINKS")
    assert driver.opened == 0


def test_detail_endpoints_require_workspace_membership(api_db):
    client, sessions = api_db
    driver = Driver()
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, None)
    response = client.get(
        f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/nodes/PullRequest/20"
    )
    assert response.status_code == 403
    assert driver.opened == 0


def test_node_detail_endpoint_returns_content_and_origin_links(api_db):
    client, sessions = api_db
    record = {
        "labels": PULL_REQUEST["labels"], "props": PULL_REQUEST["props"],
        "connected": [{
            "labels": AUTHOR["labels"], "props": AUTHOR["props"],
            "relationship": "AUTHORED", "direction": "incoming",
        }],
    }
    driver = Driver(record)
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)

    response = client.get(
        f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/nodes/PullRequest/20"
    )
    assert response.status_code == 200
    assert response.json()["content"] == "The full body"
    assert response.json()["origins"][1]["direction"] == "incoming"


def test_edge_detail_endpoint_returns_relationship_evidence_and_sources(api_db):
    client, sessions = api_db
    driver = Driver({
        "source_labels": AUTHOR["labels"], "source_props": AUTHOR["props"],
        "target_labels": PULL_REQUEST["labels"], "target_props": PULL_REQUEST["props"],
        "type": "AUTHORED", "props": {"evidence": "Alice authored this pull request."},
    })
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)

    response = client.get(
        f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/edges",
        params={"source_key": "Author:1", "target_key": "PullRequest:20", "edge_type": "AUTHORED"},
    )
    assert response.status_code == 200
    assert response.json()["content"] == "Alice authored this pull request."
    assert [origin["key"] for origin in response.json()["origins"]] == [
        "Author:1", "PullRequest:20",
    ]


MUTATION_URL = f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/edges"
MUTATION_BODY = {
    "source_key": "Author:1",
    "target_key": "PullRequest:20",
    "edge_type": "MANUAL_RELATIONSHIP",
    "relationship_type": "RELATED_TO",
    "rationale": "Both artifacts describe the same change.",
}


@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_edge_mutations_require_sources_write(api_db, method):
    client, sessions = api_db
    driver = Driver({"deleted": 1})
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)

    response = client.request(method, MUTATION_URL, json=MUTATION_BODY)

    assert response.status_code == 403
    assert driver.opened == 0


def test_editor_can_create_manual_relationship(api_db):
    client, sessions = api_db
    driver = Driver({"type": "MANUAL_RELATIONSHIP"})
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.EDITOR)

    response = client.post(MUTATION_URL, json=MUTATION_BODY)

    assert response.status_code == 200
    assert response.json() | {"origin": None} == response.json()
    assert (response.json()["source"], response.json()["target"], response.json()["type"]) == (
        "Author:1", "PullRequest:20", "MANUAL_RELATIONSHIP")
    params = driver.tx.calls[0][1]
    assert params["workspace_id"] == TEST_WORKSPACE_ID
    assert params["source_type"] == "Author"
    assert params["source_id"] == 1
    assert params["target_type"] == "PullRequest"
    assert params["target_id"] == 20
    assert params["relationship_type"] == "RELATED_TO"
    assert params["rationale"] == MUTATION_BODY["rationale"]
    assert params["created_by"]


def test_owner_can_delete_relationship(api_db):
    client, sessions = api_db
    driver = Driver({"deleted": 1})
    app.dependency_overrides[get_neo4j] = lambda: driver
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.OWNER)

    response = client.request("DELETE", MUTATION_URL, json=MUTATION_BODY)

    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert driver.tx.calls[0][1] == {
        "workspace_id": TEST_WORKSPACE_ID,
        "source_type": "Author",
        "source_id": 1,
        "target_type": "PullRequest",
        "target_id": 20,
        "edge_type": "MANUAL_RELATIONSHIP",
    }


PRIVATE_METADATA = {
    "workspace_id": TEST_WORKSPACE_ID,
    "id": "11111111-2222-4333-8444-555555555555",
    "connection_id": "private-connection", "source_ref": "private-provider-ref",
    "api_key": "private-api-key", "access_token": "private-token",
    "email": "private@example.test", "content_hash": "private-content-hash",
    "analysis_hash": "private-analysis-hash",
    "new_provider_field": "private-future-field", "nested": {"secret": "private-nested-secret"},
}


def test_node_detail_api_only_returns_approved_scalar_metadata(api_db):
    client, sessions = api_db
    props = {**PULL_REQUEST["props"], **PRIVATE_METADATA, "id": 20,
             "priority": {"token": "private-nested-priority"}, "section_count": 3}
    app.dependency_overrides[get_neo4j] = lambda: Driver({
        "labels": ["PullRequest"], "props": props, "connected": [],
    })
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    response = client.get(f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/nodes/PullRequest/20")
    assert response.status_code == 200
    assert response.json()["attributes"] == {"state": "open", "section_count": 3}
    assert response.json()["key"] == "PullRequest:20"
    assert response.json()["content"] == "The full body"
    for value in PRIVATE_METADATA.values():
        if isinstance(value, str) and value != TEST_WORKSPACE_ID:
            assert value not in response.text


def test_edge_detail_api_filters_relationship_and_endpoint_metadata(api_db):
    client, sessions = api_db
    app.dependency_overrides[get_neo4j] = lambda: Driver({
        "source_labels": AUTHOR["labels"], "source_props": {**PRIVATE_METADATA, **AUTHOR["props"]},
        "target_labels": PULL_REQUEST["labels"], "target_props": {**PRIVATE_METADATA, **PULL_REQUEST["props"]},
        "type": "AGENT_RELATIONSHIP",
        "props": {**PRIVATE_METADATA, "origin": "agent", "confidence": 0.9,
                  "relationship_type": "REFERENCES", "evidence": "Shared specification."},
    })
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    response = client.get(f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/edges", params={
        "source_key": "Author:1", "target_key": "PullRequest:20", "edge_type": "AGENT_RELATIONSHIP",
    })
    assert response.status_code == 200
    body = response.json()
    assert body["attributes"] == {"origin": "agent", "confidence": 0.9, "relationship_type": "REFERENCES"}
    assert body["source"]["attributes"] == {}
    assert body["target"]["attributes"] == {"state": "open"}
    assert body["content"] == "Shared specification."
    assert "private-" not in response.text
    assert "private@example.test" not in response.text


def test_jira_assignee_is_available_in_node_details(api_db):
    client, sessions = api_db
    app.dependency_overrides[get_neo4j] = lambda: Driver({
        "labels": ["JiraIssue"],
        "props": {"id": "jira/123", "title": "Fix login", "assignee": "Alex Smith",
                  "email": "private@example.test", "access_token": "private-token"},
        "connected": [],
    })
    sign_in_with_role(client, sessions, TEST_WORKSPACE_ID, Role.VIEWER)
    response = client.get(f"/api/workspaces/{TEST_WORKSPACE_ID}/graph/nodes/JiraIssue/jira%2F123")
    assert response.status_code == 200
    assert response.json()["attributes"] == {"assignee": "Alex Smith"}
    assert "private-" not in response.text
    assert "private@example.test" not in response.text
