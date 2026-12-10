# Cortex backend — local dev setup

Use the root [Getting started](../README.md#getting-started) workflow:

```bash
npm run setup
npm run db:setup
npm run dev:watch
```

This uses Python 3.13.4, installs all backend dependencies from the hashed
`requirements.txt` lockfile, and initializes both schemas. Keep direct dependency
constraints in `requirements.in`; regenerate the lockfile when those change.
The setup command generates `.env` only when it does not exist and never resets
database volumes. For backend-only work after setup:

```bash
cd backend
.venv/bin/python -m uvicorn app.main:app --reload --env-file ../.env
```

The commands below are available for individual schema and integration checks.

## 5. Initialize the Neo4j graph schema (T-7.1 / T-7.2)

```
python -m scripts.init_graph_schema
```

Applies workspace-scoped uniqueness constraints for connected repositories,
authors, pull requests, and issues.
Safe to re-run (`IF NOT EXISTS`).

Verify:

```
docker compose exec -T neo4j sh -c 'cypher-shell -u "$NEO4J_USER" -p "$NEO4J_PASSWORD" "SHOW CONSTRAINTS"'
```

This reads the credentials from inside the `neo4j` container (which Compose fills in
from your `.env`), so it works with whatever user/password you set — no need to type
them, and no need to hardcode `neo4j`/`cortexgraph`. Note it's single-quoted: if you
instead run `cypher-shell -u "$NEO4J_USER" ...` directly (outside `sh -c '...'`), those
variables come from _your own shell's_ environment, not `.env`, and will be empty
unless you've separately exported them (e.g. `set -a && source .env && set +a`).

Neo4j browser UI: <http://localhost:7474> (user/password from `.env`).

## 6. Test Postgres connectivity

Quick readiness check:

```
docker compose exec -T postgres pg_isready -U cortex -d cortex
```

Run a query via `psql` inside the container:

```
docker compose exec -T postgres psql -U cortex -d cortex -c "SELECT version();"
```

Or drop into an interactive shell:

```
docker compose exec postgres psql -U cortex -d cortex
```

From Python/FastAPI, connect using `DATABASE_URL` from `.env`
(`postgresql+psycopg://cortex:cortex@localhost:5432/cortex`).

Apply the relational schema through the project preflight wrapper:

```
python -m scripts.init_postgres_schema
```

The wrapper detects databases created by the older `create_all` bootstrap before
running Alembic. If it reports a legacy schema, back up anything you need and reset
only the local Postgres schema before retrying:

```
docker compose exec -T postgres psql -U cortex -d cortex \
  -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
python -m scripts.init_postgres_schema
```

The migrations create `users`, `workspaces`, `workspace_memberships`, and
`user_sessions`. Passwords and session tokens are stored only as hashes.

Verify:

```
docker compose exec -T postgres psql -U cortex -d cortex -c "\dt"
```

## 8. Create workspaces locally (US-41)

Signed-in users create workspaces through the API (`POST /api/workspaces`,
US-2; see step 9) or the web app's **New workspace** page. This script is for
seeding test data: it talks to Postgres directly, so it works whether or not the
API is running.

`trial` adds the scenario that exercises every US-41 acceptance criterion --
two users, four workspaces, five memberships -- and prints the curl commands
to check them, with the ids already filled in:

```
python -m scripts.dev_workspace trial
```

**`trial` only adds. `--reset` only deletes.** They are separate operations and
neither does the other's job. To start from empty:

```
python -m scripts.dev_workspace --reset     # deletes all users, workspaces, memberships
python -m scripts.dev_workspace trial       # adds the scenario back (2 users, 4 workspaces and 5 memberships)
```

Running `trial` on top of an existing trial is refused by the unique constraint
on the trial users -- nothing is deleted or half-written, so re-run `--reset`
first.

Building rows by hand instead:

```
python -m scripts.dev_workspace create-user --github-id 1001 --name "You" --email you@example.com --password "local-development-password"
python -m scripts.dev_workspace create-workspace --owner <user-id> --name "Cortex"
python -m scripts.dev_workspace add-member --workspace <ws-id> --user <user-id> --role VIEWER
python -m scripts.dev_workspace list
```

## 9. Run the API

Once you have initialized the postgres schema, created some users (either via `trial` or you did it yourself), you can run:

```
uvicorn app.main:app --reload
```

to start the server.

Email/password authentication uses an HttpOnly, SameSite session cookie. Session
tokens are hashed in Postgres and can be revoked through logout. Set
`SECURE_COOKIES=true` outside local HTTP development.

```
curl -c /tmp/cortex.cookies -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"local-development-password"}' \
  http://127.0.0.1:8000/api/auth/login
curl -b /tmp/cortex.cookies http://127.0.0.1:8000/api/workspaces
```

The curl commands after running `trial` will give you a more detailed breakdown.

Create a workspace (US-2). The caller becomes its `OWNER`; `description` is
optional. Names are 1–100 characters, descriptions up to 1000. A name the caller
already owns (case-insensitive) returns `409`, and invalid input returns `422`.

```
curl -b /tmp/cortex.cookies -H "Content-Type: application/json" \
  -d '{"name":"Apollo","description":"Launch plans"}' \
  http://127.0.0.1:8000/api/workspaces
```

A workspace the caller holds no role on returns `403`, and so does a workspace
id that does not exist — the two are deliberately indistinguishable so nobody
can probe which ids are real.

Verify the Postgres connection at <http://localhost:8000/api/health/database>.

## 10. GitHub sign-in (US-1)

One-time setup per developer:

1. Create an OAuth app at <https://github.com/settings/developers> →
   **New OAuth App**. Homepage URL `http://localhost:3000`, **Authorization
   callback URL** `http://localhost:3000/auth/github/callback` (must equal
   `GITHUB_OAUTH_REDIRECT_URI`).
2. Copy the client ID and a generated client secret into `.env` as
   `GITHUB_CLIENT_ID` / `GITHUB_CLIENT_SECRET`.
3. Generate `TOKEN_ENCRYPTION_KEY`:
   `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`
4. Apply migrations: `python -m scripts.init_postgres_schema`.

Until all three values are set, `/api/auth/github/*` returns `503`.

Flow: "Continue with GitHub" → `GET /api/auth/github/login` records a one-time
`oauth_transactions` row (hashed `state` + PKCE verifier), sets a 10-minute
`state` cookie and redirects to GitHub with an S256 `code_challenge` → GitHub
redirects to the frontend page `/auth/github/callback` → it `POST`s
`{code, state}` to `/api/auth/github/callback` → the transaction is deleted
before GitHub is contacted, so each state works once → the code is exchanged
together with the verifier → session cookie set, redirect to `/workspaces`.
A state mismatch, replayed or expired state, rejected code or GitHub account
with no verified email returns `401` and creates nothing.

GitHub tokens are stored Fernet-encrypted in `github_credentials` and never
included in an API response. Classic OAuth App tokens do not expire. If GitHub
issues expiring tokens (a GitHub App with token expiration on), the refresh
token and both expiry times are stored too, and
`app.services.github_credentials.get_github_access_token` refreshes on demand.
Postgres is opened with `hide_parameters=True`, so bound values never appear in
SQL logs or database error messages.

A GitHub email that matches an existing email/password account returns `409`
rather than linking the two: signup emails are not verified, so auto-linking
would let whoever registered the address first take over the GitHub user's
account.

### Rotating the token key

1. Generate a new key. Set it as `TOKEN_ENCRYPTION_KEY`, move the old one to
   `TOKEN_ENCRYPTION_PREVIOUS_KEYS`, restart the API. Both keys now decrypt; new
   writes use the new key.
2. `python -m scripts.rotate_token_key` re-encrypts every stored token.
3. Remove the old key from `TOKEN_ENCRYPTION_PREVIOUS_KEYS` and restart.

If a key is lost, nobody is locked out: signing in with GitHub overwrites the
stored token without reading it, and code that reads a token gets
`GitHubReauthRequired` (and the row is deleted) instead of a crash. To clean up
eagerly, run `python -m scripts.rotate_token_key --purge-unreadable`.

### Rate limiting

Both `/api/auth/github/*` endpoints allow `OAUTH_RATE_LIMIT_PER_MINUTE` requests
per client IP and return `429` with `Retry-After` beyond that. Counters live in
process memory, so with several workers or hosts each keeps its own; move them
to a shared store before scaling out. Behind a proxy, run uvicorn with
`--proxy-headers --forwarded-allow-ips=<proxy ip>` so it limits real client
IPs, not the proxy's (127.0.0.1 is trusted by default).

### Dependency audit

```
pip install pip-audit   # in a separate venv, so it is not a project dependency
pip freeze > /tmp/installed.txt && pip-audit -r /tmp/installed.txt --no-deps --disable-pip
```


### Local Ollama assistant

Run `ollama list` to choose an installed model. Set these in the private `.env`
used to start the backend, then restart it:

```dotenv
ASSISTANT_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3.5:4b-mlx
ASSISTANT_TIMEOUT_SECONDS=90
```

Ollama must be running and the model must already be installed. The provider
retrieves workspace-scoped Neo4j evidence, validates source quotations, and drafts
cited conversational explanations. A separate model grounding check can reject
unsupported prose, which falls back to the validated quotations. This is a model
check, not a correctness guarantee. Missing source text receives a clarification;
relationship metadata is never treated as a source quotation. Model/graph failures
produce retryable errors. The placeholder
remains the default unless `ASSISTANT_PROVIDER=ollama` is set.

Retrieval follows at most two hops over active artifact relationships, with four
keyword seeds and eight sources total. Each hop is workspace-scoped; author/channel
hubs and section-to-document-to-sibling fanout are excluded. Citation `path` values
preserve actual edge direction and distinguish inferred, manual, and structural links.
Full artifact IDs stay in server-owned citations; prompts use compact path context.

`CORTEX_TEST_OLLAMA=1` enables live model tests in
`tests/test_assistant_pipeline.py` and `tests/test_assistant_graph_benefits.py`.
The latter compares traversal against `expand_graph=False` keyword retrieval and
checks that a two-hop source supplies an otherwise unavailable answer. They use reserved test graph workspaces.
The chat's **Stop waiting** control cancels the browser request; it does not
promise immediate cancellation of server-side inference.


### Compare graph retrieval with keyword search

From `backend/`, run a human-labelled corpus against the current graph:

```sh
python -m scripts.evaluate_assistant corpus.json --env-file /path/to/.env --output report.json
```

The command is read-only and does not call a model by default. Add `--ollama` to
compare cited answers using the configured local model. Reports contain questions,
node IDs, and (with inference enabled) answers; keep workspace reports private.
Example corpus (replace the workspace UUID and node IDs):

```json
{"cases": [{
  "id": "linked-decision",
  "workspace_id": "00000000-0000-4000-8000-000000000001",
  "question": "Why did delivery handling change?",
  "relevant_node_keys": ["Issue:1", "PullRequest:2", "DocumentSection:upload/example/0"],
  "distractor_node_keys": ["Issue:3"],
  "expected_paths": {"DocumentSection:upload/example/0": [
    ["PullRequest:2", "Issue:1", "IMPLEMENTS"],
    ["PullRequest:2", "DocumentSection:upload/example/0", "DECIDED_IN"]
  ]},
  "expected_answer_terms": ["retry", "outage"]
}]}
```

Use complete human relevance labels before interpreting precision. Reports include
recall, precision, annotated distractors, exact expected paths, path continuity,
unknown-question empty results, and latency. Optional answer metrics measure cited
sources and expected terms, not factual correctness. Workspace readiness counts
active traversable links separately from author/channel hubs: zero usable links
means traversal cannot add connected evidence. Single-run timings are diagnostic;
repeat runs on a fixed snapshot for meaningful performance comparisons.

The five-case controlled corpus covers a linked decision, implementation, chat
thread, unrelated document, and unknown topic. To save its report while testing:

```sh
CORTEX_EVALUATION_REPORT=/tmp/controlled-report.json pytest -q tests/test_assistant_graph_benefits.py
```

Extend with paraphrases, misleading keywords, high-degree nodes, reversed paths,
rejected/stale links, cross-workspace records, and questions requiring abstention.
Keep a held-out set and review generated claims against passages independently.

### Document text coverage

PDF extraction repairs common word-per-line fragmentation and Latin ligatures.
Plain heading detection requires an isolated heading with substantive following
text. The 500-section ceiling now rejects an oversized document with HTTP 422
before graph writes instead of silently discarding its tail. Existing uploads
must be reuploaded from the original file to benefit; raw upload bytes are not
retained. Scanned PDFs still require OCR outside this pipeline.


### Local startup with Infisical

Use an authenticated personal Infisical login and wrap the local launcher:

```sh
# From backend/, with the backend virtual environment activated:
infisical run --projectId=YOUR_PROJECT_ID --env=dev --path=/ -- \
  python -m scripts.run_local --env-file /path/to/local/.env -- \
  --reload --host 127.0.0.1 --port 8000
```

The root `npm run dev:watch` uses the same launcher. It can also be wrapped in
`infisical run`; set `CORTEX_ENV_FILE` and, for a worktree reusing a virtualenv,
`CORTEX_BACKEND_PYTHON` as appropriate. Stop an existing backend first: the
watchdog deliberately leaves an already-running healthy service untouched.

The explicit local file wins for `DATABASE_URL`, `NEO4J_URI`, `NEO4J_USER`,
`NEO4J_PASSWORD`, `TOKEN_ENCRYPTION_KEY`, `TOKEN_ENCRYPTION_PREVIOUS_KEYS`,
`SECURE_COOKIES`, and `SESSION_TTL_DAYS`. Injected external-service credentials
(including a personal `JEV_API_KEY` override) take precedence over local fallback
values. This avoids using remote database settings or a different encryption key
against local stored records. Values are not printed or exported to another file.
Use the normal deployment entry point for deployed environments.

The connection summary's `enabled` flag confirms key configuration, not remote
credential validity. Startup does not initiate a connection sweep; ingestion and
the retry endpoint can invoke paid Jev inference.

### High-priority flag email (US-33)

Configure SMTP in the repository-root `.env` to email active members when a new
unreviewed HIGH-priority flag is raised. Delivery uses STARTTLS by
default; set `SMTP_STARTTLS=false` only for a trusted local SMTP relay. `SMTP_HOST`
and `SMTP_FROM_EMAIL` are required to enable delivery. `SMTP_USERNAME` and
`SMTP_PASSWORD` are optional for relays that do not require authentication.
`CORTEX_BASE_URL` sets the origin used by the direct review link. Email delivery
errors are logged and do not discard a saved contradiction.
