# DocuTrace: operations note

For whoever runs the pilot day to day. For setup and design, see the [README](../README.md).

## 1. Is it ready?

| Check | Command | Healthy |
|---|---|---|
| Process up | `curl -s $URL/healthz` | `{"status":"ok"}` (no database call) |
| Database reachable and migrated | `curl -s $URL/readyz` | `200 {"status":"ready","schema_version":"003_events_document_index"}` |
| End-to-end, read-only | `uv run python -m scripts.smoke --base-url $URL` | 7 × `PASS`, `smoke check: OK` |
| Schema on Neon | `uv run python -m app.migrate` (direct connection) | `applied: nothing (up to date)` |

- **Render** routes traffic to a new deploy only after `/readyz` returns 200 (`healthCheckPath` in `render.yaml`). A deploy that can't reach Neon, or that points at an unmigrated database, never receives traffic.
- **`/readyz` reports the schema version it read from Neon.** That is the quickest proof that the service is talking to the database you think it is.
- **The free Render plan sleeps when idle.** The first request after a quiet period can take about 50 seconds. That is a cold start, not an outage.

## 2. Repeated errors after a deploy

First question: **did it start with the deploy?** Compare the time errors began (Render → Logs) with the deploy time (Render → Events). If they line up and the cause isn't obvious within minutes, **roll back first and diagnose second** (README §6). Rolling back code never loses ingested records, because the database isn't touched.

Every request logs one line with no evidence text, which makes the logs easy to filter:

```
ingest company=alder feed=alder_feed event_id=evt-003 document_id=terms-01 revision=2 status=stale http=200
answer company=alder reader=alder_operations_reader status=answered citations=1
ingest db_error company=alder event_id=evt-011 error=OperationalError
```

| Symptom | Likely cause | What to do |
|---|---|---|
| `/readyz` 503 with `error: OperationalError` | Wrong `DATABASE_URL`, Neon compute unreachable, or the Free plan quota is exhausted (SQLSTATE `53000` / HTTP 402) | Check the Render env var (pooled host with `-pooler`) and Neon Console → Monitoring / Billing |
| `/readyz` 503 with `error: ProgrammingError` | The app is on a database or branch where migrations weren't applied (`schema_migrations` missing) | Run `app.migrate` against that database, after rehearsing it |
| Burst of `503 database_unavailable` on `/events` | Transient Neon or pooler problem | The transaction rolled back. Callers resend the same event and get `applied` or `retry`. No cleanup needed |
| Every client suddenly gets `401 invalid token` | `JWT_SECRET` changed in the deploy, so every issued token is invalid | Expected after a key rotation. Clients log in again |
| `401 credential revoked or changed` | The credentials table on this database lacks the identity (wrong branch, or credentials rotated) | Check you're on the right Neon branch; rerun `scripts.create_credentials` if intended |
| Steady stream of `422` from the feed | The feed's payload changed shape (a new field, a type change). Unknown fields are rejected on purpose | Read the 422 detail. Agree the contract change with the feed owner before relaxing validation |
| Repeated `409` for the same `event_id` / document | **Not a service fault.** Upstream sent two different contents under one ID, or one revision number | Send the feed owner the company, `event_id`, `document_id` and revision. The first-received version stays authoritative |
| `500` | A bug | Take the traceback from the Render logs, roll back, then reproduce locally against a Neon branch |

## 3. Helping the customer check an answer

Every answer carries **document ID + revision + exact line**, so each step can be traced back to the feed. Run these read-only queries in the Neon SQL Editor, or with `psql` over the direct connection:

```sql
-- 1. What the answer was built from: current state of every document for the supplier.
SELECT document_id, current_revision, visibility, withdrawn, excerpt
FROM documents
WHERE company_id = 'alder' AND lower(btrim(supplier, E' \t\n\r\f\v')) = lower('Kite Bearings');

-- 2. Why a document is (or isn't) at that revision: every event received for it, in order.
SELECT received_at, event_id, revision, operation, outcome, received_by
FROM events
WHERE company_id = 'alder' AND document_id = 'terms-01'
ORDER BY received_at;

-- 3. What each revision said (also finds withdrawn documents, which no longer carry a supplier).
SELECT revision, operation, visibility, supplier, excerpt, first_event_id, created_at
FROM document_revisions
WHERE company_id = 'alder' AND document_id = 'terms-01'
ORDER BY revision;
```

