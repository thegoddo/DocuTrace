"""Remove rows created by the https/ curl demo scripts.

The write demos (03, 04, 06, 07) use document IDs with a run timestamp:
    demo-<ts>  shared-<ts>  bad-<ts>  rbac-<ts>  race-[a-d]-<ts>[...]
Only document IDs of exactly those shapes are matched, so fixture documents
(terms-01 ... terms-05) and anything else can never be selected.

Dry run by default: prints counts per company and prefix, never content.
With --yes, deletes in ONE transaction, in foreign-key order
(events -> document_revisions -> documents), and checks before committing
that no non-demo row was touched.

Usage:  python -m scripts.cleanup_demo_rows          # dry run
        python -m scripts.cleanup_demo_rows --yes    # delete
"""

from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import text

from app.config import get_settings
from app.db import make_engine

# Postgres regex (~) for the demo document_id shapes, anchored at both ends.
DEMO_PATTERN = r"^((demo|shared|bad|rbac)-[0-9]{9,}|race-[a-d]-[0-9]{9,}(-doc[0-9]+)?)$"

TABLES = ("events", "document_revisions", "documents")  # delete order (FK-safe)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", action="store_true", help="actually delete (default: dry run)")
    args = parser.parse_args()

    # Guard the pattern itself before touching the database.
    for fixture_id in ("terms-01", "terms-02", "terms-03", "terms-04", "terms-05"):
        assert not re.match(DEMO_PATTERN, fixture_id), f"pattern would match fixture {fixture_id}"
    for demo_id in ("demo-1797353527", "race-c-1797353569-doc7", "shared-1797353562"):
        assert re.match(DEMO_PATTERN, demo_id), f"pattern misses demo id {demo_id}"

    url = get_settings().database_url
    host = re.sub(r"^[a-z+]+://[^@]*@([^/:?]+).*", r"\1", url)
    engine = make_engine(url)
    print(f"database host: {host}")

    with engine.begin() as conn:
        summary = conn.execute(text(
            """SELECT company_id,
                      substring(document_id from '^(demo|shared|bad|rbac|race-[a-d])') AS prefix,
                      count(*) AS documents
               FROM documents WHERE document_id ~ :p
               GROUP BY 1, 2 ORDER BY 1, 2"""), {"p": DEMO_PATTERN}).all()
        counts = {t: conn.execute(text(f"SELECT count(*) FROM {t} WHERE document_id ~ :p"),
                                  {"p": DEMO_PATTERN}).scalar_one() for t in TABLES}
        keep_before = {t: conn.execute(text(f"SELECT count(*) FROM {t} WHERE document_id !~ :p"),
                                       {"p": DEMO_PATTERN}).scalar_one() for t in TABLES}

        print("demo documents by company and prefix:")
        for company, prefix, n in summary:
            print(f"  {company:<6} {prefix:<8} {n}")
        print(f"rows matching: {counts}")
        print(f"rows kept:     {keep_before}")

        if not args.yes:
            print("dry run: nothing deleted (rerun with --yes to delete)")
            return 0
        if not any(counts.values()):
            print("nothing to delete")
            return 0

        deleted = {}
        for table in TABLES:
            deleted[table] = conn.execute(text(f"DELETE FROM {table} WHERE document_id ~ :p"),
                                          {"p": DEMO_PATTERN}).rowcount

        keep_after = {t: conn.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES}
        if deleted != counts or keep_after != keep_before:
            raise RuntimeError(f"unexpected row counts (deleted={deleted}, now={keep_after}); rolled back")
        print(f"deleted:       {deleted}")
        print(f"remaining:     {keep_after}  (all non-demo rows untouched)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
