"""Ask the payment-terms question from the command line.

Usage:  python -m scripts.ask <reader identity> "<supplier>" [--base-url http://localhost:8000]
e.g.    python -m scripts.ask alder_finance_reader "Kite Bearings"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

from scripts.replay import load_env_file, login


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("identity")
    parser.add_argument("supplier")
    parser.add_argument("--question", default="What are the payment terms?")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--credentials", default=".secrets/demo_credentials.env")
    args = parser.parse_args()

    secrets_file = load_env_file(Path(args.credentials))
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        token = login(client, args.identity, secrets_file)
        resp = client.post("/answers", json={"supplier": args.supplier, "question": args.question},
                           headers={"Authorization": f"Bearer {token}"})
    print(f"HTTP {resp.status_code}")
    print(json.dumps(resp.json(), indent=2))
    return 0 if resp.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
