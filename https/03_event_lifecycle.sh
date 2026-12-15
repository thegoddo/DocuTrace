#!/usr/bin/env bash
# 03: Every /events status on one fresh document, with the answer after each step.
#     Uses a new document + supplier per run, so it never touches the fixture data.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

DOC="demo-$RUN"
SUP="Demo Bearings $RUN"
FEED=$(login alder_feed)
OPS=$(login alder_operations_reader)
note "document_id=$DOC  supplier=\"$SUP\"  (company alder, from the feed credential)"

section "rev 1 arrives -> applied"
call POST /events "$FEED" "$(upsert_json "$DOC-e1" "$DOC" 1 "$SUP" operations 30)"
ask "$OPS" "$SUP"

section "rev 3 arrives (skipping 2) -> applied, it is the highest"
call POST /events "$FEED" "$(upsert_json "$DOC-e3" "$DOC" 3 "$SUP" operations 45)"

section "rev 2 arrives LATE -> stale (recorded, current state untouched)"
call POST /events "$FEED" "$(upsert_json "$DOC-e2" "$DOC" 2 "$SUP" operations 60)"
ask "$OPS" "$SUP"
note "still net 45 from revision 3: the late revision did not overwrite it"

section "network retry: same event_id, same JSON -> retry (not re-applied)"
call POST /events "$FEED" "$(upsert_json "$DOC-e3" "$DOC" 3 "$SUP" operations 45)"

section "same retry with the JSON keys in a different order -> still retry"
REORDERED=$(upsert_json "$DOC-e3" "$DOC" 3 "$SUP" operations 45 | jq -c 'to_entries | reverse | from_entries')
call POST /events "$FEED" "$REORDERED"

section "new event_id, same document + revision + content -> duplicate_revision"
call POST /events "$FEED" "$(upsert_json "$DOC-e3-copy" "$DOC" 3 "$SUP" operations 45)"

section "same event_id, DIFFERENT content -> 409 event_id_reused"
call POST /events "$FEED" "$(upsert_json "$DOC-e3" "$DOC" 3 "$SUP" operations 99)"

section "new event_id claims rev 2 said something else -> 409 revision_conflict (even though rev 2 is stale)"
call POST /events "$FEED" "$(upsert_json "$DOC-e2-other" "$DOC" 2 "$SUP" operations 61)"

section "withdraw at rev 5 -> applied (leaves a withdrawal marker)"
call POST /events "$FEED" "$(withdraw_json "$DOC-e5" "$DOC" 5)"
ask "$OPS" "$SUP"

section "delayed rev 4 upsert arrives -> stale: it can NOT bring the document back"
call POST /events "$FEED" "$(upsert_json "$DOC-e4" "$DOC" 4 "$SUP" operations 30)"
ask "$OPS" "$SUP"

section "a newer rev 6 upsert -> applied: the document is restored"
call POST /events "$FEED" "$(upsert_json "$DOC-e6" "$DOC" 6 "$SUP" operations 90)"
ask "$OPS" "$SUP"
