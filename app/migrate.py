"""Tiny versioned-SQL migration runner.

Applies migrations/NNN_name.sql files in order, once each, recording them in
schema_migrations. Each file runs in its own transaction, so a failing
migration leaves nothing half-applied.

Usage:  python -m app.migrate            (uses MIGRATION_DATABASE_URL, else DATABASE_URL)
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

import psycopg

from app.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
FILE_PATTERN = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
# Arbitrary constant: stops two deploys migrating the same database at once.
# Transaction-scoped, so it is safe even through a transaction-mode pooler.
MIGRATION_LOCK_KEY = 7_201_001


def to_psycopg_url(url: str) -> str:
    """Accept SQLAlchemy-style URLs (postgresql+psycopg://) too."""
    return re.sub(r"^postgresql\+\w+://", "postgresql://", url)


def discover() -> list[tuple[str, Path]]:
    found = []
    for path in sorted(MIGRATIONS_DIR.iterdir()):
        if FILE_PATTERN.match(path.name):
            found.append((path.stem, path))
    return found


def migrate(database_url: str) -> list[str]:
    applied_now: list[str] = []
    with psycopg.connect(to_psycopg_url(database_url)) as conn:
        with conn.transaction():
            conn.execute(
                """CREATE TABLE IF NOT EXISTS schema_migrations (
                       version    TEXT PRIMARY KEY,
                       checksum   TEXT NOT NULL,
                       applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"""
            )
        for version, path in discover():
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_KEY,))
                row = conn.execute(
                    "SELECT checksum FROM schema_migrations WHERE version = %s", (version,)
                ).fetchone()
                if row:
                    if row[0] != checksum:
                        raise RuntimeError(
                            f"migration {version} was edited after being applied; "
                            "add a new migration instead"
                        )
                    continue
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                    (version, checksum),
                )
                applied_now.append(version)
    return applied_now


def main() -> int:
    applied = migrate(get_settings().migrations_url)
    print("applied:", ", ".join(applied) if applied else "nothing (up to date)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
