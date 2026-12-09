# Reviewing flags (US-29 to US-32) - run and test

Run the backend as in [INVITES.md](INVITES.md), then apply the new migration: `alembic upgrade head` (adds `flag_reviews` and `contradiction_findings`). The contradiction check needs `JEV_API_KEY`, the same key as the [Connection Agent](CONNECTION_AGENT.md); everything else works without it.

## Test

```bash
cd backend
python -m pytest tests/test_flag_reviews_api.py tests/test_contradiction_check.py tests/test_contradiction_rules.py tests/test_contradiction_artifacts.py -q
```

```bash
cd apps/web
npx vitest run src/components/review src/lib/flag-markers.test.ts src/components/graph/graph-inspector-flags.test.tsx
```

## What each story added

| Story | Where | What |
| --- | --- | --- |
| US-29 | Review queue | Awaiting / Reviewed views with counts, severity counts in the filter, "Nothing left to review" once every flag is reviewed |
| US-30 | `app/pruning/contradictions.py`, `contradiction_check.py`, `artifacts.py` | Jev judges candidate pairs by meaning, across pull requests, issues, document sections, Jira issues and Slack/Discord messages; each flag's evidence shows the fact beside the threshold that raised it; a removed item is reported as gone |
| US-31 | Graph | Warning triangle on nodes with a flag awaiting review, a "Flagged for review" legend entry while any is on screen, and an inspector section linking to the flag |
| US-32 | Review queue, `POST`/`DELETE /flags/{id}/review` | Resolve, dismiss with an optional reason, undo; viewers read only |

## Rules

| Request | Who | Does |
| --- | --- | --- |
| `GET /flags` | any member | every flag, each with `review` (null while awaiting) and `source` (`rule`, `jev`, `rule+jev`) |
| `POST /flags/{id}/review` | `sources.write` | `{"decision": "resolved" \| "dismissed", "reason"?}`; replaces any earlier review |
| `DELETE /flags/{id}/review` | `sources.write` | undo, back to awaiting |
| `GET /flags/contradictions/status` | any member | whether Jev is configured, and the last run |
| `GET /flags/contradictions/plan` | `sources.write` | what a run would send, with a `revision` |
| `POST /flags/contradictions/check` | `sources.write` | `{"revision"}` from the plan; 409 if it went stale |

- **A review sticks until the facts change.** Each flag carries a fingerprint of only what its rule looked at (state and last activity for out-of-date, description and author for thinly supported, both items' text for a contradiction). A review is applied while the fingerprint matches; once the facts change the flag is awaiting review again. Idle days are deliberately not part of it, so a reviewed stale item is not re-raised every day it stays stale.
- **Jev never writes the reasoning.** Jev answers five yes/no questions with probabilities (`QUESTIONS` in `contradictions.py`). The code decides a contradiction when "cannot both hold" ≥ 70% *and* "same subject" ≥ 60%, and builds the explanation from the answers Jev leaned yes on. The same-subject guard is what stops two items that merely share a topic from being raised.
- **Paid analysis only on request.** Same contract as the Connection Agent: an editor sees the estimate, agrees, and it runs in the background. Every judged pair is stored, contradiction or not, so an unchanged pair is never sent twice.
- **Chat is compared too.** The check reads the Connection Agent's artifacts plus `Message` nodes (`CHECKED_LABELS` in `artifacts.py`), without widening the agent's own label set. A message is titled by its channel and opening words. Short chat ("ok", "lgtm") never shares enough words with anything to become a candidate, so it costs nothing.
- **Cheap as the workspace grows.** Only candidate pairs are sent (`find_candidates`: an explicit reference or two shared distinctive words), at most 5 per item and 100 per run. A run that hits the limit stops cleanly and the next one carries on.
- The workspace dashboard's "active flags" is the awaiting-review count from the same function, so the two never disagree.
