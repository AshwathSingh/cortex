"""Unit tests for workspace-scoped source summaries."""

from dataclasses import asdict

import pytest

from app.graph.queries import (
    CHAT_SOURCES_QUERY,
    JIRA_SOURCES_QUERY,
    SOURCES_QUERY,
    UPLOAD_SOURCES_QUERY,
    fetch_source_summaries,
)
from tests.test_graph_queries import FakeResult, FakeSession

WS = "ccccccc0-0000-4000-8000-00000000c0de"


class SourceTx:
    """Answers the repository, upload and chat summary queries separately.

    `fetch_source_summaries` runs all three in one transaction, and they return
    different columns -- handing the same rows to each would make a repository
    look like an uploaded document or a Slack team.
    """

    def __init__(self, records=(), upload_records=(), chat_records=(), jira_records=()):
        self.records = list(records)
        self.upload_records = list(upload_records)
        self.chat_records = list(chat_records)
        self.jira_records = list(jira_records)
        self.calls: list[tuple[str, dict]] = []

    def run(self, cypher, **params):
        self.calls.append((cypher, params))
        if cypher is UPLOAD_SOURCES_QUERY:
            return FakeResult(self.upload_records)
        if cypher is CHAT_SOURCES_QUERY:
            return FakeResult(self.chat_records)
        if cypher is JIRA_SOURCES_QUERY:
            return FakeResult(self.jira_records)
        return FakeResult(self.records)


class SourceDriver:
    def __init__(self, records=(), upload_records=(), chat_records=(), jira_records=()):
        self.tx = SourceTx(records, upload_records, chat_records, jira_records)
        self.opened = 0

    def session(self):
        self.opened += 1
        return FakeSession(self.tx)


def test_source_query_is_workspace_scoped_and_parameterised():
    driver = SourceDriver()
    fetch_source_summaries(driver, WS)

    cypher, params = driver.tx.calls[0]
    assert cypher is SOURCES_QUERY
    assert "n.workspace_id = $workspace_id" in cypher
    assert params == {"workspace_id": WS}
    assert WS not in cypher


def test_source_query_only_counts_repository_items_and_orders_results():
    assert "source:Repository" in SOURCES_QUERY
    assert "n:PullRequest OR n:Issue" in SOURCES_QUERY
    assert "OPTIONAL MATCH (n)" in SOURCES_QUERY
    assert "ORDER BY toLower(repo), repo" in SOURCES_QUERY


def test_returns_typed_source_summaries():
    driver = SourceDriver(
        [
            {
                "repo": "cortex/app",
                "pull_requests": 8,
                "issues": 3,
                "total_items": 11,
            }
        ]
    )

    assert [asdict(source) for source in fetch_source_summaries(driver, WS)] == [
        {
            "repo": "cortex/app",
            "pull_requests": 8,
            "issues": 3,
            "total_items": 11,
            # A repository contributes no document sections and no chat
            # items, and its nodes predate the `kind` property.
            "sections": 0,
            "channels": 0,
            "messages": 0,
            "kind": None,
        }
    ]


def test_returns_a_connected_repository_with_no_indexed_items():
    driver = SourceDriver(
        [
            {
                "repo": "cortex/empty",
                "pull_requests": 0,
                "issues": 0,
                "total_items": 0,
            }
        ]
    )

    assert [asdict(source) for source in fetch_source_summaries(driver, WS)] == [
        {
            "repo": "cortex/empty",
            "pull_requests": 0,
            "issues": 0,
            "total_items": 0,
            "sections": 0,
            "channels": 0,
            "messages": 0,
            "kind": None,
        }
    ]


@pytest.mark.parametrize("bad", [None, "", "not-a-uuid"])
def test_bad_workspace_id_never_reaches_neo4j(bad):
    driver = SourceDriver()
    with pytest.raises(ValueError):
        fetch_source_summaries(driver, bad)
    assert driver.opened == 0


def test_jira_issues_are_summarised_per_site_and_scoped_to_the_workspace():
    driver = SourceDriver(
        jira_records=[{"source_ref": "https://acme.atlassian.net", "issues": 3}]
    )
    (summary,) = fetch_source_summaries(driver, WS)
    assert (summary.kind, summary.issues, summary.total_items) == ("jira", 3, 3)
    assert "i.workspace_id = $workspace_id" in JIRA_SOURCES_QUERY
