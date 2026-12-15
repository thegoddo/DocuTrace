"""Test setup: a REAL Postgres database (TEST_DATABASE_URL), wiped before each test.

Tests never touch DATABASE_URL: we point the app at the test database before
importing it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def _read_dotenv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


_dotenv = _read_dotenv(Path(__file__).resolve().parent.parent / ".env")
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL") or _dotenv.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError("set TEST_DATABASE_URL (a disposable local Postgres database)")
# Tests TRUNCATE tables: never let them near a shared/hosted database.
if "neon.tech" in TEST_DATABASE_URL or "_test" not in TEST_DATABASE_URL.rsplit("/", 1)[-1]:
    raise RuntimeError("TEST_DATABASE_URL must be a local database whose name contains '_test'")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["MIGRATION_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault("JWT_SECRET", "test-only-signing-key-not-a-real-secret-0123456789")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.auth import hash_secret  # noqa: E402
from app.db import get_engine, session_factory  # noqa: E402
from app.main import app  # noqa: E402
from app.migrate import migrate  # noqa: E402
from app.models import Credential  # noqa: E402

# identity -> (company, role); every test identity's secret is "<identity>-secret"
IDENTITIES = {
    "alder_feed": ("alder", "feed"),
    "birch_feed": ("birch", "feed"),
    "alder_operations_reader": ("alder", "operations_reader"),
    "alder_finance_reader": ("alder", "finance_reader"),
    "birch_operations_reader": ("birch", "operations_reader"),
    "birch_finance_reader": ("birch", "finance_reader"),
}


@pytest.fixture(scope="session", autouse=True)
def _schema():
    migrate(TEST_DATABASE_URL)
    yield
    get_engine().dispose()


@pytest.fixture(autouse=True)
def clean_db(_schema):
    with get_engine().begin() as conn:
        conn.execute(text("TRUNCATE events, document_revisions, documents, credentials"))
    with session_factory()() as session, session.begin():
        for identity, (company, role) in IDENTITIES.items():
            session.add(Credential(identity=identity, secret_hash=hash_secret(f"{identity}-secret"),
                                   company_id=company, role=role))
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def token(client):
    """token("alder_feed") -> a valid JWT for that identity."""
    cache: dict[str, str] = {}

    def get(identity: str) -> str:
        if identity not in cache:
            resp = client.post("/auth/token",
                               json={"identity": identity, "secret": f"{identity}-secret"})
            assert resp.status_code == 200, resp.text
            cache[identity] = resp.json()["access_token"]
        return cache[identity]

    return get


@pytest.fixture
def post_event(client, token):
    """post_event("alder_feed", {...}) -> response."""

    def post(identity: str, event: dict):
        return client.post("/events", json=event,
                           headers={"Authorization": f"Bearer {token(identity)}"})

    return post


def fetch_document(company: str, document_id: str) -> dict | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            text("SELECT current_revision, withdrawn, supplier, visibility, excerpt "
                 "FROM documents WHERE company_id = :c AND document_id = :d"),
            {"c": company, "d": document_id},
        ).mappings().first()
        return dict(row) if row else None


def count(sql: str, **params) -> int:
    with get_engine().connect() as conn:
        return conn.execute(text(sql), params).scalar_one()


def upsert(event_id: str, document_id: str, revision: int, *, supplier="Kite Bearings",
           visibility="operations", excerpt="Payment terms: net 30 days.") -> dict:
    return {"event_id": event_id, "document_id": document_id, "revision": revision,
            "operation": "upsert", "supplier": supplier, "visibility": visibility,
            "excerpt": excerpt}


def withdraw(event_id: str, document_id: str, revision: int) -> dict:
    return {"event_id": event_id, "document_id": document_id, "revision": revision,
            "operation": "withdraw"}
