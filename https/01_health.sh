#!/usr/bin/env bash
# 01: Is it up, and is it really talking to Neon?
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

section "Liveness: the process is running (no database call)"
call GET /healthz

section "Readiness: database reachable AND migrated"
note "schema_version is read from Neon's schema_migrations table"
call GET /readyz
