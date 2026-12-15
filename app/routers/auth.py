"""POST /auth/token: exchange an identity + client secret for a short-lived JWT."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import authenticate_secret, issue_token
from app.db import get_session

log = logging.getLogger("docutrace.auth")
router = APIRouter()


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    identity: str = Field(min_length=1, max_length=200)
    secret: str = Field(min_length=1, max_length=500)


@router.post("/auth/token")
def login(body: TokenRequest, session: Session = Depends(get_session)) -> dict:
    principal = authenticate_secret(session, body.identity, body.secret)
    if principal is None:
        log.warning("login failed identity=%s", body.identity)  # never log the secret
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid identity or secret")
    token, expires_in = issue_token(principal)
    log.info("login ok identity=%s company=%s role=%s",
             principal.identity, principal.company_id, principal.role)
    return {"access_token": token, "token_type": "bearer", "expires_in": expires_in,
            "company": principal.company_id, "role": principal.role}
