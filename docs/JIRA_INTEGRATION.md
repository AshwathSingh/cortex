# Jira integration (US-13): spike notes (T-1.1)

Findings from the Jira Cloud REST API and how they map onto Cortex's existing
source pipeline. Scope: Jira Cloud, API-token auth, read-only, selected
projects, scheduled + manual sync. Out: Server/Data Center, OAuth 3LO,
webhooks, write-back, comments, attachments.

Not verified against a live site yet (no test site/token in this environment);
the T-1.2 validation call is the first real contact. Everything below comes
from the Jira Cloud v3 docs and the team's planning notes.

## API surface

| Need | Call | Notes |
| --- | --- | --- |
| Validate credentials | `GET /rest/api/3/myself` | 200 valid, 401 invalid |
| List projects | `GET /rest/api/3/project/search` | `startAt`/`maxResults`/`isLast` |
| Search issues | `POST /rest/api/3/search/jql` | **not** `/search` (removed) |

- **Auth:** HTTP Basic `email:apiToken`, base URL `https://<site>.atlassian.net`.
  Normalise user input: add `https://`, strip path/trailing slash, require an
  `*.atlassian.net` host (this also blocks SSRF to arbitrary hosts).
- **Pagination of `/search/jql`:** opaque `nextPageToken` + `isLast`; no
  `startAt`, no total. Fetch sequentially. Guard against the known repeat-token
  bug: stop on a repeated token, a page whose keys equal the previous page's, or
  a hard page cap; log a warning.
- **Fields requested:** `summary,description,status,assignee,issuetype,priority,created,updated,project`.
- **JQL:** initial `project in (A, B) ORDER BY updated ASC`; incremental adds
  `AND updated >= "yyyy/MM/dd HH:mm"`. Minute granularity in the *Jira user's*
  time zone, so subtract a 5 min overlap and rely on idempotent upsert.
- **Errors:** 429 → honour `Retry-After`, else exponential backoff + jitter;
  401/403 → `SourceUnauthorized`; 5xx → retry with backoff, then `SourceAPIError`.
- **Descriptions** are ADF JSON; convert to plain text (paragraph, heading,
  lists, code block, mention, link, hardBreak).

## Field mapping

| Artifact | Jira |
| --- | --- |
| id / external id | `issue.id` (key can change when an issue moves) |
| title | `"KEY: summary"` |
| body | ADF description → text |
| status / statusCategory | `status.name` / `status.statusCategory.key` |
| assignee, priority | `displayName` / `name`, both nullable |
| issueType | `issuetype.name` |
| created / updated | `created` / `updated` |
| sourceUrl | `https://<site>.atlassian.net/browse/<KEY>` |

## How it fits the existing code

- **Adapter:** `app/sources/jira.py`, a `SourceAdapter` subclass with
  `KIND_JIRA = "jira"` in `app/sources/base.py`. `fetch()` reads, `write()`
  upserts in one transaction, errors are the existing `Source*` taxonomy, so
  `pipeline.run_ingestion` already gives us the `data_sources` lease, the sync
  status view, failure notifications (`FailureCategory.AUTH`/`RATE_LIMIT`) and
  the `ArtifactIngested` event that triggers the Connection Agent. No new UI for
  sync status.
- **Credentials:** the chat providers' `source_credentials` table holds a
  per-workspace encrypted `access_token` (Fernet via `EncryptedString`). Jira
  needs site URL + email + token. Plan: add a `jira_connections` table (mirrors
  the connection fields in the story) with `encrypted_api_token` using
  `EncryptedString`, rather than overloading `source_credentials`, which has one
  opaque token and no place for email, project keys or the sync cursor.
- **Graph:** new `JiraIssue` label. Per `app/sources/README.md` that means a
  uniqueness constraint in `app.db.schema`, an entry in `GRAPH_LABELS`, the
  node-details `Literal`, and `GraphNodeType` in `apps/web/src/lib/api-types.ts`.
  Merge key `(id=issue.id, workspace_id)`; stamped with `connection_id` so
  "remove all Jira data" can scope its delete.
- **Permissions:** `Permission.SOURCES_WRITE` for connect/sync/disconnect;
  viewers read status only.
- **Sync-on-update rule:** re-run the Connection Agent only when summary or
  description changed; compare a content hash (the agent already has
  `content_hash`) before emitting.

## Open points for later tasks

- Scheduler: no job runner was found in `app/` (the pipeline README defers a
  queue). T-1.5 needs to check how the Connection Agent's async job is run and
  reuse it, or add the smallest interval loop.
- Moved issues (project change) keep their `issue.id`, so they update in place.
- Deleted issues in Jira are not reported by JQL; the existing T-12.3 reconcile
  pass would drop them on a *full* import, but an incremental sync cannot. Out
  of scope; noted.
