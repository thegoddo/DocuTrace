# DocuTrace

A small Python service that answers one procurement question — **"What are the payment terms?"** for a supplier — with the exact supporting source lines, from a document feed that sends duplicates, arrives out of order and withdraws documents.

It is built to **not answer confidently when it shouldn't**: stale revisions never overwrite newer ones, withdrawn documents stay withdrawn, Finance-only evidence is invisible to Operations (and its absence looks exactly like "no such supplier"), two companies with identical supplier names and document IDs never see each other's data, and disagreeing documents produce `conflicting_evidence` instead of a guess.

| | |
|---|---|
| Stack | Python 3.12 · FastAPI · SQLAlchemy 2 (ORM) · psycopg 3 · PyJWT · uv |
| Database | Neon Postgres (deployed) · local Postgres 17 container (development and tests) |
| Schema | Versioned plain-SQL migrations in [`migrations/`](migrations) |
| Hosting | Docker image on Render ([`render.yaml`](render.yaml)), next to Neon in `ap-southeast-1`: **https://docutrace-758n.onrender.com** |
| Operations | [`docs/OPERATIONS.md`](docs/OPERATIONS.md) |
| Evidence | [`docs/evidence/`](docs/evidence): test run, migration rehearsal, smoke check |

---

## Contents

1. [Quick start (clean checkout)](#1-quick-start-clean-checkout)
2. [API](#2-api)
3. [How it works](#3-how-it-works)
4. [Database connections, pooling and secrets](#4-database-connections-pooling-and-secrets)
5. [Deploying to Neon + Render](#5-deploying-to-neon--render)
6. [Releases and stopping a bad one](#6-releases-and-stopping-a-bad-one)
7. [Tests](#7-tests)
8. [CLI examples and offline fallback](#8-cli-examples-and-offline-fallback)
9. [Repository map and history](#9-repository-map-and-history)
10. [Use of coding assistants](#10-use-of-coding-assistants)

---

## 1. Quick start (clean checkout)

Prerequisites: [uv](https://docs.astral.sh/uv/), and Docker or Podman for a local Postgres.

```bash
# 1. dependencies (exact versions from uv.lock; uv fetches Python 3.12 if needed)
uv sync

# 2. local Postgres 17 on port 5433, plus an empty docutrace_test database for tests
docker compose up -d                    # or: podman compose up -d

# 3. configuration: copy the template, then set JWT_SECRET
cp .env.example .env
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"   # paste as JWT_SECRET in .env

# 4. schema
uv run python -m app.migrate            # -> applied: 001_init, 002_..., 003_...

# 5. demo credentials (6 identities; secrets go to the git-ignored .secrets/ folder)
uv run python -m scripts.create_credentials

# 6. run the API
uv run uvicorn app.main:app --port 8000

# 7. in a second terminal: replay the fixture feed, then ask a question
uv run python -m scripts.replay
uv run python -m scripts.ask alder_operations_reader "Kite Bearings"
```

> **Windows note:** use `127.0.0.1`, not `localhost`, in database URLs. With Postgres in WSL/Podman, `localhost` tries IPv6 first and stalls for about 20 seconds per connection. `.env.example` already uses `127.0.0.1`.

For a **clean replay**, use a fresh database (drop and recreate it, or use a new Neon branch). Replaying again on the same database is safe and returns `retry` for every accepted event, plus the same intentional `409`.

Expected fixture replay on a fresh database:

```
line   1  alder_feed  evt-001   terms-01  rev 1   -> HTTP 200 applied
line   2  birch_feed  evt-001   terms-01  rev 1   -> HTTP 200 applied             (same IDs, other company)
line   3  alder_feed  evt-002   terms-01  rev 3   -> HTTP 200 applied
line   4  alder_feed  evt-003   terms-01  rev 2   -> HTTP 200 stale               (arrived late)
line   5  alder_feed  evt-002   terms-01  rev 3   -> HTTP 200 retry               (same event again)
line   6  alder_feed  evt-004   terms-01  rev 2   -> HTTP 200 duplicate_revision  (new ID, same content)
line   7  alder_feed  evt-005   terms-02  rev 1   -> HTTP 200 applied
line   8  alder_feed  evt-006   terms-03  rev 4   -> HTTP 200 applied             (withdrawal marker)
line   9  alder_feed  evt-007   terms-03  rev 3   -> HTTP 200 stale               (cannot resurrect)
line  10  alder_feed  evt-008   terms-04  rev 1   -> HTTP 200 applied
line  11  alder_feed  evt-009   terms-05  rev 2   -> HTTP 200 applied
line  12  alder_feed  evt-010   terms-01  rev 2   -> HTTP 409 conflict            (intentional: rev 2 said something else)
summary: 200 applied: 7, 200 duplicate_revision: 1, 200 retry: 1, 200 stale: 2, 409 conflict: 1
```

---

## 2. API

All endpoints except health checks and login need `Authorization: Bearer <JWT>`.

### `POST /auth/token`: log in

```json
{"identity": "alder_feed", "secret": "<from .secrets/demo_credentials.env>"}
```
→ `200 {"access_token": "eyJ…", "token_type": "bearer", "expires_in": 3600, "company": "alder", "role": "feed"}`
→ `401` for an unknown identity *or* a wrong secret (the same response, so identities can't be probed).

### `POST /events`: ingest one feed event (role `feed`)

```json
{"event_id": "evt-001", "document_id": "terms-01", "revision": 1, "operation": "upsert",
 "supplier": "Kite Bearings", "visibility": "operations", "excerpt": "…\nPayment terms: net 30 days."}
```
A `withdraw` sends only `event_id`, `document_id`, `revision` and `operation`. There is no company field: the company comes from the credential.

| HTTP | `status` | Meaning |
|---|---|---|
| 200 | `applied` | Highest revision so far; it is now the document's current state |
| 200 | `stale` | Older than the current revision; recorded, current state untouched |
| 200 | `retry` | Same `event_id` with identical JSON (key order ignored); not re-applied. `original_status` gives the first outcome |
| 200 | `duplicate_revision` | New `event_id`, same document, revision and business fields |
| 409 | `conflict` (`error: event_id_reused`) | Same `event_id`, different contents |
| 409 | `conflict` (`error: revision_conflict`) | Same document and revision, different business fields, even if that revision is stale |
| 422 | — | Malformed: missing or blank fields, wrong types (no coercion: `"1"`, `1.0` and `true` are rejected as a revision), unknown fields, upsert fields on a withdraw. Nothing is written |
| 401 / 403 | — | Missing or invalid token / a reader credential |
| 503 | `error` (`retryable: true`) | Database error; the transaction was rolled back, so resend the same event |

### `POST /answers`: ask the question (roles `operations_reader`, `finance_reader`)

```json
{"supplier": "Kite Bearings", "question": "What are the payment terms?"}
```

| `status` | Returned when | Body |
|---|---|---|
| `answered` | All visible supporting lines agree | `net_days`, `citations` |
| `conflicting_evidence` | Visible supporting lines disagree | `net_days: null`, all `citations` |
| `insufficient_evidence` | No visible supporting line, **or** an unknown supplier, **or** only hidden evidence (all three look identical) | `net_days: null`, `citations: []` |

Each citation is `{"document_id", "revision", "line"}`, where `line` is the exact supporting line. Always `200` for these three outcomes.

- The question matches case-insensitively after trimming; anything else returns `422 {"status": "unsupported_question"}`.
- The supplier matches case-insensitively and exactly after trimming (`"kite"` does not match `"Kite Bearings"`).
- A line supports a term only if the **whole line** is `Payment terms: net N days.` with N a positive integer (`net 0`, `net 030`, a missing full stop, extra text on the line and different casing all don't count).

### Health

- `GET /healthz`: is the process up? Makes no database call.
- `GET /readyz`: `200 {"status": "ready", "schema_version": "003_…"}` only if the database is reachable and migrated, otherwise `503`.

---

## 3. How it works

```
router (HTTP, auth, validation)  →  service (decisions, one transaction)  →  Postgres
app/routers/events.py               app/services/ingest.py
app/routers/answers.py              app/services/answers.py
```

### Tables ([`migrations/001_init.sql`](migrations/001_init.sql))

| Table | One row per | Role |
|---|---|---|
| `credentials` | identity | Hashed secret, **company** and **role**: the server-side source of truth |
| `documents` | (company, document) | **Current state.** `/answers` reads only this table. It is also the row that serialises writers of one document |
| `document_revisions` | (company, document, revision) | Every revision ever seen, with a hash of its business fields, so a duplicate can be told from a conflict even for stale revisions |
| `events` | (company, event_id) | Every accepted event: canonical payload hash and outcome. Rejected events are not stored, so a replay of them gets the same answer |

Every key starts with `company_id`, so Alder's `terms-01` and Birch's `terms-01` are different rows.

### One `POST /events` transaction

1. **Seen this `event_id`?** Compare the SHA-256 of the canonical JSON (sorted keys): equal → `retry`, different → `409`.
2. **Lock the document**: `INSERT … ON CONFLICT DO NOTHING`, then `SELECT … FOR UPDATE`. Concurrent writers of the same document now queue.
3. **Seen this revision?** Equal business hash → `duplicate_revision`, different → `409`.
4. **Compare with the current revision**: higher → `applied`, lower → `stale`.
5. **Record**: insert the event with `ON CONFLICT DO NOTHING`. If nothing was inserted, a parallel request for a *different document* took this `event_id` first, so roll back and answer `retry` or `409`. Then insert the revision and update the document (on a withdraw, mark it withdrawn and clear its content). **Commit.**

Everything happens or nothing does. A crash or database error leaves no partial state, so the caller can always resend.

### Answering

One query: `documents WHERE company = caller's company AND visibility IN caller's visibilities AND NOT withdrawn AND lower(trim(supplier)) = lower(trim(input))`. Because it reads only the current state, a withdrawn or hidden latest revision **cannot fall back** to an older visible one. Each excerpt line is checked with a full-line regex. A newer revision replaces only its own document, so two different documents that disagree produce `conflicting_evidence`.

### Authentication and RBAC

`POST /auth/token` checks the identity and secret (only a SHA-256 hash is stored; the secrets are 256-bit random values, so a slow password hash isn't needed) and issues a 60-minute HS256 JWT. On every request the token's signature, expiry and issuer are verified, and then the **identity is re-loaded from the database**: company and role come from there, and a deleted credential stops working immediately. Roles grant permissions (`feed` → `events:write`; readers → `answers:read`), and reader roles map to visibilities (`operations` → operations; `finance` → operations and finance).

---

## 4. Database connections, pooling and secrets

| Used by | Variable | Neon endpoint | Why |
|---|---|---|---|
| The running app | `DATABASE_URL` | **Pooled** (host contains `-pooler`, PgBouncer in transaction mode) | Many short transactions from several workers; the pooler protects Neon's connection limit and absorbs cold starts |
| `python -m app.migrate`, `scripts/rehearse_migration.py` | `MIGRATION_DATABASE_URL`, else `DATABASE_URL_UNPOOLED` (written by `neon init`), else `DATABASE_URL` | **Direct** | DDL and migration transactions on one real session, as Neon recommends for schema changes |
| Tests | `TEST_DATABASE_URL` | Local only | The test suite truncates tables; `conftest.py` refuses any URL that is on Neon or whose database name lacks `_test` |

**The transaction design does not depend on session state**, which is what makes the pooled endpoint safe:

- Every lock is transaction-scoped: row locks (`FOR UPDATE`) and, in migrations, `pg_advisory_xact_lock`. No session advisory locks.
- No `SET`, temporary tables, `LISTEN` or cursors held across transactions.
- Server-side prepared statements are disabled (`prepare_threshold=None` in [`app/db.py`](app/db.py)).
- Each request is a single transaction that begins and commits on one pooled connection.

`pool_pre_ping` discards connections that Neon closed while scaled to zero.

**Secrets** (database URLs, `JWT_SECRET`, demo client secrets) are never in git, logs or this README:

- Locally they live in `.env` and `.secrets/`, both git-ignored.
- On Render, `DATABASE_URL` is entered in the dashboard (`sync: false`) and `JWT_SECRET` is generated by Render.
- Demo client secrets are stored in the database only as SHA-256 hashes.
- Logs carry identity labels, company, IDs and statuses, never tokens, secrets, supplier names or excerpts (a test enforces this).

To rotate secrets, rerun `scripts.create_credentials` (new secrets; existing JWTs expire within 60 minutes), or change `JWT_SECRET` (all tokens are invalidated at once).

---

## 5. Deploying to Neon + Render

### Neon (one-time)

The repository is linked to the Neon project with the Neon CLI:

```bash
npm i -g neon@latest && neon login
neon init -y --agent claude-code --org-id <org-id> --project-id <project-id> --no-config
# writes DATABASE_URL (pooled) and DATABASE_URL_UNPOOLED (direct) into .env
uv run python -m app.migrate                    # uses the direct endpoint
uv run python -m scripts.create_credentials     # demo identities in the Neon database
uv run python -m scripts.replay --base-url <url> # load the fixture feed
```

### Migration rehearsal on a Neon branch

Every schema change is rehearsed on a throwaway, copy-on-write branch of `production` (same schema *and* data) before it touches production:

```bash
uv run python -m scripts.rehearse_migration      # --keep to inspect the branch afterwards
```

The script creates `rehearsal-<timestamp>` from `production`, records the schema version, row counts and a sample answer, applies the pending migrations over the direct connection (timed), then checks that row counts are unchanged, the sample answer is unchanged and a second run is a no-op. Finally it deletes the branch. If all checks pass, apply to production with `uv run python -m app.migrate`. See the real run in [`docs/evidence/migration-rehearsal.txt`](docs/evidence/migration-rehearsal.txt): `003_events_document_index` applied on the branch in 3.66 s, all checks passed, then it was applied to production.

### Render

1. Push this repository to a **private** GitHub repo.
2. In Render: **New → Blueprint**, then select the repo. [`render.yaml`](render.yaml) defines a Docker web service in Singapore (the same AWS region as Neon) with health check `/readyz`.
3. When prompted, paste Neon's **pooled** connection string as `DATABASE_URL`. `JWT_SECRET` is generated.
4. Deploy, then run the smoke check:

```bash
uv run python -m scripts.smoke --base-url https://<service>.onrender.com
```

The smoke check is **read-only**. It proves the process is up, Neon is reachable and migrated (`/readyz` reports the schema version read from Neon), login works, real rows come back through `/answers` (Wren Plastics → net 75 for Finance), conflicts are reported, Wren is hidden from Operations, and readers cannot ingest. The run against the live service, plus a fixture replay (11 × `retry` and the intentional `409`) and answers for every role, is in [`docs/evidence/smoke-check.txt`](docs/evidence/smoke-check.txt).

The [`Dockerfile`](Dockerfile) installs exactly what `uv.lock` pins (`uv sync --frozen --no-dev`), runs as a non-root user and listens on `$PORT`. Secrets come only from the environment.

---

## 6. Releases and stopping a bad release

**Release order:** rehearse → migrate production → deploy code. Migrations are **expand-only** (add tables, columns and indexes; never drop or rename in the same release), so the *previous* code version always runs correctly on the *new* schema. That is what makes rolling back code safe.

**Stopping a bad release without losing newly ingested records:**

1. **Roll back the code, not the database.** In Render, open **Events → Rollback** to the previous deploy (or redeploy the previous commit). The database is untouched, so every event ingested before, during and after the bad release is still there.
2. **Do not use Neon point-in-time restore to undo an application bug.** It would also discard every record ingested since the restore point. Keep restore for real data loss, and restore to a *new branch* first to inspect it.
3. **If the bad release wrote wrong document state,** the inputs are still intact: `events` and `document_revisions` hold every accepted revision with its full content, so `documents` can be recomputed from them (the highest revision per document, honouring withdrawals). Rehearse that fix on a Neon branch first.
4. **To pause ingestion** while investigating, suspend the Render service. The feed sees connection errors, and when it resends, the retry and dedup rules make the resend safe.

---

## 7. Tests

```bash
uv run pytest                 # 68 tests, about 10–20 s, against TEST_DATABASE_URL (local Postgres)
uv run pytest -v -s           # also prints race statuses and final document states
```

All tests run against **real Postgres**, never mocks. The test database is wiped before each test.

| File | Covers |
|---|---|
| [`tests/test_events.py`](tests/test_events.py) | Higher-revision withdrawal then stale update; restore after withdrawal; retries with reordered keys; `event_id` reuse → 409; duplicate revision; conflicting revision → 409 even when stale; 18 malformed inputs → 4xx with no writes; JWT and RBAC rejections (reader can't ingest, forged and deleted credentials); company isolation with identical IDs; rollback + retry after a DB error |
| [`tests/test_answers.py`](tests/test_answers.py) | Replays the real `events.jsonl` and checks every fixture question; no fallback to an older visible revision; documents don't overrule each other; hidden == absent == other company; exact line matching; no leaks in responses or logs |
| [`tests/test_concurrency.py`](tests/test_concurrency.py) | Threads on **separate Postgres connections**, released together by a barrier: the same event sent 12× (1 applied, 11 retry); 15 shuffled revisions (revision 15 wins); 10 duplicate revisions; 10 conflicting revisions (1 applied, 9 × 409); one `event_id` on 10 different documents (1 applied, 9 × 409) |

Actual statuses and final states from a run: [`docs/evidence/test-run.txt`](docs/evidence/test-run.txt).

---

## 8. CLI examples and offline fallback

**Curl walkthrough:** [`https/`](https) has numbered curl + jq scripts that demonstrate every behaviour against the live service (or any `BASE_URL`): health, auth/RBAC, every `/events` status on one document, malformed input, every fixture answer, company isolation, simultaneous HTTP requests, and the fixture replay. Start with `bash https/01_health.sh`; see [`https/README.md`](https/README.md).

```bash
# log in and ask with curl
TOKEN=$(curl -s $URL/auth/token -H 'content-type: application/json' \
  -d '{"identity":"alder_finance_reader","secret":"'"$ALDER_FINANCE_READER_SECRET"'"}' | jq -r .access_token)

curl -s $URL/answers -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}' | jq
# {"status":"conflicting_evidence","net_days":null,"citations":[
#   {"document_id":"terms-01","revision":3,"line":"Payment terms: net 45 days."},
#   {"document_id":"terms-02","revision":1,"line":"Payment terms: net 30 days."}]}

# or with the helper scripts (they log in for you)
uv run python -m scripts.ask alder_operations_reader "Kite Bearings" --base-url $URL   # answered, 30 (terms-02)
uv run python -m scripts.ask birch_finance_reader    "Kite Bearings" --base-url $URL   # answered, 90
uv run python -m scripts.ask alder_operations_reader "Wren Plastics" --base-url $URL   # insufficient_evidence
uv run python -m scripts.ask alder_finance_reader    "Wren Plastics" --base-url $URL   # answered, 75
uv run python -m scripts.replay --base-url $URL
uv run python -m scripts.smoke  --base-url $URL
```

**Demo access:** the service is live at **https://docutrace-758n.onrender.com** (`/healthz` and `/readyz` are open; everything else needs a login). The demo secrets file is shared privately, never in this repository, and the secrets are rotated after review with `scripts.create_credentials`.

**If the hosted demo is offline:** the free Render instance sleeps after inactivity, so first allow about a minute for a cold start. If it is really down:

- Run the same image locally: `docker build -t docutrace . && docker run -p 8000:8000 --env-file .env docutrace`.
- Or run the app locally against the same Neon database: `uv run uvicorn app.main:app`.
- Or run everything locally with `compose.yaml`, following the [quick start](#1-quick-start-clean-checkout).

Recorded outputs of every check are in [`docs/evidence/`](docs/evidence).

---

## 9. Repository map and history

```
app/
  main.py               FastAPI app, routers, /healthz, /readyz
  config.py             settings from the environment
  db.py                 engine (psycopg, pooler-safe) and per-request session
  models.py             SQLAlchemy ORM mappings
  schemas.py            strict validation of feed events
  auth.py               JWT issue and verify, RBAC policy
  migrate.py            versioned SQL migration runner
  routers/              auth.py, events.py, answers.py (HTTP only)
  services/             ingest.py, answers.py (all decisions)
migrations/             001_init, 002_supplier_lookup_index, 003_events_document_index
scripts/                create_credentials, replay, ask, smoke, rehearse_migration
tests/                  test_events, test_answers, test_concurrency
docs/                   OPERATIONS.md, evidence/
Dockerfile  render.yaml  compose.yaml  pyproject.toml  uv.lock
```

Each step was built on its own branch and merged into `main` with `--no-ff`, so `git log --graph` reads as the build order and any step can be checked out on its own:

`feature/database-schema` → `feature/auth-jwt-rbac` → `feature/event-ingestion` → `feature/payment-terms-answers` → `feature/test-suite` → `feature/neon-migration-rehearsal` → `feature/render-deployment` → `feature/readme-and-operations`

---

## 10. Use of coding assistants

I used Claude Code during this take-home. It helped with:

- scaffolding the project structure, the migration runner and the deployment files
- drafting the ingestion and answer services and the test suite
- debugging environment problems (the slow `localhost` connections; the Node.js install for the Neon CLI)
- drafting this README and the operations note

Design choices I made and checked:

- <!-- TODO(author): fill in personally, e.g. row lock on documents vs advisory lock; storing every revision's hash; reading only current state -->

Behaviour I personally verified:

- <!-- TODO(author): fill in personally, e.g. ran the fixture replay twice and compared statuses; asked every fixture question per role; read ingest.py line by line; injected the missing ON CONFLICT bug and watched the concurrency test fail -->
