"""Races, using separate real Postgres connections (one Session per thread).

A Barrier releases all threads at once so their transactions genuinely overlap.
Run with `pytest -s` to see the actual statuses and final state.
"""

from __future__ import annotations

import random
import threading
from collections import Counter

from app.auth import Principal
from app.db import session_factory
from app.schemas import EventIn
from app.services.ingest import ingest_event
from tests.conftest import count, fetch_document, upsert

FEED = Principal("alder_feed", "alder", "feed")


def run_concurrently(events: list[dict]) -> list[tuple[int, str]]:
    barrier = threading.Barrier(len(events))
    results: list[tuple[int, str] | None] = [None] * len(events)
    errors: list[BaseException] = []

    def worker(i: int, raw: dict) -> None:
        try:
            event = EventIn.model_validate(raw)
            with session_factory()() as session:  # own connection from the pool
                barrier.wait()
                r = ingest_event(session, FEED, event)
                results[i] = (r.http_status, r.body["status"])
        except BaseException as exc:  # surface thread errors in the test
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i, e)) for i, e in enumerate(events)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    return results  # type: ignore[return-value]


def test_same_event_sent_simultaneously_is_applied_once():
    results = run_concurrently([upsert("e1", "doc", 1)] * 12)
    print("\nstatuses:", Counter(results))
    assert Counter(results) == {(200, "applied"): 1, (200, "retry"): 11}
    assert count("SELECT count(*) FROM events") == 1


def test_shuffled_revisions_keep_the_highest():
    events = [upsert(f"e{n}", "doc", n, excerpt=f"Payment terms: net {n} days.")
              for n in range(1, 16)]
    random.Random(7).shuffle(events)
    results = run_concurrently(events)
    doc = fetch_document("alder", "doc")
    print("\nstatuses:", Counter(s for _, s in results), "\nfinal state:", doc)
    assert {s for _, s in results} <= {"applied", "stale"}
    assert doc["current_revision"] == 15
    assert doc["excerpt"] == "Payment terms: net 15 days."
    assert count("SELECT count(*) FROM document_revisions") == 15
    assert count("SELECT count(*) FROM events") == 15


def test_same_revision_new_ids_same_content_one_applied_rest_duplicate():
    results = run_concurrently([upsert(f"e{i}", "doc", 1) for i in range(10)])
    print("\nstatuses:", Counter(results))
    assert Counter(results) == {(200, "applied"): 1, (200, "duplicate_revision"): 9}


def test_same_revision_different_content_one_wins_rest_409():
    events = [upsert(f"e{i}", "doc", 1, excerpt=f"Payment terms: net {i + 1} days.")
              for i in range(10)]
    results = run_concurrently(events)
    print("\nstatuses:", Counter(results), "\nfinal state:", fetch_document("alder", "doc"))
    assert Counter(results) == {(200, "applied"): 1, (409, "conflict"): 9}
    assert count("SELECT count(*) FROM events") == 1


def test_same_event_id_on_different_documents_one_wins_rest_409():
    # Different documents means different row locks, so only the events primary
    # key (INSERT ... ON CONFLICT) protects event_id uniqueness here.
    results = run_concurrently([upsert("e1", f"doc-{i}", 1) for i in range(10)])
    print("\nstatuses:", Counter(results))
    assert Counter(results) == {(200, "applied"): 1, (409, "conflict"): 9}
    assert count("SELECT count(*) FROM events") == 1
    assert count("SELECT count(*) FROM documents WHERE current_revision IS NOT NULL") == 1
