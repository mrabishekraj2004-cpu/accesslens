# AccessLens — Data Design

**Status:** Migrations `0001`–`0006`, repeat seeding, authenticated workspace RLS, and the generation-recovery drill passed on [code commit 47963fd](https://github.com/mrabishekraj2004-cpu/accesslens/commit/47963fd0b102cc251bb9a95a164972cf4130c10a) in [workflow 46062968619](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46062968619).  
**System of record:** PostgreSQL.  
**Evaluation date:** `2027-02-01`, fixed in the corpus manifest and never read from the system clock.

## Data model overview

The database stores the fictional corpus, explicit version-level grants, retrieval material, prepared demo responses, and evaluation metadata. Content-bearing tables are protected by the RLS policy described in [system-architecture.md](system-architecture.md). Public API code cannot use a broad unfiltered content read.

| Relation | Primary key and important fields | Change rules / constraints |
|---|---|---|
| `demo_profiles` | `profile_id` (stable text ID), display name, fictional role, active flag, catalog revision | Fixed seeded identities only. No password, email, external subject, or visitor account field. Public API exposes only allowlisted display data. |
| `groups` | `group_id`, display label | Seeded group catalog. The public API does not return ACL membership details. |
| `profile_groups` | (`profile_id`, `group_id`) | Foreign keys to profile/group. Membership changes are maintainer-only and increment the access/security epoch. |
| `documents` | `document_id` (stable logical ID), document type, lineage status | One row per logical document, e.g. `DOC-SALES`. Title and source content belong to a version so an edit can preserve historical identity. |
| `document_versions` | `version_id` (opaque UUID), `document_id`, `version_label`, title, normalized source text, SHA-256, synthetic-origin marker, maintainer review marker, provenance date/source marker, parser/chunker revisions | Unique (`document_id`, `version_label`); payload is immutable after publication. `normalized_text` is nullable only for a tombstoned version after the safe replacement generation is active and the purge procedure removes its content. Content edits create a new row. A published payload requires a hash, `synthetic=true`, maintainer review, provenance, and a separate valid lifecycle row. |
| `version_lifecycle` | `version_id`, effective start/end, publication/deletion timestamps | State is separate from immutable payload. `effective_start` and `published_at` are write-once; `effective_end` may move once from NULL to a successor's start date; `deleted_at` may move once from NULL to a tombstone. Every lifecycle change is atomic with epoch/generation invalidation. Date intervals may not overlap for one document. |
| `access_grants` | `grant_id`, exact `version_id`, subject type (`profile` or `group`), subject ID, created/revoked timestamps, actor/event ID | Unique (`version_id`, subject type, subject ID). Only explicit active allow-grants exist; absence means deny. No implicit inheritance to a later version. Revocation is recorded and changes the access epoch. |
| `passages` | `passage_id` (deterministic UUID from generation, version, parser/chunker revision, ordinal), `generation_id`, `version_id`, ordinal, normalized text, character offsets, token count, passage hash, `tsvector`, `vector(1536)`, embedding model ID | Unique (`generation_id`, `version_id`, ordinal); FK to exact version and generation. Immutable per generation. Each passage inherits its version grant. GIN FTS and pgvector HNSW cosine indexes are created. |
| `search_state` | Singleton `required_generation`, `active_generation`, `security_epoch`, `state` (`ready`/`building`/`failed`), update timestamp, failure code | Updated atomically by maintainer/reindex worker. Public data-answer routes require ready state, active = required, and matching security epoch. No source text or prompt is stored here. |
| `index_generations` | `generation_id`, corpus/access epoch, corpus manifest hash, parser/chunker versions, embedding model ID, status, built timestamp | A generation is immutable after readiness. Only a fully built and verified generation can become active. Old generations are inaccessible to public queries and later purged. |
| `ingestion_batches` | `batch_id`, manifest hash, start/completion time, status, authoring provenance, error code | Maintainer-only. Repeating the same manifest/content is idempotent. Batch state does not contain imported text. |
| `ingestion_items` | (`batch_id`, item ID), document/version IDs, file hash, metadata hash, status, safe failure code | One item per file/version. No partial item is published. Same IDs with changed content/metadata fail; duplicate bytes under a new ID require maintainer review. |
| `prepared_samples` / `prepared_sample_citations` | Sample ID, profile ID, exact prompt, prepared answer claims, generation, exact citation tuple rows, corpus manifest hash, answer fixture hash, active flag | Synthetic, versioned fixture data. The parent RLS policy returns an answer only when every stored citation is currently accessible; child citations use the same version grant predicate. Every use rechecks under RLS. Not a live answer cache; response mode is `prepared_demo`. |
| `audit_events` | `event_id`, event type, actor category, affected doc/version IDs, before/after epoch, timestamp, outcome code | Append-only, maintainer-only and retained for 365 days. No prompt, passage, answer, or full document content. A non-content deletion tombstone is retained as long as needed to prevent ID reuse. |
| `evaluation_cases`, `evaluation_runs`, `evaluation_case_results` | Case set and test IDs, synthetic prompt, expected status/answer/evidence, forbidden evidence, run/config IDs, response class, observed citation IDs, counts, scores, elapsed time, provider usage, pricing date | Answer keys are private to the evaluation role and unavailable to `accesslens_runtime`. Retain run metadata and aggregate results for 12 months. Store numeric outcomes and flags by default; controlled review artifacts contain synthetic data only and are deleted within 30 days. |

## Keys and integrity rules

- Logical document IDs and version labels are human-readable fixture identifiers; `version_id` and `passage_id` are opaque references. Citation identity includes both exact version and exact passage.
- Grant subjects use a typed reference: a profile grant must reference a profile; a group grant must reference a group. The database rejects unknown subject types and orphan references.
- Grant resolution is the union of active explicit grants directly to the profile and grants to its seeded groups. No grant means no access. There is no deny/allow conflict precedence because the first release stores only positive grants; revoke the grant to remove access.
- Current-version selection is derived from published status and the requested date. The fixture default is `2027-02-01`; explicit historical questions carry a separately validated date. Do not store a mutable “current version” pointer that can disagree with the effective intervals.
- The active evaluation date is not `CURRENT_DATE` or a server clock. It is a versioned manifest field. For this fixture it is exactly `2027-02-01`.
- Publication rejects invalid or overlapping effective intervals and requires exactly one effective version for each current-question lineage. A version lacking complete ACL, content hash, provenance, or fully built index is not publishable/searchable.
- Passage offsets refer to normalized text and are checked against the source hash before citation creation. Passage IDs include the generation so a rebuild produces new exact citation identities. A parser/chunker change forces a rebuild.
- Embeddings are never mixed across model IDs or dimensions within one active generation. The initial no-key seed uses the deterministic 1,536-dimensional `accesslens-fixture-hash-v1` vector only to exercise local pgvector retrieval. A future verified live embedding may use `text-embedding-3-small`; it requires a new generation and evaluation. The fixture vector is not a semantic embedding or a retrieval-quality result.

## Mutable versus immutable data

**Immutable after publication:** a document version’s content, version label, effective start, provenance, content hash, and published passages. Corrections publish a new version. A citation to an older version remains tied to its original content hash.

**Mutable under maintainer control:** profile/group catalog, memberships, active grants, publication state, deletion tombstones, the required/active index generation pointer, ingestion state, prepared sample activation, and evaluation result metadata. Every security-relevant mutation increments an access/corpus epoch and writes a minimal audit event.

**Deleted content:** first mark the version deleted and increment the epoch in one transaction so RLS and previews deny immediately. The replacement generation excludes it; after activation, purge source text, passage text, vectors, prepared citations/answers that depend on it, and retired index rows. Keep only the non-content tombstone/audit metadata needed to prevent reuse and explain the generation change.

**Request telemetry:** retain request metadata for 30 days, then delete it; retain aggregate metrics without request/profile IDs for 12 months. Never persist raw visitor questions, retrieved passages, contexts, or answers in operational tables. A short-lived keyed IP hash may exist only for rate limiting and expires after the rate window.

## Index and citation records

`passages` hold both the PostgreSQL full-text vector and pgvector embedding. The first release uses GIN for FTS and HNSW for cosine candidate ranking. RLS filters every row in both branches; strict iterative HNSW scanning is enabled for RLS-filtered candidates. Integration evaluation must compare filtered recall with exact ranking before the HNSW target is accepted.

Live answers and their citations are not persisted as reusable response records. A live citation is a response object containing `version_id`, `passage_id`, character offsets, passage/content hash, and query date mode. A citation is a reference, not a bearer token. `prepared_samples` have explicit stored citation references, each reauthorized at use time. Evaluation results record citation IDs, not copied source text.

### Authenticated workspace index (migration `0006`)

| Relation | Key fields | Invariant |
|---|---|---|
| `workspace_search_state` | `workspace_id` PK, `required_generation`, `active_generation`, `state`, safe `failure_code`, attempt/success/update timestamps | One state row per workspace. `ready` requires matching required and active generations; `failed` carries only the allowlisted code `refresh_failed`. No source text or prompt is stored. |
| `workspace_search_entries` | (`workspace_id`, `generation`, `passage_id`) PK, exact `version_id`, `tsvector` | Contains lexical index values and canonical IDs only. RLS restricts reads to the transaction's workspace when its active generation is ready and `can_read_workspace_version` grants the exact version. Search joins to canonical passage text only after RLS. |

Publication/effective interval changes and grant insertion/revocation invalidate the relevant workspace row within the mutation transaction. A successful rebuild verifies entry count and activates the required generation atomically. On rebuild failure the transaction rolls back; a separate safe update records failure and a content-free audit event. A stale or failed generation blocks answers even though canonical RLS independently denies revoked/deleted material. Admin status and retry functions require admin membership; the browser has no direct table access. The authenticated workspace index is currently PostgreSQL full-text only; it does not contain workspace vector embeddings.

## Seed and reproducibility contract

The release seed package contains a JSON manifest plus UTF-8 Markdown/plain-text fixtures and verified embedding sidecars for the chosen embedding model. Every source file must appear in the reviewed manifest with `synthetic=true`, a content hash, and maintainer approval; unlisted files are rejected. A secret/PII pattern scanner can flag likely credentials, email addresses, phone numbers, or identity numbers for rejection, but is only defense in depth and cannot prove that a document is fictional. No public upload path exists. A deterministic import computes file/metadata hashes and passage IDs from the pinned parser/chunker revision. Exact repeats are no-ops. Same version ID with changed bytes or metadata fails. Duplicate bytes under a different ID are held for maintainer review, not published automatically.

Validate the entire batch in staging, then publish it as one generation. A parse, metadata, ACL, vector, or integrity failure leaves the previous generation disabled if a security-sensitive change was already committed; a first seed that fails remains unpublished. The maintainer receives a safe failure code and item ID. The public API never receives ingestion content or error details.
