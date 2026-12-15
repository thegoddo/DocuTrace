"""Read-only smoke check against a running deployment.

Proves the service is up, its database (Neon) is reachable and migrated, and
that it reads real rows back through the full auth + answer path. Writes nothing.

Usage:  python -m scripts.smoke --base-url https://<service>.onrender.com
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

from scripts.replay import load_env_file, login

QUESTION = "What are the payment terms?"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", default=".secrets/demo_credentials.env")
    args = parser.parse_args()

    secrets_file = load_env_file(Path(args.credentials))
    failures = 0

    def check(name: str, ok: bool, detail: str) -> None:
        nonlocal failures
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<42} {detail}")

    # Free hosting tiers sleep when idle: allow a cold start.
    with httpx.Client(base_url=args.base_url, timeout=90) as client:
        started = time.perf_counter()
        r = client.get("/healthz")
        check("process is up (/healthz)", r.status_code == 200,
              f"HTTP {r.status_code} in {time.perf_counter() - started:.1f}s")

        r = client.get("/readyz")
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        check("database reachable + migrated (/readyz)", r.status_code == 200,
              f"HTTP {r.status_code} {body}")

        token = login(client, "alder_finance_reader", secrets_file)
        check("reader login (/auth/token)", bool(token), "JWT issued")
        auth = {"Authorization": f"Bearer {token}"}

        r = client.post("/answers", json={"supplier": "Wren Plastics", "question": QUESTION},
                        headers=auth)
        body = r.json()
        check("reads Neon rows: Wren Plastics (finance)",
              r.status_code == 200 and body.get("status") == "answered",
              f"HTTP {r.status_code} status={body.get('status')} net_days={body.get('net_days')} "
              f"citations={[(c['document_id'], c['revision']) for c in body.get('citations', [])]}")

        r = client.post("/answers", json={"supplier": "Kite Bearings", "question": QUESTION},
                        headers=auth)
        check("knows when not to answer: Kite (finance)",
              r.status_code == 200 and r.json().get("status") == "conflicting_evidence",
              f"HTTP {r.status_code} status={r.json().get('status')}")

        ops = login(client, "alder_operations_reader", secrets_file)
        r = client.post("/answers", json={"supplier": "Wren Plastics", "question": QUESTION},
                        headers={"Authorization": f"Bearer {ops}"})
        check("role isolation: Wren hidden from operations",
              r.status_code == 200 and r.json().get("status") == "insufficient_evidence",
              f"HTTP {r.status_code} status={r.json().get('status')}")

        r = client.post("/events", json={"event_id": "smoke", "document_id": "smoke",
                                         "revision": 1, "operation": "withdraw"}, headers=auth)
        check("readers cannot ingest", r.status_code == 403, f"HTTP {r.status_code}")

    print("smoke check:", "OK" if failures == 0 else f"{failures} FAILED")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
