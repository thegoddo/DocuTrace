"""POST /answers behaviour against real Postgres."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.conftest import upsert, withdraw

FIXTURE = Path(__file__).resolve().parent.parent / "events.jsonl"
QUESTION = "What are the payment terms?"


@pytest.fixture
def ask(client, token):
    def ask(identity: str, supplier: str, question: str = QUESTION):
        return client.post("/answers", json={"supplier": supplier, "question": question},
                           headers={"Authorization": f"Bearer {token(identity)}"})
    return ask


@pytest.fixture
def replayed(post_event):
    """Load the supplied events.jsonl exactly as the replay script does."""
    statuses = []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        wrapper = json.loads(line)
        r = post_event(wrapper["feed"], wrapper["event"])
        statuses.append((r.status_code, r.json().get("status")))
    return statuses


def cite(document_id: str, revision: int, net: int) -> dict:
    return {"document_id": document_id, "revision": revision,
            "line": f"Payment terms: net {net} days."}


# ---------- the supplied fixture ---------------------------------------------------------

def test_fixture_replay_statuses(replayed):
    assert replayed == [
        (200, "applied"), (200, "applied"), (200, "applied"), (200, "stale"),
        (200, "retry"), (200, "duplicate_revision"), (200, "applied"), (200, "applied"),
        (200, "stale"), (200, "applied"), (200, "applied"), (409, "conflict"),
    ]


def test_operations_reader_never_falls_back_to_older_visible_revision(replayed, ask):
    # terms-01's latest revision (3) is finance-only. Its older rev 2 (net 60) was
    # operations-visible, but must not be used. Only terms-02 counts.
    r = ask("alder_operations_reader", "Kite Bearings")
    assert r.status_code == 200
    assert r.json() == {"status": "answered", "net_days": 30,
                        "citations": [cite("terms-02", 1, 30)]}


def test_finance_sees_conflict_between_different_documents(replayed, ask):
    # terms-01 rev 3 (45) is newer than terms-02 rev 1 (30), but it only replaces
    # its OWN document; it does not overrule terms-02.
    r = ask("alder_finance_reader", "Kite Bearings")
    assert r.json() == {"status": "conflicting_evidence", "net_days": None,
                        "citations": [cite("terms-01", 3, 45), cite("terms-02", 1, 30)]}


@pytest.mark.parametrize("reader", ["birch_operations_reader", "birch_finance_reader"])
def test_birch_only_sees_birch(replayed, ask, reader):
    r = ask(reader, "Kite Bearings")
    assert r.json() == {"status": "answered", "net_days": 90,
                        "citations": [cite("terms-01", 1, 90)]}


def test_withdrawn_document_gives_no_evidence(replayed, ask):
    # terms-03 was withdrawn at rev 4; the delayed rev 3 (net 60) was stale.
    r = ask("alder_finance_reader", "Finch Metals")
    assert r.json() == {"status": "insufficient_evidence", "net_days": None, "citations": []}


def test_text_that_is_not_a_terms_line_is_not_evidence(replayed, ask):
    # "A review was requested 10 days ago. Payment terms will be confirmed later."
    r = ask("alder_finance_reader", "Cedar Components")
    assert r.json()["status"] == "insufficient_evidence"


def test_finance_only_evidence(replayed, ask):
    assert ask("alder_finance_reader", "Wren Plastics").json() == {
        "status": "answered", "net_days": 75, "citations": [cite("terms-05", 2, 75)]}


def test_hidden_evidence_looks_exactly_like_no_supplier(replayed, ask):
    hidden = ask("alder_operations_reader", "Wren Plastics")     # exists, finance-only
    absent = ask("alder_operations_reader", "No Such Supplier")  # does not exist
    other_company = ask("birch_finance_reader", "Wren Plastics")  # Alder's supplier
    assert hidden.status_code == absent.status_code == other_company.status_code == 200
    assert hidden.json() == absent.json() == other_company.json() == {
        "status": "insufficient_evidence", "net_days": None, "citations": []}


# ---------- matching rules ------------------------------------------------------------------

def test_supplier_and_question_ignore_case_and_surrounding_whitespace(replayed, ask):
    r = ask("birch_operations_reader", "  kite BEARINGS \t", "  WHAT are the payment TERMS?  ")
    assert r.json()["net_days"] == 90


def test_supplier_match_is_exact_not_partial(replayed, ask):
    assert ask("birch_operations_reader", "Kite").json()["status"] == "insufficient_evidence"
    assert ask("birch_operations_reader", "Kite Bearings Ltd").json()["status"] == \
        "insufficient_evidence"


def test_out_of_scope_question_is_422(replayed, ask):
    r = ask("alder_finance_reader", "Kite Bearings", "Who is the account manager?")
    assert r.status_code == 422
    assert r.json()["status"] == "unsupported_question"


@pytest.mark.parametrize("line, supports", [
    ("Payment terms: net 30 days.", True),
    ("Payment terms: net 0 days.", False),          # not positive
    ("Payment terms: net -5 days.", False),
    ("Payment terms: net 030 days.", False),        # not a canonical positive integer
    ("Payment terms: net 30 days", False),          # missing full stop
    ("payment terms: net 30 days.", False),         # wrong case
    ("Payment terms: net thirty days.", False),
    ("Note. Payment terms: net 30 days.", False),   # must be the whole line
    ("Payment terms: net 30 days. Subject to review.", False),
])
def test_only_exact_terms_lines_count(post_event, ask, line, supports):
    post_event("alder_feed", upsert("e1", "doc", 1, excerpt=f"Schedule.\n{line}\nEnd."))
    body = ask("alder_operations_reader", "Kite Bearings").json()
    assert body["status"] == ("answered" if supports else "insufficient_evidence")


def test_windows_line_endings_still_match(post_event, ask):
    post_event("alder_feed", upsert("e1", "doc", 1, excerpt="Schedule.\r\nPayment terms: net 30 days.\r\n"))
    assert ask("alder_operations_reader", "Kite Bearings").json()["net_days"] == 30


def test_two_lines_in_one_document_that_disagree_conflict(post_event, ask):
    post_event("alder_feed", upsert("e1", "doc", 1,
               excerpt="Payment terms: net 30 days.\nPayment terms: net 60 days."))
    body = ask("alder_operations_reader", "Kite Bearings").json()
    assert body["status"] == "conflicting_evidence"
    assert len(body["citations"]) == 2


def test_agreeing_documents_cite_all_of_them(post_event, ask):
    post_event("alder_feed", upsert("e1", "doc-a", 1))
    post_event("alder_feed", upsert("e2", "doc-b", 4))
    body = ask("alder_operations_reader", "Kite Bearings").json()
    assert body == {"status": "answered", "net_days": 30,
                    "citations": [cite("doc-a", 1, 30), cite("doc-b", 4, 30)]}


def test_newer_revision_without_terms_removes_old_terms(post_event, ask):
    post_event("alder_feed", upsert("e1", "doc", 1))
    post_event("alder_feed", upsert("e2", "doc", 2, excerpt="Terms under renegotiation."))
    assert ask("alder_operations_reader", "Kite Bearings").json()["status"] == \
        "insufficient_evidence"


def test_restored_document_uses_restored_revision(post_event, ask):
    post_event("alder_feed", upsert("e1", "doc", 1))
    post_event("alder_feed", withdraw("e2", "doc", 2))
    assert ask("alder_operations_reader", "Kite Bearings").json()["status"] == \
        "insufficient_evidence"
    post_event("alder_feed", upsert("e3", "doc", 3, excerpt="Payment terms: net 45 days."))
    assert ask("alder_operations_reader", "Kite Bearings").json()["citations"] == \
        [cite("doc", 3, 45)]


# ---------- access ---------------------------------------------------------------------------

def test_feed_cannot_read_answers(ask):
    assert ask("alder_feed", "Kite Bearings").status_code == 403


def test_answers_require_a_token(client):
    r = client.post("/answers", json={"supplier": "Kite Bearings", "question": QUESTION})
    assert r.status_code == 401


def test_answer_request_rejects_unknown_fields(client, token):
    r = client.post("/answers",
                    json={"supplier": "Kite Bearings", "question": QUESTION, "company": "birch"},
                    headers={"Authorization": f"Bearer {token('alder_finance_reader')}"})
    assert r.status_code == 422


def test_responses_and_logs_never_leak_other_company_or_restricted_text(replayed, ask, caplog):
    caplog.set_level("INFO")
    body = json.dumps(ask("alder_operations_reader", "Kite Bearings").json())
    ask("alder_operations_reader", "Wren Plastics")
    # Birch's 90 and Alder's finance-only 45 / 75 never appear for an Alder ops reader.
    for leaked in ("net 90", "net 45", "net 75", "confidential", "Birch"):
        assert leaked not in body
    for record in caplog.records:
        message = record.getMessage()
        for secret_text in ("Payment terms", "Kite", "Wren", "confidential"):
            assert secret_text not in message
