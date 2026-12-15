#!/usr/bin/env bash
# 05: Every hard case from events.jsonl, asked by the right (and wrong) readers.
#     Read-only. Run 09_replay_fixture.sh first on a fresh database.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

A_OPS=$(login alder_operations_reader)
A_FIN=$(login alder_finance_reader)
B_OPS=$(login birch_operations_reader)
B_FIN=$(login birch_finance_reader)

section "Kite Bearings, Alder OPERATIONS -> answered 30 (terms-02)"
note "terms-01's latest revision (3) is finance-only. Its older visible rev 2 (net 60) must NOT be used"
ask "$A_OPS" "Kite Bearings"

section "Kite Bearings, Alder FINANCE -> conflicting_evidence (45 vs 30)"
note "terms-01 rev 3 is newer, but it only replaces its OWN document, not terms-02"
ask "$A_FIN" "Kite Bearings"

section "Kite Bearings, BIRCH -> answered 90 (same supplier name and document IDs as Alder)"
ask "$B_OPS" "Kite Bearings"

section "Finch Metals -> insufficient_evidence (withdrawn at rev 4; the late rev 3 was stale)"
ask "$A_FIN" "Finch Metals"

section "Cedar Components -> insufficient_evidence ('Payment terms will be confirmed later' is not a terms line)"
ask "$A_FIN" "Cedar Components"

section "Wren Plastics, Alder FINANCE -> answered 75 (finance-only document)"
ask "$A_FIN" "Wren Plastics"

section "Hidden looks exactly like absent: these three responses are identical"
note "Alder ops asking about finance-only Wren"
ask "$A_OPS" "Wren Plastics"
note "Alder ops asking about a supplier that does not exist"
ask "$A_OPS" "No Such Supplier"
note "Birch finance asking about Alder's supplier"
ask "$B_FIN" "Wren Plastics"

section "Case and surrounding whitespace are ignored (supplier and question)"
ask "$B_OPS" "   kite BEARINGS  " "  WHAT are the payment TERMS?  "

section "Partial supplier names don't match"
ask "$B_OPS" "Kite"

section "Out-of-scope question -> 422 unsupported_question"
ask "$A_FIN" "Kite Bearings" "Who is the account manager?"
