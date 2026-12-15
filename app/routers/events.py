"""POST /events: the event controller. Thin on purpose: auth, validate, delegate."""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import EVENTS_WRITE, Principal, require_permission
from app.db import get_session
from app.schemas import EventIn
from app.services.ingest import ingest_event

log = logging.getLogger("docutrace.events")
router = APIRouter()


@router.post("/events")
def post_event(
    event: EventIn,  # validated before any DB work; malformed -> 422, nothing written
    principal: Principal = Depends(require_permission(EVENTS_WRITE)),
    session: Session = Depends(get_session),
) -> JSONResponse:
    try:
        result = ingest_event(session, principal, event)
    except SQLAlchemyError as exc:
        # The transaction was rolled back, so nothing was recorded: safe to retry.
        log.error("ingest db_error company=%s event_id=%s error=%s",
                  principal.company_id, event.event_id, type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "error", "error": "database_unavailable", "retryable": True},
        )
    # Log identifiers and outcome only: never tokens, suppliers or excerpts.
    log.info("ingest company=%s feed=%s event_id=%s document_id=%s revision=%s status=%s http=%s",
             principal.company_id, principal.identity, event.event_id, event.document_id,
             event.revision, result.body["status"], result.http_status)
    return JSONResponse(status_code=result.http_status, content=result.body)
