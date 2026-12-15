"""Rehearse pending migrations on a throwaway Neon branch before touching production.

  1. Create a copy-on-write branch of `production` (same schema AND data, instantly).
  2. Record schema version + row counts + a sample answer on the branch.
  3. Run the migrations on the branch (direct connection), timed.
  4. Check: new schema version, row counts unchanged, same sample answer,
     and a second run is a no-op.
  5. Delete the branch (unless --keep).

Connection strings are captured from the Neon CLI and never printed.

Usage:  python -m scripts.rehearse_migration [--parent production] [--keep]
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.auth import Principal
from app.db import make_engine
from app.migrate import discover, migrate
from app.services.answers import answer_payment_terms

SAMPLE_READER = Principal("rehearsal", "alder", "finance_reader")
SAMPLE_SUPPLIER = "Kite Bearings"


def neon(*args: str) -> str:
    exe = shutil.which("neon")
    if exe is None:
        sys.exit("neon CLI not found on PATH")
    result = subprocess.run([exe, *args], capture_output=True, text=True)
    if result.returncode != 0:
        # stderr from the CLI does not contain connection strings, but mask anyway
        sys.exit("neon " + " ".join(args[:2]) + " failed:\n"
                 + re.sub(r"postgres(ql)?://\S+", "<redacted>", result.stderr))
    return result.stdout.strip()


def snapshot(engine) -> dict:
    with engine.connect() as conn:
        version = conn.execute(text("SELECT max(version) FROM schema_migrations")).scalar()
        counts = {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one()
                  for t in ("events", "documents", "document_revisions", "credentials")}
        indexes = sorted(conn.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")).scalars())
    with sessionmaker(bind=engine)() as session:
        answer = answer_payment_terms(session, SAMPLE_READER, SAMPLE_SUPPLIER)
    return {"version": version, "counts": counts, "indexes": indexes, "answer": answer}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", default="production")
    parser.add_argument("--keep", action="store_true", help="do not delete the branch")
    args = parser.parse_args()

    branch = "rehearsal-" + datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    print(f"[1] creating branch {branch} from {args.parent} (copy-on-write)")
    neon("branches", "create", "--name", branch, "--parent", args.parent, "--no-secrets")
    try:
        direct_url = neon("connection-string", branch)  # direct (unpooled): for DDL
        engine = make_engine(direct_url)
        host = re.sub(r"^[a-z+]+://[^@]*@([^/:?]+).*", r"\1", direct_url)
        print(f"    branch endpoint: {host}")

        before = snapshot(engine)
        print(f"[2] before: schema={before['version']} counts={before['counts']}")
        print(f"    sample answer ({SAMPLE_SUPPLIER}, finance): {before['answer']['status']}")
        print(f"    migrations on disk: {[v for v, _ in discover()]}")

        started = time.perf_counter()
        applied = migrate(direct_url)
        elapsed = time.perf_counter() - started
        print(f"[3] applied {applied or 'nothing'} in {elapsed:.2f}s")

        after = snapshot(engine)
        new_indexes = sorted(set(after["indexes"]) - set(before["indexes"]))
        print(f"[4] after:  schema={after['version']} counts={after['counts']}")
        print(f"    new indexes: {new_indexes}")
        checks = {
            "row counts unchanged": before["counts"] == after["counts"],
            "sample answer unchanged": before["answer"] == after["answer"],
            "second run is a no-op": migrate(direct_url) == [],
        }
        for name, ok in checks.items():
            print(f"    {'PASS' if ok else 'FAIL'}  {name}")
        engine.dispose()
        return 0 if all(checks.values()) else 1
    finally:
        if args.keep:
            print(f"[5] keeping branch {branch}")
        else:
            neon("branches", "delete", branch)
            print(f"[5] deleted branch {branch}")


if __name__ == "__main__":
    sys.exit(main())
