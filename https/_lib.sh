# Shared helpers for the curl demo scripts. Sourced, not run.
#
#   BASE_URL      target service (default: the live Render deployment)
#   SECRETS_FILE  demo client secrets (default: .secrets/demo_credentials.env)
#
# Tokens and secrets are never printed: commands are echoed with $TOKEN.

BASE_URL="${BASE_URL:-https://docutrace-758n.onrender.com}"
SECRETS_FILE="${SECRETS_FILE:-.secrets/demo_credentials.env}"
QUESTION="What are the payment terms?"

command -v curl >/dev/null || { echo "curl is required"; exit 1; }
command -v jq   >/dev/null || { echo "jq is required (scoop install jq / apt install jq)"; exit 1; }

if [ -f "$SECRETS_FILE" ]; then
  set -a; . "$SECRETS_FILE"; set +a
else
  echo "secrets file not found: $SECRETS_FILE (run: uv run python -m scripts.create_credentials)"; exit 1
fi

# Unique per run, so write demos never collide with earlier runs or fixture data.
RUN="${RUN:-$(date +%s)}"

bold()    { printf '\n\033[1m%s\033[0m\n' "$*"; }
section() { printf '\n\033[1;36m==== %s ====\033[0m\n' "$*"; }
note()    { printf '\033[2m# %s\033[0m\n' "$*"; }

secret_for() {                     # alder_feed -> $ALDER_FEED_SECRET
  local var
  var="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')_SECRET"
  printf '%s' "${!var}"
}

login() {                          # login <identity>  -> prints JWT (capture it, don't echo it)
  local body
  body=$(jq -nc --arg i "$1" --arg s "$(secret_for "$1")" '{identity:$i, secret:$s}')
  curl -s --max-time 90 "$BASE_URL/auth/token" -H 'content-type: application/json' \
       --data-raw "$body" | jq -r '.access_token // empty'
}

# call <METHOD> <path> [token] [json-body]
# Echoes the curl command (token masked), then the HTTP status and pretty JSON.
# Sets LAST_CODE and LAST_BODY for scripts that want to inspect the result.
call() {
  local method=$1 path=$2 token=${3:-} body=${4:-}
  local shown="curl -X $method $BASE_URL$path"
  [ -n "$token" ] && shown+=" -H 'Authorization: Bearer \$TOKEN'"
  [ -n "$body" ]  && shown+=" -H 'content-type: application/json' -d '$body'"
  printf '\033[33m$ %s\033[0m\n' "$shown"

  local args=(-s --max-time 90 -w $'\n%{http_code}' -X "$method" "$BASE_URL$path")
  [ -n "$token" ] && args+=(-H "Authorization: Bearer $token")
  [ -n "$body" ]  && args+=(-H 'content-type: application/json' --data-raw "$body")

  local out
  out=$(curl "${args[@]}")
  LAST_CODE=${out##*$'\n'}
  LAST_BODY=${out%$'\n'*}
  printf '\033[32m<- HTTP %s\033[0m\n' "$LAST_CODE"
  if [ -n "$LAST_BODY" ]; then
    printf '%s\n' "$LAST_BODY" | jq . 2>/dev/null || printf '%s\n' "$LAST_BODY"
  fi
}

ask() {                            # ask <token> <supplier> [question]
  call POST /answers "$1" "$(jq -nc --arg s "$2" --arg q "${3:-$QUESTION}" '{supplier:$s, question:$q}')"
}

upsert_json() {                    # upsert_json <event_id> <document_id> <revision> <supplier> <visibility> <net_days>
  jq -nc --arg e "$1" --arg d "$2" --argjson r "$3" --arg s "$4" --arg v "$5" \
         --arg x "Demo schedule.
Payment terms: net $6 days." \
     '{event_id:$e, document_id:$d, revision:$r, operation:"upsert", supplier:$s, visibility:$v, excerpt:$x}'
}

withdraw_json() {                  # withdraw_json <event_id> <document_id> <revision>
  jq -nc --arg e "$1" --arg d "$2" --argjson r "$3" \
     '{event_id:$e, document_id:$d, revision:$r, operation:"withdraw"}'
}

wake() {                           # free Render instances sleep; wait for one /healthz
  note "target: $BASE_URL (waking it up if it is asleep, can take ~1 min)"
  curl -s --max-time 120 -o /dev/null "$BASE_URL/healthz" || true
}
