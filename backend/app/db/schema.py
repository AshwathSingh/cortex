"""Graph schema constraints for GitHub-derived nodes and connected repositories.

Locking these early so downstream consumers of the schema (node/edge detail
panels, canvas rendering) can build against stable node labels and id
properties.

Every node is scoped to one workspace by a ``workspace_id`` property. Graph
items use ``(id, workspace_id)`` for uniqueness; repository metadata uses
``(repo, workspace_id)``. Two workspaces can therefore connect the same repo
without sharing nodes.

Adding a label means adding its uniqueness constraint here and re-running
``scripts.init_graph_schema``; the script is idempotent, so that is safe on a
database that already holds data.

Neo4j Community has no existence constraints (and ``IS NODE KEY`` is Enterprise
only), so "every node carries a workspace_id" is enforced in
``app.github.mapper``, not by the database.
"""

from neo4j import Driver

# Pre-workspace constraints (T-7.2) made a GitHub id globally unique, which
# collapses two workspaces' copies of the same node into one -- the second
# ingestion would overwrite the first workspace's tag and empty its graph.
# Dropping them is what makes the composite constraints below meaningful.
LEGACY_CONSTRAINTS = [
    "DROP CONSTRAINT author_id_unique IF EXISTS",
    "DROP CONSTRAINT pull_request_id_unique IF EXISTS",
    "DROP CONSTRAINT issue_id_unique IF EXISTS",
]

CONSTRAINTS = [
    "CREATE CONSTRAINT repository_workspace_unique IF NOT EXISTS "
    "FOR (r:Repository) REQUIRE (r.repo, r.workspace_id) IS UNIQUE",
    "CREATE CONSTRAINT author_workspace_unique IF NOT EXISTS "
    "FOR (a:Author) REQUIRE (a.id, a.workspace_id) IS UNIQUE",
    "CREATE CONSTRAINT pull_request_workspace_unique IF NOT EXISTS "
    "FOR (p:PullRequest) REQUIRE (p.id, p.workspace_id) IS UNIQUE",
    "CREATE CONSTRAINT issue_workspace_unique IF NOT EXISTS "
    "FOR (i:Issue) REQUIRE (i.id, i.workspace_id) IS UNIQUE",
    # Uploaded documents (US-09). Both ids are prefixed strings -- see
    # ``app.uploads.graph`` for why that prefix is load-bearing.
    "CREATE CONSTRAINT document_workspace_unique IF NOT EXISTS "
    "FOR (d:Document) REQUIRE (d.id, d.workspace_id) IS UNIQUE",
    "CREATE CONSTRAINT document_section_workspace_unique IF NOT EXISTS "
    "FOR (s:DocumentSection) REQUIRE (s.id, s.workspace_id) IS UNIQUE",
    # Chat sources (US-08). Both ids are provider-prefixed strings -- see
    # ``app.sources.chat_graph`` for why that prefix is load-bearing.
    "CREATE CONSTRAINT channel_workspace_unique IF NOT EXISTS "
    "FOR (c:Channel) REQUIRE (c.id, c.workspace_id) IS UNIQUE",
    "CREATE CONSTRAINT message_workspace_unique IF NOT EXISTS "
    "FOR (m:Message) REQUIRE (m.id, m.workspace_id) IS UNIQUE",
    # Jira issues (US-13); ids are ``jira/<issue id>``.
    "CREATE CONSTRAINT jira_issue_workspace_unique IF NOT EXISTS "
    "FOR (j:JiraIssue) REQUIRE (j.id, j.workspace_id) IS UNIQUE",
    # Graph history events live beside workspace artifacts but are excluded
    # from graph reads by label. Their event id makes listener retries safe.
    "CREATE CONSTRAINT graph_mutation_event_unique IF NOT EXISTS "
    "FOR (e:GraphMutation) REQUIRE e.event_id IS UNIQUE",
]


# The composite constraints above lead with ``id``, so they cannot serve a lookup
# by workspace alone. These do: they make "everything in workspace X" (the delete
# cascade, US-05) a cheap seek instead of a scan of the whole graph.
INDEXES = [
    f"CREATE INDEX {label.lower()}_workspace_idx IF NOT EXISTS "
    f"FOR (n:{label}) ON (n.workspace_id)"
    for label in ("Repository", "Author", "PullRequest", "Issue")
] + [
    "CREATE INDEX graph_mutation_workspace_timeline IF NOT EXISTS "
    "FOR (e:GraphMutation) ON (e.workspace_id, e.occurred_at)"
]


def apply_constraints(driver: Driver) -> None:
    """Drop the pre-workspace constraints, then apply the composite ones and indexes.

    Idempotent: every statement is ``IF EXISTS`` / ``IF NOT EXISTS``. The drops
    run first because the old single-property constraints would otherwise keep
    enforcing global id uniqueness alongside the new ones.
    """
    with driver.session() as session:
        for statement in (*LEGACY_CONSTRAINTS, *CONSTRAINTS, *INDEXES):
            session.run(statement)
