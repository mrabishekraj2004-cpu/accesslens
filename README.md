# AccessLens

AccessLens is a permission-aware knowledge assistant for company policies. It answers from documents a user may read, keeps citations tied to exact versions, and rechecks access when permissions change.

**Live demo:** [Open AccessLens on Vercel](https://accesslens-kappa.vercel.app/)  
**Repository:** [mrabishekraj2004-cpu/accesslens](https://github.com/mrabishekraj2004-cpu/accesslens)  
**Passing PostgreSQL and browser CI:** [Run 46356904737](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737) on [PR #3](https://github.com/mrabishekraj2004-cpu/accesslens/pull/3) · feature head [`54998e9`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/54998e9064dd92525741e906fb817fa98e9e66e3) · tested merge commit [`0c19f27`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/0c19f271c234d76efbaa8b975c1b08ea72dd9272)

**90-second walkthrough:** [Watch the captioned PostgreSQL-backed browser walkthrough](docs/media/accesslens-walkthrough.mp4) · [open its cover image](docs/media/accesslens-walkthrough-cover.png). It shows fictional demo profiles, dated policy publication, current and historical citations, revocation, and the index-readiness pause. The capture uses the CI identity harness and synthetic documents; the public Vercel site is still a static preview.

[![Watch the 90-second AccessLens walkthrough](docs/media/accesslens-walkthrough-cover.png)](docs/media/accesslens-walkthrough.mp4)

**CI browser captures:** [Open the four source recordings](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46309780568/artifacts/15329751097) · [desktop and mobile screenshots from the measured run](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348638438). These raw artifacts are temporary and expire on **February 27, 2027**.

> **Demo boundary:** The Vercel site is a static, front-end-only preview with fictional data and prepared answers. It does not connect to the API, PostgreSQL, OIDC sign-in, or a live model. The separate authenticated workspace and database security paths are exercised in the linked CI workflow and can be run with operator-provided configuration.

## Key features

- **Permission-aware answers:** The fictional public demo lets visitors compare what Lena, Theo, and Amina can see. The selected persona is a scenario, not authentication.
- **Version-specific citations:** Answers point to an exact policy version and passage. Historical questions resolve against an explicit date; citation previews check current access.
- **Authenticated workspaces:** The FastAPI service supports OIDC authorization-code sign-in with PKCE, server-managed sessions, workspace invites, and server-derived admin/member roles.
- **Policy and access administration:** Workspace admins can draft and publish dated policy versions, grant or revoke access, and review an actor-and-time audit history. Members can read only versions granted to them.
- **Revocation and index recovery:** PostgreSQL row-level security is the content boundary. A permission or version change makes the search generation stale; answers pause until a safe rebuild is ready. Failed refreshes are visible and retryable to admins.
- **Search:** The fictional demo corpus has PostgreSQL full-text and pgvector indexes. The authenticated workspace currently uses PostgreSQL full-text search. Run 46356904737 measured B0 gold-citation recall@5 and answer/abstention classification at **1.0000 across six labeled cases**, with **zero forbidden-version candidates** and **17.338 ms p95** in a small CI workload. It also measured filtered HNSW recall@20 at **1.0000 mean and minimum across 12 comparisons** using deterministic fixture-hash vectors. The 20,000-row filtered HNSW stress run compared 90 query/profile cases. Mean recall@20 was **0.8417** at `ef_search=100`, **0.9067** at `200`, and **0.9567** at `400` (minimums **0.65**, **0.80**, and **0.85**); p95 HNSW latency was **8.861 ms**, **9.106 ms**, and **9.229 ms**, respectively, against **32.516 ms** exact-search p95. It uses seeded random 64-dimensional vectors and a temporary profile-label RLS policy; this is an index/filter stress result, not semantic retrieval quality or proof of the canonical grant policy. [Scale report](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348443946) · [workflow run](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737) · [B0 report](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15349070239) · [small HNSW report](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46356904737/artifacts/15348129658).
- **Abuse controls:** PostgreSQL mode shares IP-keyed rate limits across API workers using keyed digests and a database transaction. Local fixture mode uses a process-local limiter.
- **Prepared and live-answer paths stay distinct:** Prepared examples work without a model key. Two opt-in evaluations are available: one uses actual PostgreSQL retrieval before generation; the other isolates conflicting-policy behavior with labeled synthetic evidence. Both require a configured provider, rates, and a hard spending ceiling. No live quality or cost result is claimed until the workflow runs.

## Tech stack

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite |
| API | FastAPI, Python 3.12, Pydantic, asyncpg |
| Database | PostgreSQL 15+, row-level security, full-text search, pgvector 0.8+ |
| Authentication | OIDC authorization code with PKCE; opaque server-side sessions |
| Search | PostgreSQL GIN full-text indexes; pgvector/HNSW for the fictional corpus |
| Tests and CI | GitHub Actions, PostgreSQL + pgvector, pytest, Playwright, Vitest, Ruff, mypy |
| Deployment | Vercel static frontend preview; backend/database deployment is not connected to the live site |
| Optional provider | Server-side model adapter, disabled by default |

## System architecture

The public Vercel preview and the authenticated API are separate paths. The preview serves fixture data. In the authenticated path, FastAPI resolves the session and workspace membership, then queries PostgreSQL through the restricted runtime role and RLS policies. Maintainer migrations and reindexing use a separate privileged path. The optional model provider receives only authorized evidence and is disabled by default.

```mermaid
flowchart TD
  visitor["Public demo browser"] --> vercel["Vercel static fixture preview"]

  member["Authenticated workspace client"] -->|"HTTPS and session"| api["FastAPI"]
  oidc["OIDC identity provider"] -->|"Authorization code and PKCE"| api
  api -->|"Restricted runtime role, transaction context, RLS"| db[("PostgreSQL and pgvector")]
  maintainer["Maintainer CLI and reindex worker"] -->|"Private migration/write role"| db
  api -.->|"Optional; disabled by default"| model["Model provider"]
```

## Database ER diagrams

These diagrams show the core content and authenticated-workspace tables. Key annotations use **PK** for primary key, **FK** for foreign key, and **UK** for unique key. Supporting migration, ingestion, audit, index, and evaluation tables are noted below.

### Fictional demo corpus and citations

```mermaid
erDiagram
  DEMO_PROFILES {
    text profile_id PK
    text display_name
  }
  GROUPS {
    text group_id PK
    text display_label
  }
  PROFILE_GROUPS {
    text profile_id PK, FK
    text group_id PK, FK
  }
  DOCUMENTS {
    text document_id PK
    text document_type
  }
  DOCUMENT_VERSIONS {
    uuid version_id PK
    text document_id FK
    text version_label UK
    bytea content_sha256
  }
  VERSION_LIFECYCLE {
    uuid version_id PK, FK
    date effective_start
    date effective_end
    timestamptz deleted_at
  }
  ACCESS_GRANTS {
    uuid grant_id PK
    uuid version_id FK
    text profile_id FK
    text group_id FK
    timestamptz revoked_at
  }
  INDEX_GENERATIONS {
    uuid generation_id PK
    bigint security_epoch
    text status
  }
  PASSAGES {
    uuid passage_id PK
    uuid generation_id FK
    uuid version_id FK
    integer ordinal
    vector embedding
  }
  PREPARED_SAMPLES {
    uuid generation_id PK, FK
    text sample_id PK
    text profile_id PK, FK
    text answer_status
  }
  PREPARED_SAMPLE_CITATIONS {
    uuid generation_id PK, FK
    text sample_id PK, FK
    text profile_id PK, FK
    smallint ordinal PK
    uuid version_id FK
    uuid passage_id FK
  }

  DEMO_PROFILES ||--o{ PROFILE_GROUPS : belongs_to
  GROUPS ||--o{ PROFILE_GROUPS : includes
  DOCUMENTS ||--o{ DOCUMENT_VERSIONS : has_versions
  DOCUMENT_VERSIONS ||--|| VERSION_LIFECYCLE : lifecycle
  DOCUMENT_VERSIONS ||--o{ ACCESS_GRANTS : protected_by
  DEMO_PROFILES o|--o{ ACCESS_GRANTS : direct_grant
  GROUPS o|--o{ ACCESS_GRANTS : group_grant
  INDEX_GENERATIONS ||--o{ PASSAGES : indexes
  DOCUMENT_VERSIONS ||--o{ PASSAGES : split_into
  INDEX_GENERATIONS ||--o{ PREPARED_SAMPLES : activates
  DEMO_PROFILES ||--o{ PREPARED_SAMPLES : receives
  PREPARED_SAMPLES ||--o{ PREPARED_SAMPLE_CITATIONS : cites
  PASSAGES ||--o{ PREPARED_SAMPLE_CITATIONS : cited_passage
  DOCUMENT_VERSIONS ||--o{ PREPARED_SAMPLE_CITATIONS : cited_version
```

Prepared samples are keyed by generation, sample, and profile. A citation resolves to both an exact version and passage. Grant rows target either a profile or a group; absent or revoked grants deny access.

### Authenticated workspace

```mermaid
erDiagram
  WORKSPACE_USERS {
    uuid user_id PK
    text issuer
    text subject
    text email
  }
  WORKSPACES {
    uuid workspace_id PK
    text slug UK
    text name
  }
  WORKSPACE_MEMBERSHIPS {
    uuid workspace_id PK, FK
    uuid user_id PK, FK
    text role
    timestamptz revoked_at
  }
  WORKSPACE_INVITES {
    uuid invite_id PK
    uuid workspace_id FK
    uuid created_by FK
    bytea code_sha256 UK
  }
  AUTH_SESSIONS {
    bytea token_sha256 PK
    uuid user_id FK
    timestamptz expires_at
  }
  WORKSPACE_DOCUMENTS {
    uuid document_id PK
    uuid workspace_id FK
    uuid created_by FK
    text policy_key
  }
  WORKSPACE_VERSIONS {
    uuid version_id PK
    uuid document_id FK
    uuid created_by FK
    uuid published_by FK
    date effective_start
    text status
  }
  WORKSPACE_ACCESS_GRANTS {
    uuid grant_id PK
    uuid version_id FK
    uuid user_id FK
    uuid created_by FK
    uuid revoked_by FK
  }
  WORKSPACE_PASSAGES {
    uuid passage_id PK
    uuid version_id FK
    integer ordinal
  }
  WORKSPACE_SEARCH_STATE {
    uuid workspace_id PK, FK
    bigint required_generation
    bigint active_generation
    text state
  }
  WORKSPACE_SEARCH_ENTRIES {
    uuid workspace_id PK, FK
    bigint generation PK
    uuid passage_id PK, FK
    uuid version_id FK
  }
  WORKSPACE_AUDIT_EVENTS {
    uuid event_id PK
    uuid workspace_id FK
    uuid actor_user_id FK
    text event_type
    timestamptz occurred_at
  }

  WORKSPACE_USERS ||--o{ WORKSPACE_MEMBERSHIPS : joins
  WORKSPACES ||--o{ WORKSPACE_MEMBERSHIPS : has_members
  WORKSPACE_USERS ||--o{ AUTH_SESSIONS : signs_in
  WORKSPACES ||--o{ WORKSPACE_INVITES : issues
  WORKSPACE_USERS o|--o{ WORKSPACE_INVITES : creates
  WORKSPACES ||--o{ WORKSPACE_DOCUMENTS : owns
  WORKSPACE_USERS ||--o{ WORKSPACE_DOCUMENTS : creates
  WORKSPACE_DOCUMENTS ||--o{ WORKSPACE_VERSIONS : has_versions
  WORKSPACE_USERS ||--o{ WORKSPACE_VERSIONS : authors
  WORKSPACE_VERSIONS ||--o{ WORKSPACE_ACCESS_GRANTS : controls
  WORKSPACE_USERS ||--o{ WORKSPACE_ACCESS_GRANTS : receives
  WORKSPACE_VERSIONS ||--o{ WORKSPACE_PASSAGES : split_into
  WORKSPACES ||--|| WORKSPACE_SEARCH_STATE : tracks
  WORKSPACES ||--o{ WORKSPACE_SEARCH_ENTRIES : indexes
  WORKSPACE_VERSIONS ||--o{ WORKSPACE_SEARCH_ENTRIES : searchable_version
  WORKSPACE_PASSAGES ||--o{ WORKSPACE_SEARCH_ENTRIES : searchable_passage
  WORKSPACES ||--o{ WORKSPACE_AUDIT_EVENTS : records
  WORKSPACE_USERS o|--o{ WORKSPACE_AUDIT_EVENTS : acts
```

Additional database tables track immutable ingestion batches/items, migration checksums, public index generations and readiness, maintainer audit events, and synthetic evaluation cases/runs/results. The restricted runtime role cannot read evaluation answer keys or perform migrations.

## Verification and limits

The linked GitHub Actions run passed migrations through `0007`, repeated seeding, two PostgreSQL-backed browser journeys, restricted-role integration tests with no skips, recovery drill, backend and frontend checks, and dependency audits on PostgreSQL 15.14 with pgvector 0.8.0. The live-provider evaluation was intentionally skipped; the Vercel preview remains front-end-only. See the [verification handoff](docs/postgres-browser-verification.md), [deployment checklist](docs/production-deployment.md), and [architecture case study](docs/index-recovery-case-study.md) for evidence and remaining limits.

All company names, policies, profiles, and evaluation cases are fictional. The demo profile selector is not authentication. Do not put confidential or personal documents into this demonstration.

## Run locally

Run the frontend fixture preview:

```bash
npm ci
npm run dev:fixtures
```

Build the same static preview served by the Vercel project:

```bash
npm run build:frontend-preview
```

For PostgreSQL setup, backend configuration, and the authenticated workspace walkthrough, see [the architecture](docs/system-architecture.md), [the data design](docs/database-design.md), and [the authenticated workspace guide](docs/authenticated-workspace-guide.md).

## Project structure

- **src/** — React/Vite frontend, public demo, workspace flows, and typed API clients.
- **backend/** — FastAPI services, OIDC/session handling, PostgreSQL access, migrations, seed tools, and evaluation runner.
- **backend/migrations/** — Versioned schema, functions, indexes, grants, and RLS policies.
- **docs/** — Product, requirements, architecture, security, evaluation, and implementation handoffs.
- **.github/workflows/** — PostgreSQL and browser verification workflow.
