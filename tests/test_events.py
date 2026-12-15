"""POST /events behaviour against real Postgres."""

from __future__ import annotations

import json

import pytest
from sqlalchemy.exc import OperationalError

from app.auth import Principal
from app.db import session_factory
from app.schemas import EventIn
from app.services.ingest import ingest_event
from tests.conftest import count, fetch_document, upsert, withdraw


# ---------- ordering: higher revision wins, withdrawal marker -------------------

def test_higher_revision_withdrawal_then_stale_update(post_event):
    r1 = post_event("alder_feed", withdraw("e1", "doc", 4))
    r2 = post_event("alder_feed", upsert("e2", "doc", 3, excerpt="Payment terms: net 60 days."))

    assert (r1.status_code, r1.json()["status"]) == (200, "applied")
    assert (r2.status_code, r2.json()["status"]) == (200, "stale")
    doc = fetch_document("alder", "doc")
    print("final state:", doc)
    assert doc["current_revision"] == 4
    assert doc["withdrawn"] is True
    assert doc["excerpt"] is None  # the delayed rev 3 did not bring it back


def test_higher_upsert_restores_withdrawn_document(post_event):
    post_event("alder_feed", upsert("e1", "doc", 1))
    post_event("alder_feed", withdraw("e2", "doc", 2))
    r = post_event("alder_feed", upsert("e3", "doc", 3, excerpt="Payment terms: net 45 days."))

    assert r.json()["status"] == "applied"
    doc = fetch_document("alder", "doc")
    assert (doc["current_revision"], doc["withdrawn"], doc["excerpt"]) == \
        (3, False, "Payment terms: net 45 days.")


def test_older_revision_is_recorded_as_stale_and_leaves_state(post_event):
    post_event("alder_feed", upsert("e1", "doc", 5, excerpt="Payment terms: net 10 days."))
    r = post_event("alder_feed", upsert("e2", "doc", 2, excerpt="Payment terms: net 99 days."))

    assert r.json()["status"] == "stale"
    assert fetch_document("alder", "doc")["excerpt"] == "Payment terms: net 10 days."
    assert count("SELECT count(*) FROM events WHERE event_id = 'e2' AND outcome = 'stale'") == 1


# ---------- retries and duplicates ----------------------------------------------

def test_retry_with_reordered_keys_is_not_reapplied(client, token, post_event):
    event = upsert("e1", "doc", 1)
    first = post_event("alder_feed", event)
    post_event("alder_feed", upsert("e2", "doc", 2, excerpt="Payment terms: net 60 days."))

    # Same event, keys in a different order, sent as raw JSON text.
    reordered = json.dumps(dict(reversed(list(event.items()))))
    retry = client.post("/events", content=reordered, headers={
        "Authorization": f"Bearer {token('alder_feed')}", "Content-Type": "application/json"})

    assert first.json()["status"] == "applied"
    assert (retry.status_code, retry.json()["status"]) == (200, "retry")
    assert retry.json()["original_status"] == "applied"
    # Not re-applied: revision 2 is still current.
    assert fetch_document("alder", "doc")["current_revision"] == 2
    assert count("SELECT count(*) FROM events WHERE event_id = 'e1'") == 1


def test_same_event_id_with_changed_contents_is_409(post_event):
    post_event("alder_feed", upsert("e1", "doc", 1))
    r = post_event("alder_feed", upsert("e1", "doc", 1, excerpt="Payment terms: net 99 days."))

    assert r.status_code == 409
    assert r.json()["error"] == "event_id_reused"
    assert fetch_document("alder", "doc")["excerpt"] == "Payment terms: net 30 days."


def test_new_event_id_same_revision_same_business_is_duplicate(post_event):
    post_event("alder_feed", upsert("e1", "doc", 1))
    r = post_event("alder_feed", upsert("e2", "doc", 1))

    assert (r.status_code, r.json()["status"]) == (200, "duplicate_revision")
    assert count("SELECT count(*) FROM document_revisions") == 1


def test_conflicting_revision_is_409_even_when_stale(post_event):
    post_event("alder_feed", upsert("e1", "doc", 2, excerpt="Payment terms: net 60 days."))
    post_event("alder_feed", upsert("e2", "doc", 3, excerpt="Payment terms: net 45 days."))
    # rev 2 is stale now, but this claims rev 2 said something else.
    r = post_event("alder_feed", upsert("e3", "doc", 2, excerpt="Payment terms: net 61 days."))

    assert r.status_code == 409
    assert r.json()["error"] == "revision_conflict"
    assert fetch_document("alder", "doc")["current_revision"] == 3
    assert count("SELECT count(*) FROM events WHERE event_id = 'e3'") == 0
    # Rejected events are not stored, so a replay gets the same 409 again.
    again = post_event("alder_feed", upsert("e3", "doc", 2, excerpt="Payment terms: net 61 days."))
    assert again.status_code == 409


# ---------- malformed input: 4xx, no state change ---------------------------------

