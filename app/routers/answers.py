"""POST /answers: the answers controller."""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import ANSWERS_READ, Principal, require_permission
from app.db import get_session
from app.services.answers import SUPPORTED_QUESTION, answer_payment_terms, is_supported_question

log = logging.getLogger("docutrace.answers")
router = APIRouter()


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    supplier: str = Field(min_length=1, max_length=500)
    question: str = Field(min_length=1, max_length=500)


@router.post("/answers")
def post_answer(
    body: AnswerRequest,
    principal: Principal = Depends(require_permission(ANSWERS_READ)),
    session: Session = Depends(get_session),
) -> JSONResponse:
    if not is_supported_question(body.question):
        # Documented 4xx for out-of-scope questions.
        return JSONResponse(status_code=422, content={
            "status": "unsupported_question",
            "message": f"only '{SUPPORTED_QUESTION}' is supported (case and surrounding whitespace ignored)",
        })
    try:
        result = answer_payment_terms(session, principal, body.supplier)
    except SQLAlchemyError as exc:
        log.error("answer db_error company=%s reader=%s error=%s",
                  principal.company_id, principal.identity, type(exc).__name__)
        return JSONResponse(status_code=503, content={
            "status": "error", "error": "database_unavailable", "retryable": True})

    # Log the outcome only: no supplier names, excerpts or lines.
    log.info("answer company=%s reader=%s status=%s citations=%d",
             principal.company_id, principal.identity, result["status"], len(result["citations"]))
    return JSONResponse(status_code=200, content=result)