Only show a customer rows from **their own company and their role's visibility**. Finance-only content must not be shown to an Operations user, even while explaining why their answer differs from Finance's.

### Example: explaining an answer to someone who doesn't read code

> *Alder Finance asks: "Why did DocuTrace refuse to give me Kite Bearings' payment terms, when Operations got 30 days?"*
>
> You have access to two current Kite Bearings documents, and they disagree. **terms-01** (revision 3, a Finance-only amendment) says **net 45 days**. **terms-02** (revision 1) says **net 30 days**. A newer version of one document doesn't cancel a *different* document, so DocuTrace can't tell which one wins. Rather than guess, it shows you both lines with their sources. Operations saw 30 days because the 45-day amendment is visible only to Finance.
>
> To resolve it, the supplier or the procurement owner should confirm which schedule is in force and either withdraw or update the other document in the source system. Once that change reaches the feed, the answer updates by itself.

## 4. Known gaps

1. **Migrations are a manual release step.** Render's free plan has no pre-deploy command, so the order *rehearse → migrate → deploy* depends on the operator. `/readyz` reports the schema version but doesn't compare it with the version the code expects.
2. **No rate limiting or size limits.** `/auth/token` has no lockout or throttling, and `excerpt` has no maximum length.
3. **Token revocation is coarse.** Deleting a credential revokes its tokens immediately, but rotating a secret leaves already-issued tokens valid for up to 60 minutes (rotate `JWT_SECRET` to revoke them all).
4. **The concurrency tests exercise the service layer on separate real connections, not HTTP through Neon's pooler.** The design doesn't rely on session state, but that path isn't load-tested.
5. **Strict line matching is deliberate.** `Payment terms: Net 30 days.` or `net 30 days` on a longer line give `insufficient_evidence`, even where a human would read a term. Customers should know this rule.
6. **Non-ASCII supplier names:** Python and Postgres lowercase most text the same way, but locale-specific characters could match differently.
7. **No metrics or alerting.** Diagnosis relies on structured log lines and the Neon and Render consoles.

## 5. Next priority

**A gated release pipeline.** Make `/readyz` fail when the database's schema version is older than the version the code requires. Then, in CI, run *create Neon branch → migrate → full tests and smoke check on the branch → migrate production → deploy*. This closes gap 1, the one most likely to cause a customer-visible outage, and makes the release order a property of the system rather than of the operator.

## 6. One implementation decision

**Serialise writers per document with a row lock (`SELECT … FOR UPDATE` on `documents`) instead of an advisory lock or `SERIALIZABLE` isolation.**

- **Session-level advisory locks** are tied to a connection and break behind Neon's transaction-mode pooler. Transaction-level ones would work, but they lock an arbitrary hash rather than the data itself.
- **`SERIALIZABLE`** would be correct, but it makes every caller handle serialization-failure retries, and it pushes complexity onto the feed.
- **A row lock** is transaction-scoped, so it's pooler-safe. It locks exactly the document being changed, so different documents ingest in parallel, and it is released on commit or rollback.

Because the lock row is per document, a second guard is still needed for one `event_id` sent with *different* documents at the same moment. That is the `events` primary key, used with `INSERT … ON CONFLICT DO NOTHING`.

Recording **every** revision (with a hash of its business fields) in `document_revisions`, not only the current one, was the other key choice. It is the only way to return `409` for a new event that contradicts a revision which is *already stale*, as `evt-010` in the fixture does.

## 7. A test that catches my own mistake

`tests/test_concurrency.py` releases threads with a barrier so their transactions overlap on separate real Postgres connections. To check that it really guards the code, I removed the `ON CONFLICT DO NOTHING` from the event insert in `app/services/ingest.py`. That is an easy mistake to make when you assume the document row lock already covers everything. Result:

```
== with bug injected
E   AssertionError: [IntegrityError('(psycopg.errors.UniqueViolation) duplicate key value
    violates unique constraint "events_pkey"  DETAIL: Key (company_id, event_id)=(alder, e1) already exists.'), ...]
FAILED tests/test_concurrency.py::test_same_event_sent_simultaneously_is_applied_once
1 failed in 0.37s
== reverted
5 passed in 0.80s
```

Without the guard, a feed that retries quickly gets a `500` instead of `retry`, and a feed that blindly resends on 500 could loop. The sequential tests can't see this; only overlapping transactions on real connections expose it, which is why an in-memory mock wouldn't have caught it.
