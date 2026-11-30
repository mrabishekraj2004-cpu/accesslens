# PostgreSQL and browser verification

## Hosted verification snapshot

GitHub Actions [run 46356904737](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737) passed on PR [#3](https://github.com/mrabishekraj2004-cpu/accesslens/pull/3), with feature head [`54998e9`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/54998e9064dd92525741e906fb817fa98e9e66e3) and tested merge commit [`0c19f27`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/0c19f271c234d76efbaa8b975c1b08ea72dd9272). The new 20,000-row benchmark and its data hash are recorded in [the scale report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348443946).

- PostgreSQL **15.14**, pgvector **0.8.0**. Migrations `0001`–`0007` and repeatable fictional seeding passed.
- PostgreSQL-backed Playwright journeys: **2 passed in 14.61 seconds**. They cover profile-specific answers, exact citations, direct-ID denial, authenticated policy publishing, historical reads, revocation, workspace isolation, desktop/mobile layout, and profile-switch isolation.
- Backend and database suite: **61 passed, 1 warning, 0 skipped**. The job used the `accesslens_runtime` and `accesslens_migrator` roles; its RLS tests were not mocked.
- Ruff and mypy passed; frontend tests: **22 passed**; typecheck and production build passed; `npm audit` found **0 vulnerabilities** and `uv audit` found no known vulnerabilities.
- Shared PostgreSQL rate limiting passed its multi-instance integration test.

## Retrieval and recovery measurements

The commit-scoped B0 report used the fixed synthetic date **2027-02-01** and dataset `accesslens-eval-v1.0` (SHA-256 `24dd31c3a3438ef6a32ae295fa8acbd4c5e0fffbf20dcdd13e8c9b941d2bbeef`). Across six fictional cases, the PostgreSQL runtime-role path measured **1.0000 gold-citation recall@5**, **1.0000 retrieval status/abstention classification accuracy**, **zero forbidden-version candidates**, and **17.338 ms p95**. This is a small CI sample; it does not measure model answer quality, semantic faithfulness, production latency, or large-corpus behavior. [B0 report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15349070239).

The small-corpus HNSW comparison measured **1.0000 mean and minimum filtered recall@20** across 12 profile/prompt comparisons, with `ef_search=100` and strict iterative scans. It used deterministic fixture-hash vectors over the small fictional corpus; it measures index recall, not semantic retrieval quality. [HNSW report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348129658).

The recovery drill revoked a grant, injected a test-only index-write failure, confirmed answers stayed paused, and verified that a safe retry did not restore the revoked citation. The measured pause window was **22.999 ms** from the first stale-state check through successful retry activation. This is CI test-driver time, not production downtime or an availability SLO. [Recovery report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348836190).

The scale run used 20,000 rows, seeded random 64-dimensional vectors (seed `20261130`), 30 queries across three profiles (90 exact/HNSW comparisons at top-20), and a temporary RLS filter with a requested 5% per-profile inclusion rate. The fixture hash was `29221689b7643d18fc7bf33c4c6c19652add4e3098f17ed7d9956169ee4a07dc`; PostgreSQL was 15.14 and pgvector 0.8.0. The runtime role was `accesslens_runtime`. Mean recall@20 at `ef_search=100/200/400` was **0.8417 / 0.9067 / 0.9567**; minimum recall was **0.65 / 0.80 / 0.85**. HNSW p95 latency was **8.861 / 9.106 / 9.229 ms**, while exact sequential-search p95 was **32.516 ms**. This temporary profile-label policy and random-vector workload measure filtered index behavior only; they are not semantic retrieval quality or proof of the canonical grant policies. [Scale report artifact](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348443946) · [reproducible benchmark specification](retrieval-scale-benchmark.md).

## Remaining verification limits

- The opt-in live-provider step was **skipped**. No live model quality, citation support, abstention, provider latency, or cost result has been measured. The workflow now supports evaluation after actual PostgreSQL retrieval and enforces a preflight spending ceiling; the separate synthetic conflict evaluation uses labeled evidence rather than a conflicting pair retrieved from the database.
- The OIDC flow is covered with a test identity and session harness. It has not been connected to a real issuer in a hosted deployment.
- The Vercel site remains a static fictional-data preview. No AccessLens production API or PostgreSQL service is connected.
- HNSW and B0 corpora use synthetic vectors and labels. Realistic embedding evaluations and semantic claim-support review remain necessary before making production quality claims.
- A permanent [90-second captioned walkthrough](media/accesslens-walkthrough.mp4) is built from the browser recordings in run 46309780568. It shows synthetic documents and test identities, not a live public deployment.
- The raw [browser recordings](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46309780568/artifacts/15329751097) and [screenshots](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348638438) remain temporary GitHub artifacts and expire on **February 27, 2027**.

Evidence artifacts: [browser screenshots](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348638438) · [four short walkthrough captures](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46309780568/artifacts/15329751097) · [no-provider evaluation manifest](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348409064).

See the [production deployment checklist](production-deployment.md) for the database, OIDC, hosting, and model-provider configuration still needed.
