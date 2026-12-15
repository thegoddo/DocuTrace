"""Generate demo login credentials (identity + client secret).

Creates one feed identity per company and an operations + finance reader per
company. Plain secrets are written ONLY to a git-ignored file (default
.secrets/demo_credentials.env); the database stores SHA-256 hashes.
Re-running rotates every secret.

Usage:  python -m scripts.create_credentials [--out .secrets/demo_credentials.env]
"""

from __future__ import annotations

import argparse
import secrets
from pathlib import Path

from sqlalchemy import delete

from app.auth import hash_secret
from app.db import session_factory
from app.models import Credential

# (identity label, company, role)
IDENTITIES = [
    ("alder_feed", "alder", "feed"),
    ("birch_feed", "birch", "feed"),
    ("alder_operations_reader", "alder", "operations_reader"),
    ("alder_finance_reader", "alder", "finance_reader"),
    ("birch_operations_reader", "birch", "operations_reader"),
    ("birch_finance_reader", "birch", "finance_reader"),
]


def env_name(identity: str) -> str:
    return f"{identity.upper()}_SECRET"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=".secrets/demo_credentials.env")
    args = parser.parse_args()

    client_secrets = {identity: secrets.token_urlsafe(32) for identity, _, _ in IDENTITIES}
    with session_factory()() as session, session.begin():
        session.execute(delete(Credential).where(
            Credential.identity.in_([identity for identity, _, _ in IDENTITIES])))
        for identity, company, role in IDENTITIES:
            session.add(Credential(identity=identity, secret_hash=hash_secret(client_secrets[identity]),
                                   company_id=company, role=role))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "# Demo client secrets. Exchange at POST /auth/token. Never commit.\n"
        + "".join(f"{env_name(i)}={client_secrets[i]}\n" for i, _, _ in IDENTITIES),
        encoding="utf-8",
    )
    print(f"created {len(IDENTITIES)} credentials; secrets written to {out} (git-ignored)")


if __name__ == "__main__":
    main()
