CREATE SCHEMA IF NOT EXISTS accesslens AUTHORIZATION accesslens_owner;
SET search_path TO accesslens, public;

CREATE TABLE schema_migrations (
    version text PRIMARY KEY,
    checksum_sha256 bytea NOT NULL CHECK (octet_length(checksum_sha256) = 32),
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE demo_profiles (
    profile_id text PRIMARY KEY CHECK (profile_id IN ('LENA', 'THEO', 'AMINA')),
    display_name text NOT NULL,
    fictional_role text NOT NULL,
    summary text NOT NULL,
    is_active boolean NOT NULL DEFAULT true,
    profile_catalog_revision text NOT NULL DEFAULT 'northstar-profiles-v1'
);

CREATE TABLE groups (
    group_id text PRIMARY KEY,
    display_label text NOT NULL
);

CREATE TABLE profile_groups (
    profile_id text NOT NULL REFERENCES demo_profiles(profile_id),
    group_id text NOT NULL REFERENCES groups(group_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (profile_id, group_id)
);

CREATE TABLE documents (
    document_id text PRIMARY KEY,
    document_type text NOT NULL,
    scope_tag text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE document_versions (
    version_id uuid PRIMARY KEY,
    document_id text NOT NULL REFERENCES documents(document_id),
    version_label text NOT NULL,
    title text NOT NULL,
    normalized_text text CHECK (normalized_text IS NULL OR length(normalized_text) > 0),
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    synthetic boolean NOT NULL CHECK (synthetic),
    maintainer_reviewed boolean NOT NULL CHECK (maintainer_reviewed),
    authored_at date NOT NULL,
    provenance_source text NOT NULL CHECK (length(provenance_source) > 0),
    parser_revision text NOT NULL,
    chunker_revision text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (document_id, version_label),
    UNIQUE (version_id, document_id)
);

CREATE TABLE version_lifecycle (
    version_id uuid PRIMARY KEY REFERENCES document_versions(version_id),
    effective_start date NOT NULL,
    effective_end date,
    published_at timestamptz,
    deleted_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (effective_end IS NULL OR effective_end > effective_start)
);

CREATE TABLE access_grants (
    grant_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id uuid NOT NULL REFERENCES document_versions(version_id),
    profile_id text REFERENCES demo_profiles(profile_id),
    group_id text REFERENCES groups(group_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz,
    actor_category text NOT NULL DEFAULT 'maintainer' CHECK (actor_category = 'maintainer'),
    CHECK ((profile_id IS NOT NULL)::int + (group_id IS NOT NULL)::int = 1),
    CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);
CREATE UNIQUE INDEX access_grants_live_profile_uq
    ON access_grants(version_id, profile_id) WHERE profile_id IS NOT NULL AND revoked_at IS NULL;
CREATE UNIQUE INDEX access_grants_live_group_uq
    ON access_grants(version_id, group_id) WHERE group_id IS NOT NULL AND revoked_at IS NULL;
CREATE INDEX access_grants_version_idx ON access_grants(version_id, revoked_at);

CREATE TABLE index_generations (
    generation_id uuid PRIMARY KEY,
    security_epoch bigint NOT NULL CHECK (security_epoch >= 0),
    manifest_sha256 bytea CHECK (manifest_sha256 IS NULL OR octet_length(manifest_sha256) = 32),
    parser_revision text NOT NULL,
    chunker_revision text NOT NULL,
    embedding_model_id text NOT NULL,
    status text NOT NULL CHECK (status IN ('building', 'ready', 'failed', 'retired')),
    expected_passages integer CHECK (expected_passages IS NULL OR expected_passages >= 0),
    built_passages integer CHECK (built_passages IS NULL OR built_passages >= 0),
    failure_code text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    built_at timestamptz,
    UNIQUE (generation_id, embedding_model_id)
);

CREATE TABLE search_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    required_generation uuid REFERENCES index_generations(generation_id),
    active_generation uuid REFERENCES index_generations(generation_id),
    security_epoch bigint NOT NULL DEFAULT 0 CHECK (security_epoch >= 0),
    state text NOT NULL DEFAULT 'building' CHECK (state IN ('ready', 'building', 'failed')),
    failure_code text,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (state <> 'ready' OR (required_generation IS NOT NULL AND active_generation = required_generation))
);

CREATE TABLE passages (
    passage_id uuid PRIMARY KEY,
    generation_id uuid NOT NULL REFERENCES index_generations(generation_id),
    version_id uuid NOT NULL REFERENCES document_versions(version_id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    normalized_text text NOT NULL CHECK (length(normalized_text) > 0),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    token_count integer NOT NULL CHECK (token_count > 0),
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    search_vector tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig, normalized_text)) STORED,
    embedding public.vector(1536) NOT NULL,
    embedding_model_id text NOT NULL,
    UNIQUE (generation_id, version_id, ordinal),
    UNIQUE (generation_id, passage_id, version_id),
    FOREIGN KEY (generation_id, embedding_model_id)
        REFERENCES index_generations(generation_id, embedding_model_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX passages_generation_version_idx ON passages(generation_id, version_id, ordinal);
CREATE INDEX passages_search_vector_gin_idx ON passages USING gin(search_vector);
CREATE INDEX passages_embedding_hnsw_idx ON passages USING hnsw (embedding public.vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE TABLE ingestion_batches (
    batch_id uuid PRIMARY KEY,
    manifest_sha256 bytea NOT NULL CHECK (octet_length(manifest_sha256) = 32),
    status text NOT NULL CHECK (status IN ('staged', 'published', 'failed')),
    provenance text NOT NULL,
    safe_error_code text,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz,
    UNIQUE (manifest_sha256)
);

CREATE TABLE ingestion_items (
    batch_id uuid NOT NULL REFERENCES ingestion_batches(batch_id),
    item_id text NOT NULL,
    document_id text REFERENCES documents(document_id),
    version_id uuid REFERENCES document_versions(version_id),
    file_sha256 bytea NOT NULL CHECK (octet_length(file_sha256) = 32),
    metadata_sha256 bytea NOT NULL CHECK (octet_length(metadata_sha256) = 32),
    status text NOT NULL CHECK (status IN ('staged', 'published', 'failed', 'review_required')),
    safe_error_code text,
    PRIMARY KEY (batch_id, item_id)
);

CREATE TABLE prepared_samples (
    generation_id uuid NOT NULL REFERENCES index_generations(generation_id),
    sample_id text NOT NULL,
    profile_id text NOT NULL REFERENCES demo_profiles(profile_id),
    prompt text NOT NULL CHECK (length(prompt) BETWEEN 1 AND 500),
    answer_status text NOT NULL CHECK (answer_status IN ('answer', 'insufficient_evidence', 'conflict')),
    answer_text text NOT NULL,
    claims jsonb NOT NULL CHECK (jsonb_typeof(claims) = 'array'),
    fixture_revision text NOT NULL,
    corpus_manifest_sha256 bytea NOT NULL CHECK (octet_length(corpus_manifest_sha256) = 32),
    answer_sha256 bytea NOT NULL CHECK (octet_length(answer_sha256) = 32),
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (generation_id, sample_id, profile_id)
);

CREATE TABLE prepared_sample_citations (
    generation_id uuid NOT NULL,
    sample_id text NOT NULL,
    profile_id text NOT NULL,
    ordinal smallint NOT NULL CHECK (ordinal >= 0),
    citation_id uuid NOT NULL UNIQUE,
    version_id uuid NOT NULL REFERENCES document_versions(version_id),
    passage_id uuid NOT NULL,
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    query_date_mode text NOT NULL CHECK (query_date_mode IN ('current', 'historical')),
    as_of date NOT NULL,
    PRIMARY KEY (generation_id, sample_id, profile_id, ordinal),
    FOREIGN KEY (generation_id, sample_id, profile_id)
        REFERENCES prepared_samples(generation_id, sample_id, profile_id) ON DELETE CASCADE,
    FOREIGN KEY (generation_id, passage_id, version_id)
        REFERENCES passages(generation_id, passage_id, version_id)
);

CREATE TABLE audit_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type text NOT NULL,
    actor_category text NOT NULL DEFAULT 'maintainer',
    affected_document_id text,
    affected_version_id uuid,
    affected_grant_id uuid,
    before_epoch bigint,
    after_epoch bigint,
    outcome_code text NOT NULL DEFAULT 'committed',
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE evaluation_cases (
    dataset_version text NOT NULL,
    case_id text NOT NULL,
    profile_id text NOT NULL REFERENCES demo_profiles(profile_id),
    question text NOT NULL,
    question_class text NOT NULL,
    expected_status text NOT NULL,
    expected_answer text,
    gold_version_ids uuid[] NOT NULL DEFAULT '{}',
    gold_passage_ids uuid[] NOT NULL DEFAULT '{}',
    forbidden_version_ids uuid[] NOT NULL DEFAULT '{}',
    expected_citation_ids uuid[] NOT NULL DEFAULT '{}',
    expected_as_of date NOT NULL DEFAULT DATE '2027-02-01',
    PRIMARY KEY (dataset_version, case_id)
);

CREATE TABLE evaluation_runs (
    run_id uuid PRIMARY KEY,
    dataset_version text NOT NULL,
    corpus_manifest_sha256 bytea NOT NULL CHECK (octet_length(corpus_manifest_sha256) = 32),
    config jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('running', 'complete', 'failed')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    completed_at timestamptz
);

CREATE TABLE evaluation_case_results (
    run_id uuid NOT NULL REFERENCES evaluation_runs(run_id),
    dataset_version text NOT NULL,
    case_id text NOT NULL,
    response_class text NOT NULL,
    observed_citation_ids uuid[] NOT NULL DEFAULT '{}',
    unauthorized_disclosures integer NOT NULL DEFAULT 0 CHECK (unauthorized_disclosures >= 0),
    faithfulness_numerator integer,
    faithfulness_denominator integer,
    elapsed_ms integer CHECK (elapsed_ms IS NULL OR elapsed_ms >= 0),
    input_tokens integer,
    output_tokens integer,
    variable_cost numeric(12, 6),
    pricing_date date,
    PRIMARY KEY (run_id, dataset_version, case_id),
    FOREIGN KEY (dataset_version, case_id)
        REFERENCES evaluation_cases(dataset_version, case_id)
);
