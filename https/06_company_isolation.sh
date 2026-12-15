#!/usr/bin/env bash
# 06: Two companies, identical event IDs, document IDs and supplier name, never mixed.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

DOC="shared-$RUN"
SUP="Shared Supplier $RUN"
A_FEED=$(login alder_feed);  B_FEED=$(login birch_feed)
A_OPS=$(login alder_operations_reader); B_OPS=$(login birch_operations_reader)

section "Alder ingests event 'iso-$RUN' for document $DOC -> applied"
call POST /events "$A_FEED" "$(upsert_json "iso-$RUN" "$DOC" 1 "$SUP" operations 30)"

section "Birch sends the SAME event_id + document_id with different terms -> applied (not retry, not 409)"
call POST /events "$B_FEED" "$(upsert_json "iso-$RUN" "$DOC" 1 "$SUP" operations 90)"

section "Birch withdraws ITS copy at rev 5"
call POST /events "$B_FEED" "$(withdraw_json "iso-$RUN-w" "$DOC" 5)"

section "Alder still sees its own document, untouched (net 30)"
ask "$A_OPS" "$SUP"

section "Birch sees its withdrawn copy -> insufficient_evidence (never Alder's 30)"
ask "$B_OPS" "$SUP"
