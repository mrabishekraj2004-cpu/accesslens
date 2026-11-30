SET search_path TO accesslens, pg_catalog, public;

GRANT CREATE ON SCHEMA accesslens TO accesslens_policy_owner;

CREATE OR REPLACE FUNCTION accesslens.context_as_of()
RETURNS date
LANGUAGE plpgsql
STABLE
SET search_path = pg_catalog
AS $$
BEGIN
    RETURN NULLIF(current_setting('app.as_of', true), '')::date;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.can_read_version(
    p_profile_id text,
    p_version_id uuid,
    p_as_of date
)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    context_profile text;
    context_as_of date;
    context_generation uuid;
    context_epoch bigint;
BEGIN
    BEGIN
        context_profile := NULLIF(current_setting('app.demo_profile_id', true), '');
        context_as_of := accesslens.context_as_of();
        context_generation := NULLIF(current_setting('app.required_generation', true), '')::uuid;
        context_epoch := NULLIF(current_setting('app.security_epoch', true), '')::bigint;
    EXCEPTION WHEN OTHERS THEN
        RETURN false;
    END;

    IF p_profile_id IS NULL OR p_version_id IS NULL OR p_as_of IS NULL
       OR p_profile_id IS DISTINCT FROM context_profile
       OR p_as_of IS DISTINCT FROM context_as_of
       OR context_generation IS NULL OR context_epoch IS NULL THEN
        RETURN false;
    END IF;

    RETURN EXISTS (
        SELECT 1
        FROM accesslens.demo_profiles AS profile
        JOIN accesslens.version_lifecycle AS lifecycle
          ON lifecycle.version_id = p_version_id
        JOIN accesslens.search_state AS state
          ON state.singleton
        JOIN accesslens.index_generations AS active_generation
          ON active_generation.generation_id = state.required_generation
        WHERE profile.profile_id = p_profile_id
          AND profile.is_active
          AND lifecycle.published_at IS NOT NULL
          AND lifecycle.deleted_at IS NULL
          AND lifecycle.effective_start <= p_as_of
          AND (lifecycle.effective_end IS NULL OR p_as_of < lifecycle.effective_end)
          AND state.state = 'ready'
          AND state.required_generation = state.active_generation
          AND state.required_generation = context_generation
          AND state.security_epoch = context_epoch
          AND active_generation.status = 'ready'
          AND active_generation.security_epoch = context_epoch
          AND EXISTS (
              SELECT 1
              FROM accesslens.access_grants AS grant_row
              WHERE grant_row.version_id = p_version_id
                AND grant_row.revoked_at IS NULL
                AND (
                    grant_row.profile_id = p_profile_id
                    OR EXISTS (
                        SELECT 1
                        FROM accesslens.profile_groups AS membership
                        WHERE membership.profile_id = p_profile_id
                          AND membership.group_id = grant_row.group_id
                    )
                )
          )
    );
EXCEPTION WHEN OTHERS THEN
    RETURN false;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.can_read_prepared_sample(
    p_generation_id uuid,
    p_sample_id text,
    p_profile_id text
)
RETURNS boolean
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    context_profile text;
    context_generation uuid;
BEGIN
    BEGIN
        context_profile := NULLIF(current_setting('app.demo_profile_id', true), '');
        context_generation := NULLIF(current_setting('app.required_generation', true), '')::uuid;
    EXCEPTION WHEN OTHERS THEN
        RETURN false;
    END;

    IF p_profile_id IS DISTINCT FROM context_profile
       OR p_generation_id IS DISTINCT FROM context_generation THEN
        RETURN false;
    END IF;

    RETURN EXISTS (
        SELECT 1
        FROM accesslens.prepared_samples AS sample
        WHERE sample.generation_id = p_generation_id
          AND sample.sample_id = p_sample_id
          AND sample.profile_id = p_profile_id
          AND sample.active
          AND NOT EXISTS (
              SELECT 1
              FROM accesslens.prepared_sample_citations AS citation
              WHERE citation.generation_id = sample.generation_id
                AND citation.sample_id = sample.sample_id
                AND citation.profile_id = sample.profile_id
                AND NOT accesslens.can_read_version(
                    sample.profile_id, citation.version_id, citation.as_of
                )
          )
    );
EXCEPTION WHEN OTHERS THEN
    RETURN false;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.resolve_citation_access(
    p_profile_id text,
    p_version_id uuid,
    p_as_of date,
    p_date_mode text
)
RETURNS text
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    active_grant boolean;
    effective_on_date boolean;
