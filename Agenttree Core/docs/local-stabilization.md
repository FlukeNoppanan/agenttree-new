# Local stabilization contracts

The external-call pool separates logical execution cancellation from physical
adapter completion. Provider generation (including blocking stream reads), Tool
invocation, and Tool reconciliation use bounded daemon calls. A background
ExecutionRuntime admits at most twice its worker count in physical calls; the
synchronous SDK fallback admits 32. Cancellation frees the orchestration worker,
but a physical call keeps its slot until it actually exits. Further calls fail
explicitly at capacity instead of spawning unbounded threads. Inspect
`runtime.external_calls.outstanding` to see physical work that remains outstanding.

`shutdown(wait=True, timeout=5.0)` requests cancellation and bounds worker joins.
Use `timeout=None` only when an indefinite join is intentional. This does not kill
arbitrary Python functions, cancel remote billing, or guarantee that a remote
write did not happen. Custom synchronous strategies outside provider/Tool adapters
still need their own cancellation and timeout contracts.

Tool waiter timeouts and HTTP/MCP transport failures with an unknown outcome are
reported as uncertain. They quarantine that Tool in the current session. A durable
journal records UNCERTAIN rather than committing a timeout as a reusable Tool
result; the host receives ExecutionRecoveryBlocked. Recovery continues to reject
unknown/non-idempotent outcomes unless the existing reconciliation contract can
establish the outcome. Late success is not silently committed or retried.

Agent metadata may carry `tool_policy`: `enabled` (bool), `max_calls` and
`max_rounds` (positive integers), and `timeout_seconds` (positive finite number).
Per-agent limits can reduce the global AgentTreeConfig limits; they cannot enlarge
them. Calls are counted across the execution, rounds/time cover each decision
loop, including provider waits. Explicit disabled policies suppress Tool
definitions and reject attempted invocations.

Fingerprint schema 2 includes triage configuration, per-agent Tool policy, and
nested Studio dispatch strategies. Equivalent reconstructed Trees must hash alike.
Old active checkpoints with the earlier fingerprint fail closed; do not bypass
the mismatch or automatically rewrite their identity.

Regression coverage: `tests/test_local_stabilization.py` and the existing execution,
operation journal, provider, Tool, streaming, and real local MCP transport suites.
