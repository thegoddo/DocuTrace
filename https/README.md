# `https/`: curl demo scripts for the interview

Each script shows one behaviour from the brief, using only `curl` + `jq`. Every request is printed as the `curl` command it runs (with the token shown as `$TOKEN`, never the real value), followed by the HTTP status and the JSON response.

Run from the **repository root** in Git Bash, WSL, macOS or Linux:

```bash
bash https/01_health.sh
```

| Script | Shows | Writes data? |
|---|---|---|
| [`01_health.sh`](01_health.sh) | `/healthz` and `/readyz`; the schema version comes from Neon | no |
| [`02_login_and_rbac.sh`](02_login_and_rbac.sh) | JWT login; wrong secret == unknown identity (401); no or forged token (401); reader can't ingest, feed can't read (403); `company` in the body rejected (422) | no |
| [`03_event_lifecycle.sh`](03_event_lifecycle.sh) | **Every `/events` status on one document:** applied, stale, retry (including reordered keys), duplicate_revision, 409 event_id_reused, 409 revision_conflict on a stale revision, withdraw, a late upsert that can't resurrect, a higher upsert that restores. Asks `/answers` after the key steps | new demo document |
| [`04_malformed_input.sh`](04_malformed_input.sh) | Nine malformed events → 4xx, then proof that none of them wrote anything | new demo document |
| [`05_answers_fixture.sh`](05_answers_fixture.sh) | **Every hard case in `events.jsonl`:** no fallback to an older revision, a conflict between documents, Birch vs Alder, withdrawn, a non-terms line, finance-only, hidden == absent == other company, case/whitespace, partial names, out-of-scope question | no |
| [`06_company_isolation.sh`](06_company_isolation.sh) | Alder and Birch send identical event and document IDs; a Birch withdrawal doesn't touch Alder | new demo document |
| [`07_concurrency.sh`](07_concurrency.sh) | **Simultaneous HTTP requests:** the same event ×10 (1 applied), shuffled revisions 1..10 (10 wins), one event_id on 10 documents (1 applied, 9 × 409), one revision with 10 different contents (1 applied, 9 × 409) | new demo documents |
| [`08_db_error_retry.md`](08_db_error_retry.md) | Rollback + safe retry after a database error (shown with a test, since curl can't break the database) | — |
| [`09_replay_fixture.sh`](09_replay_fixture.sh) | `events.jsonl` replayed with curl, one line per request, continuing past the intentional 409 | fixture (idempotent) |

The scripts that write data use a fresh `document_id`, `event_id` and supplier name per run (`demo-<timestamp>`), so they can be rerun any number of times and never change the fixture answers in `05`.

To remove the demo rows afterwards (only document IDs shaped like `demo-<ts>`, `shared-<ts>`, `bad-<ts>`, `rbac-<ts>` or `race-[a-d]-<ts>` match; fixture documents never do):

```bash
uv run python -m scripts.cleanup_demo_rows         # dry run: counts only
uv run python -m scripts.cleanup_demo_rows --yes   # delete, in one transaction
```

## Settings

| Variable | Default | Change it to |
|---|---|---|
| `BASE_URL` | `https://docutrace-758n.onrender.com` | `http://127.0.0.1:8000` for a local server |
| `SECRETS_FILE` | `.secrets/demo_credentials.env` | wherever the demo secrets are (never committed) |
| `N` (`07` only) | `10` | the number of parallel requests |

```bash
BASE_URL=http://127.0.0.1:8000 bash https/03_event_lifecycle.sh
N=20 bash https/07_concurrency.sh
```

## Suggested order in the interview

1. **`01`**: it's live and reading Neon.
2. **`05`**: the answers. This is the point of the product; lead with the Kite Bearings trio.
3. **`03`**: how the feed's mess is handled, step by step.
4. **`07`**: the race guarantee over real HTTP.
5. **`02`, `06`**: security and isolation, if asked.
6. **`04`, `09`**: if time allows.

> The free Render instance sleeps after about 15 minutes idle. Every script waits on `/healthz` first, but run `01_health.sh` a minute before you start.
