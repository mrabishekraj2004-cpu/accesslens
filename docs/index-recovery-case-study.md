# Architecture case study: permissions change while search is behind

## The decision

AccessLens treats the PostgreSQL grant/version tables as authoritative and the search generation as derived data. A committed publish, effective-date change, grant, or revocation increments that workspace's required generation in the same transaction. Search results from an old generation stop being eligible immediately. Workspace answers and index-dependent document lists return a content-free `INDEX_NOT_READY` response until an admin rebuilds and validates the required generation.

This deliberately accepts a short workspace-level availability interruption. It keeps the proof simple: a stale search candidate can never authorize a read or reach answer context. RLS still checks current workspace membership, exact version grants, publication state, and date. Direct exact-version previews use the canonical rows and current RLS rather than treating an index entry as permission; a revoked citation is therefore denied on its next request even before a rebuild finishes.

## Options considered

| Option | Availability | Security and operating cost |
|---|---|---|
| Keep serving the previous generation; recheck every candidate against current grants before fetching canonical content | Highest for unrelated documents | Requires every search, preview, answer, cache, and concurrency path to prove it shares the same authoritative snapshot. Any text-bearing cache or shortcut can turn a stale candidate into a leak. |
| Pause the whole workspace until a verified generation is ready (chosen) | A grant or publish change pauses that workspace's answers, including unrelated questions | One generation gate is easy to inspect; RLS remains the permission authority; rebuild activates atomically; failed builds remain unavailable and retryable. |
| Track readiness per document or grant epoch | Potentially isolates the pause to affected documents | Adds partitioned generations, more state transitions, and harder atomicity across replacement versions and broad grants. Worth revisiting at higher write volume. |

## Failure and recovery

The admin console shows the active and required generation plus a safe `ready`, `stale`, or `failed` state. A rebuild inserts entries for the required generation, verifies that the indexed passage count matches the canonical set, then atomically activates it and removes retired entries. If any statement fails, the build transaction rolls back; a separate transaction records `refresh_failed` and an audit event with no source text or SQL error details. An admin retries after the cause is cleared. Access changes are never undone to restore availability, and the old generation is never marked ready again.

## Measured availability impact

The PostgreSQL integration drill revokes a member grant, injects a database trigger failure into the new index build, verifies that questions remain paused, removes the test-only trigger, retries, and verifies the revoked citation remains unavailable. The commit-scoped report records the test-driver wall-time interval from the first stale-state check after revocation commits through successful retry activation.

- Source commit: [`fe0c93c4d1879c467daf4e38b46b96d3bf2e9422`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/fe0c93c4d1879c467daf4e38b46b96d3bf2e9422); the PR workflow tested merge commit `50018610aba42d3be9df86e2523041d3f5e2a772`.
- PostgreSQL version: **15.14** with pgvector **0.8.0**.
- Measured pause interval: **25.997 ms** in the hosted recovery drill on the commit above.
- Evidence: [passing workflow 46309111685](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46309111685) and its [recovery report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46309111685/artifacts/15329650156).

The measured interval starts at the first stale-state check after the revocation transaction committed and ends when the successful retry activated the required generation. It includes the injected failure and successful retry and uses CI test-driver wall time. It is not production request latency, true end-user outage time, a production availability SLO, or evidence about large-corpus rebuild duration. No numeric production SLO has been selected.

## When to revisit

Revisit the workspace-wide gate when production telemetry shows that a rebuild pause repeatedly violates an explicitly chosen availability budget, workspaces grow enough that full rebuild time is material, mutation frequency creates sustained unavailability, or lock/queue pressure appears. First test per-document readiness or dual-generation shadow builds. Keep the same non-negotiable rule: candidate IDs, cached data, and old citations must be rechecked against current grants and exact version status before any source text reaches a response.