BEGIN
    IF p_profile_id IS NULL OR p_version_id IS NULL OR p_as_of IS NULL
       OR p_date_mode NOT IN ('current', 'historical')
       OR p_profile_id IS DISTINCT FROM NULLIF(current_setting('app.demo_profile_id', true), '')
       OR p_as_of IS DISTINCT FROM accesslens.context_as_of() THEN
        RETURN 'denied';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM accesslens.search_state AS state
        WHERE state.singleton AND state.state = 'ready'
          AND state.required_generation = state.active_generation
          AND state.required_generation = NULLIF(current_setting('app.required_generation', true), '')::uuid
          AND state.security_epoch = NULLIF(current_setting('app.security_epoch', true), '')::bigint
    ) THEN
        RETURN 'denied';
    END IF;

    SELECT EXISTS (
        SELECT 1
        FROM accesslens.access_grants AS grant_row
        WHERE grant_row.version_id = p_version_id
          AND grant_row.revoked_at IS NULL
          AND (
              grant_row.profile_id = p_profile_id
              OR EXISTS (
                  SELECT 1 FROM accesslens.profile_groups AS membership
                  WHERE membership.profile_id = p_profile_id
                    AND membership.group_id = grant_row.group_id
              )
          )
    ) INTO active_grant;

    IF NOT active_grant OR NOT EXISTS (
        SELECT 1 FROM accesslens.demo_profiles AS profile
        WHERE profile.profile_id = p_profile_id AND profile.is_active
    ) THEN
        RETURN 'denied';
    END IF;

    SELECT lifecycle.published_at IS NOT NULL
           AND lifecycle.deleted_at IS NULL
           AND lifecycle.effective_start <= p_as_of
           AND (lifecycle.effective_end IS NULL OR p_as_of < lifecycle.effective_end)
      INTO effective_on_date
      FROM accesslens.version_lifecycle AS lifecycle
     WHERE lifecycle.version_id = p_version_id;

    IF effective_on_date IS NULL OR NOT effective_on_date THEN
        IF p_date_mode = 'current' AND EXISTS (
            SELECT 1 FROM accesslens.version_lifecycle AS lifecycle
            WHERE lifecycle.version_id = p_version_id
              AND lifecycle.published_at IS NOT NULL
              AND lifecycle.deleted_at IS NULL
        ) THEN
            RETURN 'stale';
        END IF;
        RETURN 'denied';
    END IF;
    RETURN 'allowed';
EXCEPTION WHEN OTHERS THEN
    RETURN 'denied';
END
$$;

ALTER FUNCTION accesslens.can_read_version(text, uuid, date) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.can_read_prepared_sample(uuid, text, text) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.resolve_citation_access(text, uuid, date, text) OWNER TO accesslens_policy_owner;

ALTER TABLE version_lifecycle ENABLE ROW LEVEL SECURITY;
ALTER TABLE version_lifecycle FORCE ROW LEVEL SECURITY;
CREATE POLICY version_lifecycle_runtime_read ON version_lifecycle
    FOR SELECT TO accesslens_runtime
    USING (
        accesslens.can_read_version(
            NULLIF(current_setting('app.demo_profile_id', true), ''),
            version_id,
            accesslens.context_as_of()
        )
    );
CREATE POLICY version_lifecycle_policy_helper_read ON version_lifecycle
    FOR SELECT TO accesslens_policy_owner USING (true);
CREATE POLICY version_lifecycle_owner_all ON version_lifecycle
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE access_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE access_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY access_grants_policy_helper_read ON access_grants
    FOR SELECT TO accesslens_policy_owner USING (true);
CREATE POLICY access_grants_owner_all ON access_grants
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE profile_groups ENABLE ROW LEVEL SECURITY;
ALTER TABLE profile_groups FORCE ROW LEVEL SECURITY;
CREATE POLICY profile_groups_policy_helper_read ON profile_groups
    FOR SELECT TO accesslens_policy_owner USING (true);
CREATE POLICY profile_groups_owner_all ON profile_groups
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY documents_visible_through_versions ON documents
    FOR SELECT TO accesslens_runtime
    USING (
        EXISTS (
            SELECT 1 FROM document_versions AS version
            WHERE version.document_id = documents.document_id
        )
    );
CREATE POLICY documents_owner_all ON documents
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE document_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY document_versions_allowed ON document_versions
    FOR SELECT TO accesslens_runtime
    USING (
        accesslens.can_read_version(
            NULLIF(current_setting('app.demo_profile_id', true), ''),
            version_id,
            accesslens.context_as_of()
        )
    );
CREATE POLICY document_versions_owner_all ON document_versions
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE passages ENABLE ROW LEVEL SECURITY;
ALTER TABLE passages FORCE ROW LEVEL SECURITY;
CREATE POLICY passages_allowed ON passages
    FOR SELECT TO accesslens_runtime
    USING (
        generation_id = NULLIF(current_setting('app.required_generation', true), '')::uuid
        AND accesslens.can_read_version(
            NULLIF(current_setting('app.demo_profile_id', true), ''),
            version_id,
            accesslens.context_as_of()
        )
    );
