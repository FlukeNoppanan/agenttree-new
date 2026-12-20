# AgentTree Public Conversational API v3

OpenAPI is available from the running Studio at `GET /openapi.json`. The checked-in [v3 OpenAPI specification](public-api-v3.openapi.json) contains the v3 routes and their referenced schemas.

## Authentication

Sign in to the Studio account first. The existing authenticated `POST /api/auth/tokens` operation accepts an explicit `conversation_scopes` list. Use a trusted same-origin Studio session when issuing keys. The response contains the raw `token` once. Existing Account controls can list and revoke these keys.

Example request body for a full local conversation workflow:

```json
{
  "name": "Scheduler integration",
  "conversation_scopes": [
    "conversation:read", "conversation:write", "model:use",
    "team:create", "team:approve", "team:execute",
    "attachment:access", "event:read"
  ]
}
```

Set `Authorization: Bearer <agenttree-api-key>` on every v3 request. A nonempty scope list opts the issued key into v3; use a separate existing-style key for v1, v2, and the legacy Runtime invocation API. Studio cookies cannot authenticate v3. A v3 grant is evaluated alongside the current account and Tree grants. Conversation ownership is the Studio user. People using different Studio user accounts cannot retrieve each other's conversation objects or cursors.

| Scope | Permits |
| --- | --- |
| `conversation:read` | Conversation, messages, requirements, lifecycle, linked team/run status and results |
| `conversation:write` | Create and update conversations, archive/delete and cancel work, subject to the operation's additional grants |
| `model:use` | Discover and select qualified Models and send or clarify an Assistant turn |
| `team:create` | Request Architect and save a team within the user's existing Team and Model permissions |
| `team:approve` | Approve a Blueprint or authorize automatic Blueprint acceptance |
| `team:execute` | Start/retry execution or select a bound Team within the user's existing grants |
| `knowledge:research`, `knowledge:retain` | Explicitly authorize external research or persistence of reviewed knowledge under administrator policy and RKSA |
| `attachment:access` | Upload/download file bodies, read file metadata and submit turns using attachment context |
| `event:read` | Page and stream durable events, together with conversation read |
| `external:model`, `external:attachment` | Authorize external Model calls or attachment transfer, with explicit per-operation consent |

The token that starts a lifecycle owns public approve/execute/retry operations for that lifecycle. A different currently authorized key owned by the same user can read or cancel it with the applicable grants. Workers recheck the originating grants before dispatch and at processing boundaries. Revocation is cooperative once a Provider request is in flight; a sent HTTP request may still incur charges. Treat a transcript as sensitive because it can contain content derived from previously authorized attachments.

## Endpoints

All paths below begin with `/api/public/v3`. Use UUIDs for conversation, run, lifecycle and attachment identifiers.

| Method and path | Input or result |
| --- | --- |
| GET `/models` | Qualified Assistant models and eligible Architect models when authorized |
| POST `/conversations` | `request_id`, optional `assistant_model_id`; returns conversation (201) |
| GET `/conversations` | `archived`, `query`, `offset`; 50 rows per page |
| GET `/conversations/{id}` | Current state, operation ID, Requirement Version and Lifecycle ID |
| GET `/conversations/{id}/messages` | `offset`, `limit` up to 100; ordered transcript |
| POST `/conversations/{id}/messages` | `request_id`, `text`, `upload_ids`, optional `retry_of_assistant_id`, `allow_external_models`, `share_attachments_with_cloud`; returns 202 |
| PUT `/conversations/{id}/assistant-model` | `model_id` UUID or null for automatic selection |
| POST `/conversations/{id}/attachments?filename=notes.txt` | `application/octet-stream` body, optional `X-Content-SHA256`; returns extraction metadata (201) |
| GET `/conversations/{id}/attachments/{attachment_id}` | Owner-scoped original file |
| GET `/conversations/{id}/requirements` | Current version and structured requirements, or null |
| POST `/conversations/{id}/clarifications` | `request_id`, `requirement_version`, `answers`; optional `Accept-Language: th` |
| POST `/conversations/{id}/lifecycle` | Explicit execution, Model, research, budget and transfer scope |
| GET `/conversations/{id}/lifecycle/{lifecycle_id}` | State, validation, Blueprint when available, Team Version, Run, knowledge gate and retry flags |
| POST `/conversations/{id}/lifecycle/{lifecycle_id}/approve` | `proposal_id`, optional `execute` |
| POST `/conversations/{id}/lifecycle/{lifecycle_id}/execute` | Start the approved and still bound Team |
| POST `/conversations/{id}/lifecycle/{lifecycle_id}/cancel` | Request cancellation |
| POST `/conversations/{id}/lifecycle/{lifecycle_id}/retry` | `request_id`, optional `continue_research`; reuse a supported checkpoint |
| POST `/conversations/{id}/assistant-cancel` | Active `turn_id` |
| PUT `/conversations/{id}/bound-team` | `tree_id` UUID or null and current `conversation_version` |
| GET `/conversations/{id}/team` | Bound Team and pinned version if accessible |
| GET `/conversations/{id}/runs/{run_id}` | App-owned state and safe error code |
| GET `/conversations/{id}/final` | Latest direct/team answer, or select a historical Team Run with `?run_id=`; partial delivery is explicit |
| GET `/conversations/{id}/events` | `after` numeric cursor, `limit` up to 100 |
| GET `/conversations/{id}/stream` | SSE `Last-Event-ID` header or `after` query |
| PUT `/conversations/{id}/archive` | `archived` true or false |
| DELETE `/conversations/{id}` | Delete an inactive owned conversation; linked Team and Run records remain accessible under their existing policies |

## Conversation and execution examples

Set the environment variables `AGENTTREE_URL` and `AGENTTREE_API_KEY`. Neither the example scripts nor the following snippets contain a live key.

