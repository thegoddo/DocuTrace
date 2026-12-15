"""Authentication (JWT via PyJWT) and role-based access control.

Flow:
  1. POST /auth/token with {identity, secret}  ->  signed JWT (HS256, short-lived).
  2. Every other call sends  Authorization: Bearer <jwt>.
  3. We verify signature + expiry + issuer, then look the identity up in the
     credentials table. company_id and role come from the DATABASE, never from
     the request body; the JWT claims must agree with the DB or we refuse.
     Deleting a credential therefore revokes its tokens immediately.

RBAC: a role grants permissions; route handlers ask for a permission, not a role.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session
from app.models import Credential

JWT_ALGORITHM = "HS256"

# ---- RBAC policy ----------------------------------------------------------
EVENTS_WRITE = "events:write"
ANSWERS_READ = "answers:read"

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "feed": frozenset({EVENTS_WRITE}),
    "operations_reader": frozenset({ANSWERS_READ}),
    "finance_reader": frozenset({ANSWERS_READ}),
}

# Which document visibilities each role may see as evidence.
ROLE_VISIBILITIES: dict[str, frozenset[str]] = {
    "feed": frozenset(),
    "operations_reader": frozenset({"operations"}),
    "finance_reader": frozenset({"operations", "finance"}),
}


@dataclass(frozen=True)
class Principal:
    identity: str
    company_id: str
    role: str

    @property
    def permissions(self) -> frozenset[str]:
        return ROLE_PERMISSIONS.get(self.role, frozenset())

    @property
    def visibilities(self) -> frozenset[str]:
        return ROLE_VISIBILITIES.get(self.role, frozenset())


# ---- secrets & tokens -------------------------------------------------------
def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def issue_token(principal: Principal) -> tuple[str, int]:
    settings = get_settings()
    now = datetime.now(UTC)
    ttl = timedelta(minutes=settings.jwt_ttl_minutes)
    claims = {
        "sub": principal.identity,
        "company": principal.company_id,
        "role": principal.role,
        "iss": settings.jwt_issuer,
        "iat": now,
        "exp": now + ttl,
    }
    token = jwt.encode(claims, settings.jwt_secret, algorithm=JWT_ALGORITHM)
    return token, int(ttl.total_seconds())


def authenticate_secret(session: Session, identity: str, secret: str) -> Principal | None:
    """Check an (identity, secret) pair. Same None for unknown identity and wrong secret."""
    with session.begin():
        row = session.get(Credential, identity)
        expected = row.secret_hash if row else hash_secret("no-such-identity")
        ok = hmac.compare_digest(expected, hash_secret(secret)) and row is not None
        return Principal(row.identity, row.company_id, row.role) if ok else None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail,
                         headers={"WWW-Authenticate": "Bearer"})


_bearer = HTTPBearer(auto_error=False)


def current_principal(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: Session = Depends(get_session),
) -> Principal:
    if creds is None or not creds.credentials:
        raise _unauthorized("missing bearer token")
    settings = get_settings()
    try:
        claims = jwt.decode(
            creds.credentials,
            settings.jwt_secret,
            algorithms=[JWT_ALGORITHM],          # pinned: no "alg: none" tricks
            issuer=settings.jwt_issuer,
            options={"require": ["sub", "company", "role", "exp", "iat", "iss"]},
        )
    except jwt.ExpiredSignatureError:
        raise _unauthorized("token expired") from None
    except jwt.InvalidTokenError:
        raise _unauthorized("invalid token") from None

    # Server-side mapping is the source of truth for company and role.
    with session.begin():
        row = session.get(Credential, claims["sub"])
        if row is None or row.company_id != claims["company"] or row.role != claims["role"]:
            raise _unauthorized("credential revoked or changed")
        return Principal(row.identity, row.company_id, row.role)


def require_permission(permission: str):
    """Dependency factory: `Depends(require_permission(EVENTS_WRITE))`."""

    def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        if permission not in principal.permissions:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                f"role '{principal.role}' lacks permission '{permission}'")
        return principal

    return dependency