CREATE POLICY passages_owner_all ON passages
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE prepared_samples ENABLE ROW LEVEL SECURITY;
ALTER TABLE prepared_samples FORCE ROW LEVEL SECURITY;
CREATE POLICY prepared_samples_allowed ON prepared_samples
    FOR SELECT TO accesslens_runtime, accesslens_policy_owner, accesslens_owner
    USING (
        current_user IN ('accesslens_policy_owner', 'accesslens_owner')
        OR (
            profile_id = NULLIF(current_setting('app.demo_profile_id', true), '')
            AND accesslens.can_read_prepared_sample(generation_id, sample_id, profile_id)
        )
    );
CREATE POLICY prepared_samples_owner_all ON prepared_samples
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE prepared_sample_citations ENABLE ROW LEVEL SECURITY;
ALTER TABLE prepared_sample_citations FORCE ROW LEVEL SECURITY;
CREATE POLICY prepared_sample_citations_allowed ON prepared_sample_citations
    FOR SELECT TO accesslens_runtime, accesslens_policy_owner, accesslens_owner
    USING (
        current_user IN ('accesslens_policy_owner', 'accesslens_owner')
        OR (
            generation_id = NULLIF(current_setting('app.required_generation', true), '')::uuid
            AND accesslens.can_read_version(
                NULLIF(current_setting('app.demo_profile_id', true), ''),
                version_id,
                as_of
            )
        )
    );
CREATE POLICY prepared_sample_citations_owner_all ON prepared_sample_citations
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE evaluation_cases ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluation_cases FORCE ROW LEVEL SECURITY;
CREATE POLICY evaluation_cases_private ON evaluation_cases
    FOR SELECT TO accesslens_eval_runner, accesslens_owner
    USING (true);
CREATE POLICY evaluation_cases_owner_all ON evaluation_cases
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE evaluation_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluation_runs FORCE ROW LEVEL SECURITY;
CREATE POLICY evaluation_runs_private ON evaluation_runs
    FOR ALL TO accesslens_eval_runner, accesslens_owner
    USING (true) WITH CHECK (true);

ALTER TABLE evaluation_case_results ENABLE ROW LEVEL SECURITY;
ALTER TABLE evaluation_case_results FORCE ROW LEVEL SECURITY;
CREATE POLICY evaluation_results_private ON evaluation_case_results
    FOR ALL TO accesslens_eval_runner, accesslens_owner
    USING (true) WITH CHECK (true);

ALTER TABLE ingestion_batches ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_batches FORCE ROW LEVEL SECURITY;
CREATE POLICY ingestion_batches_owner_all ON ingestion_batches
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE ingestion_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_items FORCE ROW LEVEL SECURITY;
CREATE POLICY ingestion_items_owner_all ON ingestion_items
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

ALTER TABLE audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_events FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_events_owner_all ON audit_events
    FOR ALL TO accesslens_owner USING (true) WITH CHECK (true);

REVOKE ALL ON ALL TABLES IN SCHEMA accesslens FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA accesslens FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA accesslens FROM PUBLIC;

GRANT USAGE ON SCHEMA accesslens TO accesslens_runtime, accesslens_policy_owner, accesslens_eval_runner;
GRANT USAGE ON SCHEMA public TO accesslens_runtime;
GRANT USAGE ON TYPE public.vector TO accesslens_runtime;

GRANT SELECT ON demo_profiles, documents, document_versions, passages,
    prepared_samples, prepared_sample_citations, search_state, version_lifecycle,
    schema_migrations TO accesslens_runtime;
GRANT SELECT (generation_id, embedding_model_id, status, manifest_sha256, security_epoch)
    ON index_generations TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.can_read_version(text, uuid, date) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.can_read_prepared_sample(uuid, text, text) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.resolve_citation_access(text, uuid, date, text) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.context_as_of() TO accesslens_runtime, accesslens_policy_owner;

GRANT SELECT ON demo_profiles, profile_groups, access_grants, version_lifecycle, search_state
    TO accesslens_policy_owner;
GRANT SELECT ON index_generations TO accesslens_policy_owner;
GRANT SELECT (generation_id, sample_id, profile_id, active)
    ON prepared_samples TO accesslens_policy_owner;
GRANT SELECT ON prepared_sample_citations TO accesslens_policy_owner;

GRANT SELECT ON evaluation_cases TO accesslens_eval_runner;
GRANT SELECT, INSERT, UPDATE ON evaluation_runs, evaluation_case_results TO accesslens_eval_runner;

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA accesslens TO accesslens_owner;
ALTER DEFAULT PRIVILEGES FOR ROLE accesslens_owner IN SCHEMA accesslens
    REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE accesslens_owner IN SCHEMA accesslens
    REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
