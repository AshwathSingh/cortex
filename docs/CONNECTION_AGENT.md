# Connection Agent (US-23)

Detection runs only after an editor confirms **Suggest relationships** in the Graph view.
Sync, uploads, deletion, page loads, and assistant queries never schedule a detection run.
Opening the dialog fetches a read-only comparison estimate; cancelling makes no Jev request.
The confirmation includes the estimate revision. Changed sources or settings require a new estimate.

**Run** (`app/agent/service.py`): find artifacts (PullRequest, Issue, DocumentSection) whose content hash
differs from the last analysed one -> pre-filter candidates in the same workspace
(`candidates.py`: explicit refs, shared keywords, author, time; top N) -> one Jev request per pair with
nine directed/symmetric Noul questions in that one request (`relationships.py`, all wording there) -> the best type wins
(a specific type beats a vaguer one within 0.05) -> route by probability -> upsert via
`app/graph/mutations.py` (the audit-log hook: `add_mutation_listener`).

| probability | result |
|---|---|
| `> CONNECTION_AGENT_CONFIDENCE_THRESHOLD` (0.8) | Inferred `AGENT_RELATIONSHIP` edge, `status=active` |
| floor (0.4) through threshold (0.8), inclusive | `status=pending_review`, shown in "Review suggestions" |
| below | discarded |

Edge properties are snake_case like the manual edges: `id, workspace_id, relationship_type, origin,
source_agent, model_version, status, confidence, evidence, dedup_key, reviewed_by, reviewed_at,
created_at, updated_at`. Manual edges (`MANUAL_RELATIONSHIP`) count as `origin=manual, status=active`.
Scores are estimates, not verification; auto-added edges retain `origin=agent`. Existing active edges
are not retroactively downgraded by the new threshold.

**Cost and progress:** `CONNECTION_AGENT_MAX_PAIRS_PER_RUN` defaults to 100 and must be at least
`CONNECTION_AGENT_MAX_CANDIDATES` (10). The worker never considers more than the confirmed bound.
With three transport retries, 100 comparisons can mean up to 400 HTTP requests; the dialog discloses
this upper bound. Protected pairs may be skipped. Runs stop between artifacts when the next artifact
would exceed the limit, preserving completed content hashes for the next explicit request.
There is no durable per-pair verdict cache: a pair may be reconsidered when an endpoint still needs analysis.

**Scheduling:** queued/running jobs reject duplicate requests rather than queuing another sweep.
Status and duplicate protection are process-local; use one API worker until distributed job leasing is added.
Restarting the process interrupts a run; a later explicit request can retry unfinished artifacts.

**For teammates:** every edge read must use `active_edge("r")` from `app/graph/queries.py`
(excludes `pending_review` and `rejected`). A user-removed agent edge is kept as `rejected` (tombstone),
so the pair is never re-suggested; a manual edge between two artifacts also stops the agent.

**Failure:** a Jev failure marks that artifact `analysis_status=failed` (retried with backoff first),
logs without content/secrets, and the next run or `POST .../connections/retry` picks it up again.

**API:** `GET .../connections/summary|suggestions` for members; `GET .../connections/plan` and
`POST .../connections/detect` with `{revision}` for editors (`sources.write`). Review uses
`POST .../connections/suggestions/{id}/approve|reject`. The legacy explicit `POST .../connections/retry`
uses the same run limit. Viewers cannot initiate paid detection or review mutations.
