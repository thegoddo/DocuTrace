#!/usr/bin/env bash
# 04: Malformed events get a 4xx and change nothing.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

DOC="bad-$RUN"
FEED=$(login alder_feed)
OPS=$(login alder_operations_reader)

section "empty event_id"
call POST /events "$FEED" '{"event_id":"","document_id":"'"$DOC"'","revision":1,"operation":"withdraw"}'

section "revision as a string (no type coercion)"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-a","document_id":"'"$DOC"'","revision":"1","operation":"withdraw"}'

section "revision 0 (must be positive)"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-b","document_id":"'"$DOC"'","revision":0,"operation":"withdraw"}'

section "unknown operation"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-c","document_id":"'"$DOC"'","revision":1,"operation":"delete"}'

section "upsert missing excerpt"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-d","document_id":"'"$DOC"'","revision":1,"operation":"upsert","supplier":"X","visibility":"operations"}'

section "invalid visibility"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-e","document_id":"'"$DOC"'","revision":1,"operation":"upsert","supplier":"X","visibility":"public","excerpt":"x"}'

section "withdraw must OMIT supplier/visibility/excerpt"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-f","document_id":"'"$DOC"'","revision":1,"operation":"withdraw","supplier":"X"}'

section "trying to choose the company in the body"
call POST /events "$FEED" '{"event_id":"'"$DOC"'-g","document_id":"'"$DOC"'","revision":1,"operation":"withdraw","company":"birch"}'

section "not JSON at all"
call POST /events "$FEED" '{not json'

section "proof nothing was written: a valid event for the same document is still the FIRST revision"
call POST /events "$FEED" "$(withdraw_json "$DOC-ok" "$DOC" 1)"
note "status=applied, not stale/duplicate: none of the bad requests left any state behind"
