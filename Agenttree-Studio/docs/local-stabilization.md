# Local stabilization

This configuration targets one backend process on one local host. Public/Railway
deployment work is deferred. Start Studio through its normal application lifespan;
the OS lock is acquired before migration, bootstrap, and reconciliation. An
overlapping instance using the same runtime path fails before touching active Runs.
Do not point multiple runtime paths at one shared Studio database. Distributed
leases and PostgreSQL multi-instance recovery are outside this local contract.

The application singleton now uses Core's SQLiteExecutionStore. The default is
`data/runtime.sqlite3`, beside the default artifact directory. Override the path
with `AGENTTREE_STUDIO_RUNTIME_STORE`; keep it and the artifact directory stable
between restarts. Back up the Studio database, Core journal and artifact directory
together while the backend is stopped. The Core journal contains task/checkpoint
data and must receive the same access protection as the Studio database. There is
no Studio schema migration or reset introduced by this change.

At startup, active Runs with a Core record recover using their captured TreeVersion,
not the Tree's newest configuration. Completed Core results can be ingested after
a crash without replaying providers. Purely pending legacy Runs without a Core
record can be dispatched. Legacy running work without a journal fails visibly;
unknown side effects, changed fingerprints and live owners block recovery. This
does not promise automatic recovery of arbitrary unsafe writes. Recovery-blocked
Runs require explicit reconciliation through Core's existing host API.

Specialist settings map to Core's shared ToolSession, avoiding the legacy executor
that bypasses journaling/cancellation. Explicit `autonomous_tool_use=false` disables
Tools. Missing opt-in retains previously assigned-tool behavior for compatibility.
Call/round/time limits are enforced together with global Root limits (the stricter
limit wins). Root/Manager routing and structured decision repair keep their existing
contracts and regression suites.

Builder and Advanced Editor save both `expected_version_id` and
`expected_updated_at`. Studio performs an atomic conditional Tree-row update before
replacement; stale edits receive 409 and leave the current version unchanged. UI
keeps the unsaved document on failure. Preconditions remain optional for legacy SDK
callers; those callers must adopt both fields to gain conflict protection.

All terminal Studio paths append a durable terminal event in the status transaction,
including pre-Core cancellation and build failures. Ingestion deduplicates terminal
events from Core and the final trace. V2 SSE replays one terminal frame; REST remains
authoritative after connection loss. Requeued V2 submissions retain their requested
timeout in persisted metadata. Shutdown retains the closed Core singleton until
dispatch workers drain, preventing late workers from creating a new runtime.

Rate limiter buckets expire, with a 10,000-identity bound. When the bound is reached,
new identities are refused rather than evicting active abusive identities.

Validation uses disposable databases, synthetic accounts/keys/providers, and local
MCP fixtures. Live user providers/MCP, browser interaction, and the user's real DB
are separate acceptance checks; passing fixtures does not establish those results.