- [Python message and polling client](examples/conversational-api-v3/chat.py). Set `AGENTTREE_MODEL` to select a model at creation. Set `AGENTTREE_CONVERSATION` to continue a previous chat. Reuse `AGENTTREE_REQUEST_ID` if submission failed ambiguously and the payload is identical.
- [JavaScript SSE client](examples/conversational-api-v3/events.mjs). Pass the conversation ID and an optional saved numeric cursor.
- [cURL direct chat example](examples/conversational-api-v3/chat.sh).

The following snippets assume `URL` ends in `/api/public/v3`, `CONVERSATION` contains a returned conversation ID, and the current session has a matching scoped bearer. Generate a fresh UUID for every new intent and retain it with the payload.

**File upload and attachment reference**

```bash
curl --fail-with-body -H "Authorization: Bearer $AGENTTREE_API_KEY" \
  -H "Content-Type: application/octet-stream" \
  --data-binary @notes.txt \
  "$URL/conversations/$CONVERSATION/attachments?filename=notes.txt"
```

Include the returned `id` in `upload_ids` when sending a message. Extraction reports what was parsed and, where applicable, the amount supplied. A truncated excerpt cannot represent complete coverage. Local is the default for v3 Assistant turns. To use a cloud Model set `allow_external_models: true` in the turn. For attachment context, explicitly set `share_attachments_with_cloud: true` and use a key with both external scopes. The shared Local-only state, transfer rules and Provider quotas still apply.

**Structured clarification**

When conversation state is `CLARIFYING`, read the current `questions` and `requirements.version`. Send an answer accepted by its question kind.

```json
{
  "request_id": "04800f92-04f5-4cc8-a2fa-35ffaeef3662",
  "requirement_version": 1,
  "answers": [{"field": "constraints", "choices": ["2 hours"]}]
}
```

POST that body to `/conversations/{id}/clarifications`. Use `value` for text or `delegate: true` where the question is optional. After a successful clarification, read the new version before authorizing work.

**Automatic or manual authorization**

POST to `/conversations/{id}/lifecycle` after the current requirements are ready. Select a qualified Architect Model from `/models` whose `architect_eligible` is true.

```json
{
  "request_id": "40d587ca-54e1-4f4c-a104-3053dc898ada",
  "requirement_version": 2,
  "architect_model_id": "2bedfbd0-b9c3-43ac-bdf8-f48051787dc7",
  "mode": "automatic",
  "execute": true,
  "knowledge": "reuse",
  "retain_knowledge": false,
  "max_agents": 3,
  "max_run_seconds": 300
}
```

For manual approval, use `mode: "manual"` and `execute: false`. Once the lifecycle is `AWAITING_APPROVAL`, send `{"proposal_id":"<preview.id>","execute":false}` to the lifecycle's `/approve` path. Once it is `TEAM_READY`, POST to `/execute`. Approving and starting together is supported through `execute: true` with the execution grant. Authorized external research still has to pass RKSA and a blocked lifecycle cannot proceed just by polling or retrying.

**Cancellation and recovery**

Cancel using the Assistant Turn ID or the lifecycle cancel endpoint. The latter acknowledges a cancellation request; poll the same lifecycle for its terminal state. For a failed Team Run or resumable design, POST a new `request_id` to `/retry`. Set `continue_research: true` only for an eligible previously authorized research job. Retry a failed or cancelled Assistant reply by sending its original text, attachment IDs and transfer options with `retry_of_assistant_id` and a new request ID. If a retry call's transport fails, resend that same retry UUID with the same scope.

## Streaming contract

Use SSE with a bearer-capable client such as cURL or the JavaScript example. Built-in browser EventSource does not support setting arbitrary Authorization headers. The API never asks you to add a key to the URL.

```bash
curl --no-buffer --fail-with-body -H "Authorization: Bearer $AGENTTREE_API_KEY" \
  -H "Last-Event-ID: 0" "$URL/conversations/$CONVERSATION/stream"
```

Each frame carries a numeric SSE `id`, an `event` name, and JSON containing `version: 1`, `id`, `kind`, `created_at`, and structured `data`. IDs are ordered by journal ingestion in a room and may have gaps. Keep the last processed ID, deduplicate against IDs already applied, and reconnect with `Last-Event-ID`. The same ID works with paged `/events?after=…`. Start at zero or use a cursor issued for that conversation. Both transports reject values outside the database's integer range. Connections close periodically, and disconnecting the client leaves durable work running. Preview events are actual published Assistant preview snapshots capped at 4,096 characters. They are provisional and optional. Poll `/final` for the delivered answer. The stream includes approved public milestones, including clarification, readiness, authorization, research, validation, execution activity, reviews, final answer availability, cancellation and failure. Internal diagnostic payloads and private reasoning are excluded.

## Errors and limits

Errors use `{"error":{"code":"…","message":"…","request_id":"…"}}`. Record the returned request ID for support. The same identifier is in `X-Request-ID`. Typical responses include 401 for missing/revoked credentials, 403 for scope or policy, 404 for resources outside ownership, 409 for stale state or a pending final result, 413 for size, 415 for media type, 422 for invalid payload, and 429 for throttling. For `rate_limited`, retry after the `Retry-After` delay. For `operation_limit`, wait for existing work to finish. For `stream_limit`, close an existing connection before reconnecting. Inspect the original operation before generating a new submission ID.

The existing Governor applies Model limits, timeouts, queueing and approved retries. v3 ingress uses process-local request and SSE limits, plus durable admission checks across conversation work owned by the same user. File storage checks and extraction bounds use the existing Studio pipeline. API metadata links a lifecycle Run to its originating token; there is no cross-process provider billing ledger or claim of exactly-once Provider calls.
