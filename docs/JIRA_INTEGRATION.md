# Jira integration (US-13)

How Jira Cloud is ingested, and the spike findings (T-1.1) behind it. Scope: Jira Cloud, API-token auth, read-only, selected
projects, scheduled + manual sync. Out: Server/Data Center, OAuth 3LO,
webhooks, write-back, comments, attachments.

Checked against a real Jira Cloud site during development (credentials, project
listing, `search/jql` pagination, field shapes).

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

## As built

| Piece | Where |
| --- | --- |
| Client: URL normalisation, validate, projects, paginated search, retries | `backend/app/jira/client.py` |
| ADF to plain text | `backend/app/jira/adf.py` |
| Issue to `JiraIssue` node mapping, removal preview | `backend/app/jira/graph.py` |
| Adapter (initial and incremental) | `backend/app/sources/jira.py` |
| Scheduler | `backend/app/jira/scheduler.py` (`JIRA_SYNC_INTERVAL_MINUTES`, 0 = off) |
| Connection row, status, cursor | `backend/app/models/jira_connection.py`, `services/jira_connections.py` |
| Endpoints | `api/jira.py` (connect, projects, preview, disconnect), `api/ingest.py` (`POST /api/ingest/jira`) |
| UI | `jira-connect.tsx`, `jira-disconnect.tsx`; "Sync now" on the Sources row |

- **Sync.** First run is a full import; afterwards `updated >= <cursor - 5 min>`
  written in the Jira user's time zone (read from `/myself`). The cursor moves
  to the *start* of a sync only after it fully succeeds. Changing the selected
  projects resets it (a new project needs its full history).
- **Lock.** The `data_sources` lease the pipeline already takes is the
  per-connection lock: a scheduled sync that meets a running manual one skips,
  and a manual one answers 409.
- **Errors.** 429 waits for `Retry-After` (up to 30s, else it is reported and the
  sync pauses), 5xx and network errors back off with jitter, 401/403 are never
  retried. Connection status: `auth_error` pauses the schedule until the user
  enters a new token (the pipeline's failure record also feeds the existing
  ingestion-failure notice); `rate_limited` and `error` keep retrying on the
  schedule; a successful sync returns to `connected`.
- **Agent cost.** `JiraIssue` is an agent artifact. The agent hashes title + body
  only, so a status-only or assignee-only change is not re-analysed.
- **Disconnect.** Keep data (default): token deleted, row kept, cursor kept, so a
  reconnect resumes and re-links by issue id. Remove all: the same, then the
  shared `remove_source` deletes this site's artifacts and every attached edge
  (journalled, resumable, audited as `user:<id>`), and the cursor is cleared.
  Removing the Jira row from the Sources page does the same.

## Known limits

- The scheduler is an in-process thread (see the note in `scheduler.py`).
- Issues deleted in Jira are not removed from the graph: JQL cannot report them,
  and incremental sync only sees updates. A full re-import does not prune either.
- The raw ADF is not stored, only its plain-text rendering.
- "Remove all" runs synchronously inside the request (like other source
  removals), not as a queued background job.
- Status `syncing` is not used: the Sources row already shows "Syncing…" from the
  pipeline's lease, and a crash would otherwise leave the connection stuck.
