"""T-1.3: Jira Cloud behind the shared ``SourceAdapter`` contract.

``fetch`` pages through the selected projects' issues with the JQL search;
``write`` upserts them as ``JiraIssue`` nodes. The pipeline supplies the
``data_sources`` lease, sync status and failure notices, and fires the Connection
Agent once the import has succeeded. ``external_ref`` is the site URL: stable for
the life of the connection and what the Sources page shows.
"""

import uuid
from datetime import datetime
from typing import ClassVar

from neo4j import Driver

from app.jira.client import JiraClient, incremental_jql, initial_jql
from app.jira.graph import issue_row, write_jira_graph
from app.sources.base import (
    KIND_JIRA,
    FetchedSource,
    SourceAdapter,
    SourceError,
    SourceRateLimited,
    SourceUnauthorized,
)


class JiraAdapter(SourceAdapter):
    kind: ClassVar[str] = KIND_JIRA

    def __init__(
        self,
        client: JiraClient,
        *,
        connection_id: uuid.UUID,
        project_keys: list[str],
        since: datetime | None = None,
    ):
        """``since`` is the last fully successful sync; None means a full import.

        Raises ``InvalidSourceRef`` if no valid project is selected.
        """
        self._client = client
        self._connection_id = str(connection_id)
        self._project_keys = project_keys
        self._since = since
        # Built now so a bad selection fails before any lease is taken.
        self._initial_jql = initial_jql(project_keys)

    @property
    def external_ref(self) -> str:
        return self._client.site_url

    def fetch(self) -> FetchedSource:
        if self._since is None:
            jql = self._initial_jql
        else:
            jql = incremental_jql(
                self._project_keys, self._since, self._client.user_timezone()
            )
        issues = list(self._client.iter_issues(jql))
        return FetchedSource(
            external_ref=self.external_ref,
            display_ref=self.external_ref,
            counts={"issues": len(issues)},
            payloads={"issues": issues},
            changed=bool(issues),
        )

    def write(
        self,
        driver: Driver,
        fetched: FetchedSource,
        *,
        workspace_id: str | uuid.UUID,
    ):
        rows = [
            issue_row(
                issue,
                site_url=self.external_ref,
                source_ref=fetched.external_ref,
                connection_id=self._connection_id,
            )
            for issue in fetched.payloads["issues"]
        ]
        return write_jira_graph(
            driver, workspace_id=workspace_id, rows=rows, capture_snapshot=True
        )

    def describe(self, error: SourceError) -> str:
        if isinstance(error, SourceRateLimited):
            return "Jira rate limit reached"
        if isinstance(error, SourceUnauthorized):
            return "Jira rejected the stored credentials. Reconnect Jira."
        return str(error)

    def close(self) -> None:
        self._client.close()
