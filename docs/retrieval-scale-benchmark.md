# Filtered HNSW scale benchmark

The CI workflow now compares exact and HNSW top-k results over a larger synthetic workload. The existing small-corpus benchmark remains the check against the seeded AccessLens passages and the canonical `can_read_version` RLS policy. This scale workload is a separate index stress measurement.

## Workload

- **20,000 rows** in a transaction-scoped temporary table; the table is removed at commit or rollback.
- **64-dimensional normalized random vectors**, generated from seed `20261130`. These are not embeddings.
- Each row independently receives each demo profile label with probability **5%**. The requested selectivity and observed visible row counts are recorded.
- The table uses `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`. Its test policy filters `allowed_profiles` using the transaction-local `app.demo_profile_id` setting. The connection is verified to be `accesslens_runtime`.
- **30 queries** total: 10 per profile. Each query compares exact sequential top-20 results with HNSW at `ef_search=100`, `200`, and `400` (90 approximate comparisons). The HNSW plan is checked before timing.
- Other HNSW settings: `m=16`, `ef_construction=64`, and `iterative_scan=strict_order`.
- The report records the generated dataset hash, PostgreSQL/pgvector versions, per-query recall and latency, mean/minimum recall, and median/p95 latency for exact search and for each HNSW setting.

## What the result means

This workload checks HNSW behavior at higher cardinality and low authorization selectivity while RLS is active on the temporary benchmark table. It does **not** exercise AccessLens document grants, answer assembly, or canonical access policies. Random vectors do not measure semantic search quality. The existing real-table RLS and end-to-end CI tests remain the evidence for permission enforcement.

## Measured CI result

GitHub Actions [run 46356904737](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737) passed on PR [#3](https://github.com/mrabishekraj2004-cpu/accesslens/pull/3). The artifact is [accesslens-hnsw-scale-0c19f271c234d76efbaa8b975c1b08ea72dd9272](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348443946), generated for manifest commit `0c19f271c234d76efbaa8b975c1b08ea72dd9272`. Dataset SHA-256: `29221689b7643d18fc7bf33c4c6c19652add4e3098f17ed7d9956169ee4a07dc`. PostgreSQL was 15.14 and pgvector was 0.8.0.

| `ef_search` | Mean recall@20 | Minimum recall@20 | HNSW median | HNSW p95 |
|---:|---:|---:|---:|---:|
| 100 | 0.8417 | 0.65 | 6.778 ms | 8.861 ms |
| 200 | 0.9067 | 0.80 | 6.778 ms | 9.106 ms |
| 400 | 0.9567 | 0.85 | 5.820 ms | 9.229 ms |

Exact sequential search measured 23.766 ms median and 32.516 ms p95. These are measurements from one hosted CI workload, not a capacity claim or production latency estimate. Because the vectors are seeded random values and the temporary RLS policy filters profile labels rather than consulting AccessLens grants, the numbers do not establish semantic retrieval quality or canonical-policy enforcement. The workflow uploads a commit-scoped JSON artifact named `accesslens-hnsw-scale-<commit>` for each run.

## Reproduce locally

Use the disposable PostgreSQL test database and restricted runtime role created by the documented CI setup:

```bash
uv run --project backend python -m accesslens.measure_hnsw_scale \
  --rows 20000 \
  --queries-per-profile 10 \
  --selectivity 0.05 \
  --seed 20261130 \
  --output artifacts/accesslens-hnsw-scale.json
```

The runner reads `ACCESSLENS_TEST_RUNTIME_DSN` and refuses a connection that is not using `accesslens_runtime`.
