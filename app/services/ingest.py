"""Event ingestion: the one transaction behind POST /events.

Order of work inside ONE database transaction:

  1. Same event_id already recorded?   same payload -> "retry", else 409.
  2. Lock the document row (SELECT ... FOR UPDATE). Writers of the same
     document now run one at a time, so "highest revision wins" holds.
  3. Same revision seen before?        same business fields -> "duplicate_revision",
                                       different -> 409 (even if that revision is stale).
  4. Otherwise: higher than current -> "applied" (replace state),
                lower than current  -> "stale" (state untouched).
  5. Record the event + revision, update the document, COMMIT.

Nothing is written unless everything is written, so after any database error
the caller can simply send the same event again.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.auth import Principal
from app.models import Document, DocumentRevision, Event
from app.schemas import EventIn


def canonical_hash(data: dict) -> str:
    """sha256 of JSON with sorted keys, so key order never matters."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class IngestResult:
    http_status: int
    body: dict = field(default_factory=dict)


def _ok(status: str, event: EventIn, **extra) -> IngestResult:
    return IngestResult(200, {
        "status": status,
        "event_id": event.event_id,
        "document_id": event.document_id,
        "revision": event.revision,
        **extra,
    })


def _conflict(error: str, message: str, event: EventIn) -> IngestResult:
    return IngestResult(409, {
        "status": "conflict",
        "error": error,
        "message": message,
        "event_id": event.event_id,
    })


def _classify_existing_event(existing: Event, payload_hash: str, event: EventIn) -> IngestResult:
    if existing.payload_hash == payload_hash:
        return _ok("retry", event, original_status=existing.outcome)
    return _conflict("event_id_reused",
                     "event_id was already used with different contents", event)


def ingest_event(session: Session, principal: Principal, event: EventIn) -> IngestResult:
    company = principal.company_id
    payload_hash = canonical_hash(event.payload())
    business = event.business_fields()
    business_hash = canonical_hash(business)

    try:
        # --- 1. event_id already recorded? ---------------------------------
        existing = session.execute(
            select(Event).where(Event.company_id == company, Event.event_id == event.event_id)
        ).scalar_one_or_none()
        if existing is not None:
            result = _classify_existing_event(existing, payload_hash, event)
            session.rollback()  # read-only so far; just end the transaction
            return result

        # --- 2. lock the document row (create an empty one if new) --------
        session.execute(
            pg_insert(Document)
            .values(company_id=company, document_id=event.document_id)
            .on_conflict_do_nothing(index_elements=["company_id", "document_id"])
        )
        doc = session.execute(
            select(Document)
            .where(Document.company_id == company, Document.document_id == event.document_id)
            .with_for_update()
        ).scalar_one()

        # --- 3. revision seen before? --------------------------------------
        seen = session.execute(
            select(DocumentRevision).where(
                DocumentRevision.company_id == company,
                DocumentRevision.document_id == event.document_id,
                DocumentRevision.revision == event.revision,
            )
        ).scalar_one_or_none()

        if seen is not None:
            if seen.business_hash != business_hash:
                session.rollback()
                return _conflict("revision_conflict",
                                 "this document revision was already received with different content",
                                 event)
            outcome = "duplicate_revision"
        # --- 4. newer or older than current? -------------------------------
        elif doc.current_revision is None or event.revision > doc.current_revision:
            outcome = "applied"
        else:
            outcome = "stale"

        # --- 5. record event (guards against a concurrent same event_id) ---
        inserted = session.execute(
            pg_insert(Event)
            .values(
                company_id=company,
                event_id=event.event_id,
                payload_hash=payload_hash,
                document_id=event.document_id,
                revision=event.revision,
                operation=event.operation,
                outcome=outcome,
                received_by=principal.identity,
            )
            .on_conflict_do_nothing(index_elements=["company_id", "event_id"])
            .returning(Event.event_id)
        ).first()
        if inserted is None:
            # Another request committed this event_id while we were working.
            session.rollback()
            winner = session.execute(
                select(Event).where(Event.company_id == company, Event.event_id == event.event_id)
            ).scalar_one()
            result = _classify_existing_event(winner, payload_hash, event)
            session.rollback()
            return result

        if seen is None:
            session.add(DocumentRevision(
                company_id=company,
                document_id=event.document_id,
                revision=event.revision,
                business_hash=business_hash,
                operation=event.operation,
                supplier=event.supplier,
                visibility=event.visibility,
                excerpt=event.excerpt,
                first_event_id=event.event_id,
            ))

        if outcome == "applied":
            doc.current_revision = event.revision
            doc.withdrawn = event.operation == "withdraw"
            doc.supplier = event.supplier
            doc.visibility = event.visibility
            doc.excerpt = event.excerpt

        current_revision = doc.current_revision
        session.commit()
        return _ok(outcome, event, current_revision=current_revision)
    except Exception:
        session.rollback()
        raise
