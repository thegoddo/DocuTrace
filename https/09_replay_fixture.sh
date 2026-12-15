#!/usr/bin/env bash
# 09: Replay events.jsonl with curl: one line per request, in file order, each
#     line's "event" sent under its "feed" credential. Continues past the
#     intentional 409. On a fresh database: 7 applied, 2 stale, 1 retry,
#     1 duplicate_revision, 1 x 409. Replaying again: 11 retry + the same 409.
cd "$(dirname "$0")/.." && . https/_lib.sh
wake

declare -A TOKENS
n=0
while IFS= read -r line || [ -n "$line" ]; do
  [ -z "$line" ] && continue
  n=$((n + 1))
  feed=$(jq -r .feed <<<"$line")
  event=$(jq -c .event <<<"$line")
  [ -z "${TOKENS[$feed]:-}" ] && TOKENS[$feed]=$(login "$feed")

  resp=$(curl -s --max-time 90 -w $'\n%{http_code}' -X POST "$BASE_URL/events" \
           -H "Authorization: Bearer ${TOKENS[$feed]}" -H 'content-type: application/json' \
           --data-raw "$event")
  code=${resp##*$'\n'}
  status=$(jq -r .status <<<"${resp%$'\n'*}" 2>/dev/null)
  printf 'line %2d  %-10s %-8s %-9s rev %-2s -> HTTP %s %s\n' "$n" "$feed" \
    "$(jq -r .event_id <<<"$event")" "$(jq -r .document_id <<<"$event")" \
    "$(jq -r .revision <<<"$event")" "$code" "$status"
done < events.jsonl
