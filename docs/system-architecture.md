# AccessLens — System Architecture

**Status:** PostgreSQL/RLS, browser, workspace, and migration `0006` search-generation/recovery checks passed on [workflow 46062968619](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46062968619), code commit [`47963fd`](https://github.com/mrabishekraj2004-cpu/accesslens/commit/47963fd0b102cc251bb9a95a164972cf4130c10a). Live provider verification and deployment remain open.  
**Corpus date:** The fixed synthetic evaluation date is **2027-02-01**. It is a fixture value, never the server clock.  
**Scope:** This document chooses components and request boundaries. It creates no application, database, account, hosting, or paid resource.

**Implementation status:** FastAPI routes, typed models, migrations `0001`–`0006`, PostgreSQL repositories, the public-demo RLS boundary, workspace sign-in/membership, policy lifecycle, history, revocation, browser tests, and optional live-provider adapter are implemented. Workflow `46062968619` verifies PostgreSQL migration and repeat seed, restricted-role RLS, public and authenticated journeys, admin-visible index readiness, and injected-failure recovery. Locally the database-only suite still skips without PostgreSQL; CI ran these checks without skips. Genuine live-provider calls remain disabled.

**Runtime alignment:** The selected and verified runtime is Python 3.12.14. The backend package and type/lint targets are pinned to Python 3.12 for this project; Step 8 must preserve that runtime unless a later tested migration changes it.

## Design baseline and Step 1/2 reconciliation

Design baseline: this document records the architecture decisions behind the current system. The earlier planning set (requirements register, access policy, threat checklist, and evaluation specification) was removed during documentation cleanup. Current implementation and database/browser evidence are summarized in [the verification report](postgres-browser-verification.md).

One wording change is intentional: Step 1’s journey asks about “2027 field travel meal allowance,” while Step 2 makes the common prompt “What is the 2027 travel meal allowance?” and then applies Theo’s scoped beta-rollout exception. This architecture uses Step 2’s exact prompt and fixture behavior. Step 1 also said to establish the cost baseline in Step 2; Step 2 resolves that as **not measured until the first end-to-end `B0` run**, and this design preserves that status. It does not treat a visitor-selected profile as verified identity. The other notable tension is operational: revocation is effective on the next request, while Step 2 also requires requests to fail closed until an index refresh is confirmed. The chosen design immediately blocks data answers during a full index-generation change; this favors access safety over availability.

No other requirement conflict was found. The requirements intentionally leave model/provider, retrieval parameters, formats, and limits open; this step resolves them as architecture decisions.

## Chosen components

| Area | Choice | Why this fits the demo | Tradeoff |
|---|---|---|---|
| Frontend | React + TypeScript, built with Vite; static single-page app | Simple local iteration and static future deployment. React’s current setup guide documents Vite with a React TypeScript template. | No server rendering; the API must own every permission check and secret. |
| API | Python 3.12 + FastAPI, one stateless application | Typed request validation and one place to coordinate profile mapping, database context, retrieval, model calls, and response validation. | Python packaging and a separate frontend dev server; keep request work bounded and avoid holding database transactions during model calls. |
| Primary database | PostgreSQL with row-level security, built-in full-text search, and pgvector | One transactional source of truth for version state, grants, passage text, lexical search, and embeddings. | pgvector is an extension that must be available locally and in any future database environment. |
| Retrieval | PostgreSQL GIN full-text plus pgvector HNSW cosine candidates; reciprocal-rank fusion | Hybrid candidates stay inside PostgreSQL and are filtered by RLS before rows reach the application. | Approximate filtered recall must be measured against exact authorized ranking; disable HNSW if it misses the proposed recall target. |
| Live generation | Optional OpenAI Responses API using `gpt-6-luna`; embeddings use `text-embedding-3-small` | Provider calls stay behind the API; the selected generation model is a bounded-answer candidate, and the embedding model has an API endpoint suitable for storing vectors in PostgreSQL. | Requires a server-side key and sends the visitor question plus permitted synthetic evidence to the provider. Model availability, pricing, and response quality must be checked for each evaluation run. |
| No-key path | Curated, stored sample answers and citations, explicitly labeled **Prepared demo answer** | Visitors can switch profiles and complete the three journeys without a model key or provider call. | It answers only the curated sample questions; it is not live retrieval or model generation. Arbitrary free-text questions require the live path. |

Technology references checked for this draft: [React’s Vite setup](https://react.dev/learn/build-a-react-app-from-scratch), [Vite guide](https://vite.dev/guide/), [FastAPI tutorial](https://fastapi.tiangolo.com/tutorial/), [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), [PostgreSQL full-text search](https://www.postgresql.org/docs/current/textsearch.html), [pgvector](https://github.com/pgvector/pgvector), [OpenAI Responses API](https://developers.openai.com/api/reference/responses/overview), [OpenAI model catalog](https://developers.openai.com/api/docs/models), [OpenAI embeddings](https://developers.openai.com/api/docs/guides/embeddings), and [OpenAI API-key guidance](https://developers.openai.com/api/docs/guides/api-keys). These references establish product capabilities, not achieved AccessLens performance.

## Components and trust boundaries

```mermaid
flowchart TD
  Browser["React + Vite visitor app"] -->|"JSON over HTTPS"| API["FastAPI public API"]
  API -->|"transaction-scoped profile context"| DB["PostgreSQL: RLS, FTS, pgvector"]
  Seed["Maintainer seed and reindex CLI"] -->|"private write role"| DB
  API -.->|"optional live calls; server key only"| Model["OpenAI Responses and embeddings"]
```

The browser is untrusted. On the public demo, its selected profile is a fictional scenario, not authentication. In the separate workspace, its session cookie identifies a server-resolved account; the API loads current membership and role from PostgreSQL on each protected request. It never connects directly to PostgreSQL or the model provider. Public demo content routes are read-only. Authenticated workspace admin routes can publish policies, change grants, inspect audit/index state, and retry an index build; database functions and RLS enforce those operations. Public seed-corpus ingestion remains on the private maintainer path.

### Local topology

Run the Vite app, FastAPI service, PostgreSQL with pgvector, and the private seed command on a developer machine. Configure an OIDC test provider only for the separate authenticated workspace. The browser calls the local API; the API calls an optional model provider only when live mode and a server-side key are configured. Without a key, public prepared answers and authenticated authorized excerpts support no-key review. Provider credentials stay server-side and never enter Vite variables.

### Future deployment topology

```mermaid
flowchart TD
  Visitor["Browser"] --> CDN["Static asset CDN"]
  CDN --> API["HTTPS ingress and FastAPI instances"]
  API --> DB["Private PostgreSQL with RLS, FTS, pgvector"]
  Worker["Private maintainer/reindex worker"] --> DB
  API -.->|"optional outbound HTTPS"| Provider["OpenAI API"]
```

This is a logical topology, not a deployment choice or a provisioned environment. In a future deployment, the database accepts connections only from API/worker networks; the worker has the write role and the API has a read-only corpus role. TLS, backups, secret management, monitoring, and recovery need deployment-specific decisions. No cloud vendor or hosting plan is selected here.

## Authoritative permission boundary

PostgreSQL row-level security (RLS) is the **authoritative enforcement boundary** for document-version and passage reads. A single database predicate, `can_read_version(profile_id, version_id, as_of_date)`, checks an allowlisted profile, explicit active profile/group grants, nondeleted published content, the requested effective interval, and a ready index generation. A superseded version remains published for an explicit historical date while it is nondeleted and still granted; the default date `2027-02-01` resolves only the unique version effective on that date. RLS applies that predicate to versions, chunks, prepared answers, and citation source rows. Retrieval, previews, document views, and stored samples all query those protected rows; there is no unrestricted content repository in the API.

For each request, FastAPI resolves the supplied profile ID against the fixed profile catalog, validates the requested date, opens a transaction, and sets transaction-local values for profile, as-of date, and required index generation. `SET LOCAL` prevents profile context from leaking through a pooled connection. The API database role is neither table owner nor superuser and has no `BYPASSRLS`; schema migration uses a separate offline owner role. RLS is forced on content tables. Grant and membership tables are readable only to the API/worker database roles and are never exposed as API results.

Application-level checks remain defense in depth: a central access service rejects unknown profiles, does not accept client-supplied groups, verifies every returned passage before model context, and rechecks every claim citation immediately before sending an answer. These checks call the same RLS-backed predicate, rather than implementing a second permission policy. A request whose policy context cannot be set or verified fails closed.

| Option | Benefits | Risks for AccessLens | Decision |
|---|---|---|---|
| Application-only filtering | Easy to read and mock; explicit control in retrieval code. | One omitted filter on search, preview, prepared samples, or a future endpoint can expose rows. | Not authoritative. Keep application checks as defense in depth. |
| Database RLS | Every content query is filtered at the data boundary; accidental unfiltered SQL still cannot read blocked rows. PostgreSQL defaults to deny when RLS is enabled without a policy, while table owners and privileged roles need special care. | Requires transaction-local profile context, policy tests, a non-owner service role, and careful connection-pool reset. A visitor-selected profile is still forgeable and is not real authentication. | Chosen as the authoritative simulated policy boundary for the fictional corpus. |

RLS protects this demo’s simulated access rules against missed application filters. It does not turn a publicly selectable profile into an authenticated identity, and it does not make the demo suitable for sensitive content.

## Performance, limits, and failure behavior

The first release uses these request limits: 2,000 Unicode code points per question, at most five final passages and 3,000 evidence tokens, eight seconds total request deadline, and a 4.5-second live-generation timeout. It returns no streaming or partial model output. The requested Step 2 p95 target remains a proposal; these limits do not claim it has been met.

The database stores the full normalized synthetic text and chunks so previews do not call the model. The public demo's no-key mode serves only prepared samples. In the authenticated workspace, no-key questions can return one authorized passage verbatim as `retrieved_excerpt`, or a generic `retrieval_only` abstention when no accessible passage matches; neither path calls or implies a model. Configured live mode returns a safe unavailable response if the provider times out, refuses, returns invalid structure, or yields citations outside the allowed evidence set. No failure path falls back to model knowledge or stale content.

## Reproducible evaluation runner

The planned runner is a Python CLI that seeds a clean local PostgreSQL test database from the content-addressed `northstar-corpus-v1.0` manifest, calls the same public API contracts used by the SPA, and executes every `AT-*` case listed in the requirements matrix. It does not bypass the API/RLS path for user-facing assertions. A separate maintainer-only inspection step verifies the model evidence trace for `AT-ACL-02` without putting passage text in operational logs.

Freeze `accesslens-eval-v1.0`, corpus/parser/chunker hashes, the `2027-02-01` fixture date, `top_k=5`, lexical/vector pool size 20, RRF constant 60, similarity/lexical gate, prompt revision, generation model, embedding model, and provider settings. `AT-J1`–`AT-J3`, profile switching, permission, citation, revocation, and no-key prepared mode run without provider credentials. Live retrieval/faithfulness/latency/cost cases are tagged and require the live API configuration; they cannot be silently replaced by prepared outputs.

`B0` is the first complete live run on the frozen case set **before tuning**; until then baseline values remain “not measured.” The reference measurement environment is one documented local machine with 4 vCPU, 8 GiB RAM, SSD, PostgreSQL and API on the same host, one worker, warmed service, and primary concurrency of one. Warm-up requests are recorded separately; collect at least 100 measured request samples, report p50/p95 overall and by answer/abstention/error class, and report concurrency-four load results separately. Record host/runtime/database versions, network/provider region if available, model and embedding IDs, token usage, timestamps, retrieval config, and every case numerator/denominator. These are measurement conditions, not results.

The cost reporter records provider-reported generation and query-embedding usage plus the embedding usage attributed to seed/reindex for that run, applies the pricing snapshot/date recorded with the run, and divides by successfully answered live questions. It also reports generation, query embedding, corpus seeding/reindex, infrastructure, and prepared-demo use separately. No estimated or unrun number is presented as measured. The evaluation case manifest contains only synthetic prompts and expected outcomes; operational request logs remain prompt-free.

## Verification coverage

The PostgreSQL-backed run covers public-profile answer differences, exact citations and direct-ID denial, workspace isolation, historical version access, next-request revocation, audit identity, and stale-index recovery. See [the PostgreSQL and browser verification report](postgres-browser-verification.md) for commit-specific evidence and limits.

## Frontend constraints

The implemented route and response contracts are defined in the [public API](../backend/accesslens/api.py) and [workspace API](../backend/accesslens/workspace_api.py). The UI should present the fictional profile switcher; prepared sample-question path versus optional live free-text path and their distinct labels; a provider disclosure before live submission; exact-version citations and a read-only preview; historical, conflict, insufficient-evidence, index-rebuilding, provider-unavailable, timeout, stale-citation, and generic unavailable states; request-size and wait limits; and a clear switch-to-new-context behavior. It must omit visitor uploads, admin controls, persistent conversation history, hidden-document counts/placeholders, and partial streaming. The profile selector and demo banner must not imply verified identity or real-data protection. No visual layout or interaction design is selected by this architecture step.

## Residual risks

- Semantic support cannot be proven solely by checking that a model-selected citation ID is in the retrieved set. Claim-level evaluation remains necessary; unsupported live answers remain a risk.
- The live path sends visitor questions and permitted synthetic passages to the configured provider. A UI disclosure and fictional-content reminder are required in Step 4; do not invite real personal or confidential input.
- A full index-generation gate can interrupt answers after any publication, grant change, or deletion. This is deliberate for the small demo; a future per-version readiness design must preserve the same fail-closed behavior.
- The public selector lets anyone choose Lena, Theo, or Amina. The demo illustrates access-dependent outputs but provides no confidentiality between visitors.
