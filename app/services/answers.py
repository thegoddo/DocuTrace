"""Answer "What are the payment terms?" for one supplier, with citations.

Rules:
  * Only the caller's company, only visibilities the caller's role may see.
  * Only each document's CURRENT state (latest revision). Withdrawn documents and
    documents whose latest revision is hidden from the caller are skipped
    entirely; we never fall back to an older revision.
  * A line supports a term only if the WHOLE line is "Payment terms: net N days."
    with N a positive integer. Everything else is ordinary document text.
  * All supporting lines agree -> answered; disagree -> conflicting_evidence
    (citations, no value); none -> insufficient_evidence.
  * "Unknown supplier" and "evidence exists but you cannot see it" produce the
    identical insufficient_evidence response, so nothing leaks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import Principal
from app.models import Document

SUPPORTED_QUESTION = "what are the payment terms?"
PAYMENT_TERMS_LINE = re.compile(r"Payment terms: net ([1-9][0-9]*) days\.")

# One definition of "trim" for both Python and SQL, so matching is identical.
TRIM_CHARS = " \t\n\r\f\v"


def normalize_supplier(name: str) -> str:
    return name.strip(TRIM_CHARS).lower()


def is_supported_question(question: str) -> bool:
    return question.strip(TRIM_CHARS).lower() == SUPPORTED_QUESTION


@dataclass(frozen=True)
class Citation:
    document_id: str
    revision: int
    line: str
    net_days: int


def extract_citations(document_id: str, revision: int, excerpt: str) -> list[Citation]:
    citations = []
    for line in excerpt.splitlines():
        match = PAYMENT_TERMS_LINE.fullmatch(line)
        if match:
            citations.append(Citation(document_id, revision, line, int(match.group(1))))
    return citations


def visible_current_documents(session: Session, principal: Principal, supplier: str) -> list[Document]:
    stmt = (
        select(Document)
        .where(
            Document.company_id == principal.company_id,           # company isolation
            Document.current_revision.is_not(None),
            Document.withdrawn.is_(False),
            Document.visibility.in_(sorted(principal.visibilities)),  # role isolation
            func.lower(func.btrim(Document.supplier, TRIM_CHARS)) == normalize_supplier(supplier),
        )
        .order_by(Document.document_id)
    )
    return list(session.execute(stmt).scalars())


def answer_payment_terms(session: Session, principal: Principal, supplier: str) -> dict:
    with session.begin():
        documents = visible_current_documents(session, principal, supplier)
        citations = [
            c
            for doc in documents
            for c in extract_citations(doc.document_id, doc.current_revision, doc.excerpt)
        ]

    values = {c.net_days for c in citations}
    if not citations:
        status, net_days = "insufficient_evidence", None
    elif len(values) == 1:
        status, net_days = "answered", values.pop()
    else:
        status, net_days = "conflicting_evidence", None

    return {
        "status": status,
        "net_days": net_days,
        "citations": [
            {"document_id": c.document_id, "revision": c.revision, "line": c.line}
            for c in citations
        ],
    }
