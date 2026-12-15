#!/usr/bin/env bash
# 02: JWT login, and what each role is (not) allowed to do.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

section "Login: identity + secret -> short-lived JWT"
note "company and role in the reply come from the server's credentials table"
body=$(jq -nc --arg s "$(secret_for alder_feed)" '{identity:"alder_feed", secret:$s}')
printf '\033[33m$ %s\033[0m\n' "curl -X POST $BASE_URL/auth/token -d '{\"identity\":\"alder_feed\",\"secret\":\"\$SECRET\"}'"
curl -s --max-time 90 "$BASE_URL/auth/token" -H 'content-type: application/json' --data-raw "$body" \
  | jq '.access_token |= (.[0:12] + "...(hidden)")'

section "Wrong secret and unknown identity: same 401, so identities can't be probed"
call POST /auth/token "" '{"identity":"alder_feed","secret":"wrong"}'
call POST /auth/token "" '{"identity":"nobody","secret":"wrong"}'

FEED=$(login alder_feed)
OPS=$(login alder_operations_reader)
EVENT=$(withdraw_json "rbac-$RUN" "rbac-$RUN" 1)

section "No token -> 401"
call POST /events "" "$EVENT"

section "Forged token (signed with another key) -> 401"
call POST /events "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGRlcl9mZWVkIn0.forged-signature" "$EVENT"

section "A reader cannot ingest events -> 403"
call POST /events "$OPS" "$EVENT"

section "A feed cannot read answers -> 403"
ask "$FEED" "Kite Bearings"

section "Company is never taken from the body: an unknown field is rejected -> 422"
call POST /answers "$OPS" '{"supplier":"Kite Bearings","question":"What are the payment terms?","company":"birch"}'
