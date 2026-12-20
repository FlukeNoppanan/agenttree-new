#!/usr/bin/env bash
set -eu
: "${AGENTTREE_API_KEY:?Set an explicitly scoped API key}"
base="${AGENTTREE_URL:-http://localhost:5173}/api/public/v3"
request_id() { python3 -c 'from uuid import uuid4; print(uuid4())'; }
api() { curl --no-progress-meter --fail-with-body -H "Authorization: Bearer ${AGENTTREE_API_KEY}" "$@"; }

api "$base/models"
created=$(api -X POST "$base/conversations" -H "Content-Type: application/json" \
  --data "{\"request_id\":\"$(request_id)\"}")
conversation=$(printf '%s' "$created" | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
endpoint="$base/conversations/$conversation"
id="${AGENTTREE_REQUEST_ID:-$(request_id)}"
printf 'Conversation %s, message request %s\n' "$conversation" "$id" >&2
api -X POST "$endpoint/messages" -H "Content-Type: application/json" \
  --data "{\"request_id\":\"$id\",\"text\":\"What is the capital of Thailand?\"}"
api "$endpoint"
