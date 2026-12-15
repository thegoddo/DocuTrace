"""Replay events.jsonl against a running service, one line per request, in file order.

Each line is {"feed": "<label>", "event": {...}}; only "event" is sent, using
that feed's credential. Expected errors (e.g. the final Alder 409) are printed
and the replay continues.

Usage:  python -m scripts.replay [--base-url http://localhost:8000]
                                  [--file events.jsonl]
                                  [--credentials .secrets/demo_credentials.env]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

def login(client: httpx.Client, identity: str, secrets_file: dict[str, str]) -> str:
    secret = secrets_file[f"{identity.upper()}_SECRET"]
    resp = client.post("/auth/token", json={"identity": identity, "secret": secret})
    resp.raise_for_status()
    return resp.json()["access_token"]


def load_env_file(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--file", default="events.jsonl")
    parser.add_argument("--credentials", default=".secrets/demo_credentials.env")
    args = parser.parse_args()

    secrets_file = load_env_file(Path(args.credentials))
    counts: dict[str, int] = {}
    tokens: dict[str, str] = {}  # feed label -> JWT, fetched once per feed
    with httpx.Client(base_url=args.base_url, timeout=30) as client:
        for line_no, line in enumerate(Path(args.file).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            wrapper = json.loads(line)
            feed, event = wrapper["feed"], wrapper["event"]
            if feed not in tokens:
                tokens[feed] = login(client, feed, secrets_file)
            token = tokens[feed]
            resp = client.post("/events", json=event, headers={"Authorization": f"Bearer {token}"})
            try:
                status = resp.json().get("status", "?")
            except ValueError:
                status = "?"
            counts[f"{resp.status_code} {status}"] = counts.get(f"{resp.status_code} {status}", 0) + 1
            print(f"line {line_no:>3}  {feed:<10}  {event.get('event_id', '?'):<8}  "
                  f"{event.get('document_id', '?'):<9} rev {event.get('revision', '?'):<3} "
                  f"-> HTTP {resp.status_code} {status}")
    print("summary:", ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
