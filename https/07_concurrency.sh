#!/usr/bin/env bash
# 07: Simultaneous requests over real HTTP. Each curl runs in the background, all
#     fired together; the server handles them on separate pooled Neon connections.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

N="${N:-10}"
FEED=$(login alder_feed)
OPS=$(login alder_operations_reader)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

fire() {   # fire <name> <json>...  (all requests in parallel, then tally statuses)
  local name=$1; shift; local i=0
  for body in "$@"; do
    curl -s --max-time 90 -o "$TMP/$name.$i.json" -w '%{http_code}' -X POST "$BASE_URL/events" \
         -H "Authorization: Bearer $FEED" -H 'content-type: application/json' \
         --data-raw "$body" > "$TMP/$name.$i.code" &
    i=$((i + 1))
  done
  wait
  for f in "$TMP/$name".*.json; do
    printf '%s %s\n' "$(cat "${f%.json}.code")" "$(jq -r .status "$f" 2>/dev/null)"
  done | sort | uniq -c | sed 's/^/    /'
}

section "A) the SAME event sent $N times at once -> exactly 1 applied, $((N - 1)) retry"
DOC="race-a-$RUN"; SUP="Race A $RUN"
EVENT=$(upsert_json "$DOC-e1" "$DOC" 1 "$SUP" operations 30)
BODIES=()
for _ in $(seq "$N"); do BODIES+=("$EVENT"); done
printf '\033[33m$ %s\033[0m\n' "$N x curl -X POST $BASE_URL/events ... &   (same body)"
fire a "${BODIES[@]}"

section "B) revisions 1..$N of one document, all at once -> the highest ($N) wins"
DOC="race-b-$RUN"; SUP="Race B $RUN"
BODIES=()
for r in $(seq "$N" | shuf 2>/dev/null || seq "$N"); do
  BODIES+=("$(upsert_json "$DOC-e$r" "$DOC" "$r" "$SUP" operations "$r")")
done
printf '\033[33m$ %s\033[0m\n' "$N x curl -X POST $BASE_URL/events ... &   (revisions shuffled)"
fire b "${BODIES[@]}"
note "final state, read back through /answers: expect net $N days at revision $N"
ask "$OPS" "$SUP"

section "C) one event_id reused on $N DIFFERENT documents at once -> 1 applied, $((N - 1)) x 409"
note "different documents = different row locks; only the events primary key protects event_id"
BODIES=()
for i in $(seq "$N"); do
  BODIES+=("$(upsert_json "race-c-$RUN" "race-c-$RUN-doc$i" 1 "Race C $RUN" operations 30)")
done
fire c "${BODIES[@]}"

section "D) same document + revision, $N DIFFERENT contents at once -> 1 applied, $((N - 1)) x 409"
DOC="race-d-$RUN"
BODIES=()
for i in $(seq "$N"); do
  BODIES+=("$(upsert_json "$DOC-e$i" "$DOC" 1 "Race D $RUN" operations "$i")")
done
fire d "${BODIES[@]}"
