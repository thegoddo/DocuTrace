-- 001: core schema for the document feed.
-- Every table is scoped by company_id: two companies may reuse the same
-- document_id / event_id / supplier names without ever colliding.

CREATE TABLE companies (
    company_id TEXT PRIMARY KEY
);

-- Login identities. A client exchanges (identity, secret) for a short-lived
-- JWT at POST /auth/token. We store only a SHA-256 hash of the secret (it is
-- 256 bits of randomness, so a slow password hash is not needed); the plain
-- secret is written once by scripts/create_credentials.py and never stored.
-- company_id and role live HERE, on the server: they are the source of truth.
CREATE TABLE credentials (
    identity     TEXT PRIMARY KEY,
    secret_hash  TEXT NOT NULL,
    company_id   TEXT NOT NULL REFERENCES companies (company_id),
    role         TEXT NOT NULL CHECK (role IN ('feed', 'operations_reader', 'finance_reader')),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Current state: exactly one row per (company, document).
-- This row is also the lock target that serialises writers of one document.
-- current_revision IS NULL means "lock row created, no revision applied yet"
-- (only ever visible inside an in-flight transaction).
CREATE TABLE documents (
    company_id       TEXT NOT NULL REFERENCES companies (company_id),
    document_id      TEXT NOT NULL,
    current_revision INTEGER CHECK (current_revision > 0),
    withdrawn        BOOLEAN NOT NULL DEFAULT false,
    supplier         TEXT,
    visibility       TEXT CHECK (visibility IN ('operations', 'finance')),
    excerpt          TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id),
    -- a live (non-withdrawn) applied document always has its business fields
    CHECK (current_revision IS NULL OR withdrawn
           OR (supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL))
);

-- Every revision ever seen for a document (applied or stale), with a hash of
-- its business fields. Lets us tell "duplicate revision" from "conflicting
-- revision" even for revisions that never became current.
CREATE TABLE document_revisions (
    company_id    TEXT NOT NULL,
    document_id   TEXT NOT NULL,
    revision      INTEGER NOT NULL CHECK (revision > 0),
    business_hash TEXT NOT NULL,
    operation     TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier      TEXT,
    visibility    TEXT CHECK (visibility IN ('operations', 'finance')),
    excerpt       TEXT,
    first_event_id TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id, revision),
    FOREIGN KEY (company_id, document_id) REFERENCES documents (company_id, document_id)
);

-- Append-only log of every accepted event (rejected 4xx/409 events are not
-- stored, so replaying them gives the same answer again).
CREATE TABLE events (
    company_id   TEXT NOT NULL REFERENCES companies (company_id),
    event_id     TEXT NOT NULL,
    payload_hash TEXT NOT NULL,          -- sha256 of canonical JSON (sorted keys)
    document_id  TEXT NOT NULL,
    revision     INTEGER NOT NULL CHECK (revision > 0),
    operation    TEXT NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    outcome      TEXT NOT NULL CHECK (outcome IN ('applied', 'stale', 'duplicate_revision')),
    received_by  TEXT NOT NULL,          -- feed identity label, never the token
    received_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, event_id)
);

CREATE INDEX documents_supplier_lookup
    ON documents (company_id, lower(btrim(supplier)));

INSERT INTO companies (company_id) VALUES ('alder'), ('birch');