BASE = upsert("e1", "doc", 1)


@pytest.mark.parametrize("bad", [
    {**BASE, "event_id": ""},
    {**BASE, "event_id": "   "},
    {k: v for k, v in BASE.items() if k != "document_id"},
    {**BASE, "revision": 0},
    {**BASE, "revision": -1},
    {**BASE, "revision": "1"},
    {**BASE, "revision": 1.0},
    {**BASE, "revision": True},
    {**BASE, "revision": 2**40},
    {**BASE, "operation": "delete"},
    {**BASE, "visibility": "public"},
    {k: v for k, v in BASE.items() if k != "excerpt"},
    {**BASE, "supplier": None},
    {**BASE, "company": "birch"},                       # unknown field / company spoofing
    {**withdraw("e1", "doc", 1), "supplier": "Kite Bearings"},
    {**withdraw("e1", "doc", 1), "excerpt": None},
    [BASE],
    "not an object",
])
def test_malformed_event_is_4xx_and_changes_nothing(post_event, bad):
    r = post_event("alder_feed", bad)
    assert 400 <= r.status_code < 500, r.text
    assert count("SELECT count(*) FROM events") == 0
    assert count("SELECT count(*) FROM documents") == 0


def test_invalid_json_body_is_4xx(client, token):
    r = client.post("/events", content="{not json", headers={
        "Authorization": f"Bearer {token('alder_feed')}", "Content-Type": "application/json"})
    assert 400 <= r.status_code < 500


# ---------- auth, RBAC and company isolation ----------------------------------------

def test_reader_cannot_ingest(post_event):
    for reader in ("alder_operations_reader", "alder_finance_reader"):
        r = post_event(reader, upsert("e1", "doc", 1))
        assert r.status_code == 403
    assert count("SELECT count(*) FROM events") == 0


def test_missing_or_bad_token_is_401(client):
    assert client.post("/events", json=upsert("e1", "doc", 1)).status_code == 401
    r = client.post("/events", json=upsert("e1", "doc", 1),
                    headers={"Authorization": "Bearer not.a.jwt"})
    assert r.status_code == 401


def test_token_signed_with_other_key_is_rejected(client):
    import jwt as pyjwt
    forged = pyjwt.encode({"sub": "alder_feed", "company": "alder", "role": "feed",
                           "iss": "docutrace", "iat": 0, "exp": 4102444800},
                          "attacker-key-attacker-key-attacker-key", algorithm="HS256")
    r = client.post("/events", json=upsert("e1", "doc", 1),
                    headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


def test_deleted_credential_token_stops_working(client, token):
    t = token("alder_feed")
    from sqlalchemy import text

    from app.db import get_engine
    with get_engine().begin() as conn:
        conn.execute(text("DELETE FROM credentials WHERE identity = 'alder_feed'"))
    r = client.post("/events", json=upsert("e1", "doc", 1), headers={"Authorization": f"Bearer {t}"})
    assert r.status_code == 401


def test_wrong_secret_login_is_401(client):
    r = client.post("/auth/token", json={"identity": "alder_feed", "secret": "wrong"})
    assert r.status_code == 401
    r = client.post("/auth/token", json={"identity": "nobody", "secret": "wrong"})
    assert r.status_code == 401


def test_companies_with_same_ids_are_isolated(post_event):
    a = post_event("alder_feed", upsert("evt-001", "terms-01", 1, excerpt="Payment terms: net 30 days."))
    b = post_event("birch_feed", upsert("evt-001", "terms-01", 1, excerpt="Payment terms: net 90 days."))
    # Birch's higher revision must not touch Alder's document.
    post_event("birch_feed", withdraw("evt-002", "terms-01", 5))

    assert a.json()["status"] == b.json()["status"] == "applied"  # not "retry", not 409
    assert fetch_document("alder", "terms-01")["excerpt"] == "Payment terms: net 30 days."
    assert fetch_document("alder", "terms-01")["withdrawn"] is False
    assert fetch_document("birch", "terms-01")["withdrawn"] is True


# ---------- database error: nothing half-written, retry works -------------------------

def test_db_error_rolls_back_and_retry_succeeds(monkeypatch):
    principal = Principal("alder_feed", "alder", "feed")
    event = EventIn.model_validate(upsert("e1", "doc", 1))

    with session_factory()() as session:
        def broken_commit():
            raise OperationalError("COMMIT", {}, Exception("connection lost"))
        monkeypatch.setattr(session, "commit", broken_commit)
        with pytest.raises(OperationalError):
            ingest_event(session, principal, event)

    # Nothing from the failed attempt survived.
    assert count("SELECT count(*) FROM events") == 0
    assert count("SELECT count(*) FROM document_revisions") == 0
    assert fetch_document("alder", "doc") is None

    with session_factory()() as session:
        result = ingest_event(session, principal, event)
    assert result.body["status"] == "applied"
    assert fetch_document("alder", "doc")["current_revision"] == 1
