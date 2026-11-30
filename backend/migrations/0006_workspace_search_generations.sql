SET search_path TO accesslens, pg_catalog, public;

CREATE TABLE workspace_search_state (
    workspace_id uuid PRIMARY KEY REFERENCES workspaces(workspace_id),
    required_generation bigint NOT NULL DEFAULT 1 CHECK (required_generation > 0),
    active_generation bigint NOT NULL DEFAULT 1 CHECK (active_generation > 0),
    state text NOT NULL DEFAULT 'ready' CHECK (state IN ('ready', 'stale', 'failed')),
    failure_code text CHECK (failure_code IS NULL OR failure_code = 'refresh_failed'),
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (required_generation >= active_generation),
    CHECK (state <> 'ready' OR required_generation = active_generation),
    CHECK ((state = 'failed') = (failure_code IS NOT NULL))
);

INSERT INTO accesslens.workspace_search_state(
    workspace_id, required_generation, active_generation, state
)
SELECT workspace.workspace_id,
       CASE WHEN EXISTS (
           SELECT 1 FROM accesslens.workspace_versions AS version
           JOIN accesslens.workspace_documents AS document USING (document_id)
           WHERE document.workspace_id = workspace.workspace_id
             AND version.status = 'published'
       ) THEN 2 ELSE 1 END,
       1,
       CASE WHEN EXISTS (
           SELECT 1 FROM accesslens.workspace_versions AS version
           JOIN accesslens.workspace_documents AS document USING (document_id)
           WHERE document.workspace_id = workspace.workspace_id
             AND version.status = 'published'
       ) THEN 'stale' ELSE 'ready' END
  FROM accesslens.workspaces AS workspace;

CREATE TABLE workspace_search_entries (
    workspace_id uuid NOT NULL REFERENCES workspaces(workspace_id),
    generation bigint NOT NULL CHECK (generation > 0),
    version_id uuid NOT NULL REFERENCES workspace_versions(version_id),
    passage_id uuid NOT NULL REFERENCES workspace_passages(passage_id),
    search_vector tsvector NOT NULL,
    PRIMARY KEY (workspace_id, generation, passage_id)
);
CREATE INDEX workspace_search_entries_vector_idx
    ON workspace_search_entries USING gin(search_vector);
CREATE INDEX workspace_search_entries_version_idx
    ON workspace_search_entries(workspace_id, generation, version_id);

CREATE OR REPLACE FUNCTION accesslens.initialize_workspace_search_state()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
BEGIN
    INSERT INTO accesslens.workspace_search_state(workspace_id)
    VALUES (NEW.workspace_id);
    RETURN NEW;
END
$$;
CREATE TRIGGER workspace_search_state_initialize
AFTER INSERT ON accesslens.workspaces
FOR EACH ROW EXECUTE FUNCTION accesslens.initialize_workspace_search_state();

CREATE OR REPLACE FUNCTION accesslens.invalidate_workspace_search_generation()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    affected_version uuid;
    affected_workspace uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND TG_TABLE_NAME = 'workspace_access_grants' THEN
        IF OLD.revoked_at IS NOT DISTINCT FROM NEW.revoked_at THEN
            RETURN NULL;
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN
        affected_version := OLD.version_id;
    ELSE
        affected_version := NEW.version_id;
    END IF;

    SELECT document.workspace_id INTO affected_workspace
      FROM accesslens.workspace_versions AS version
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE version.version_id = affected_version;

    IF affected_workspace IS NOT NULL THEN
        UPDATE accesslens.workspace_search_state
           SET required_generation = required_generation + 1,
               state = 'stale',
               failure_code = NULL,
               updated_at = clock_timestamp()
         WHERE workspace_id = affected_workspace;
    END IF;
    RETURN NULL;
END
$$;

CREATE TRIGGER workspace_versions_invalidate_search_generation
AFTER UPDATE OF status, effective_end ON accesslens.workspace_versions
FOR EACH ROW
WHEN (OLD.status IS DISTINCT FROM NEW.status
   OR OLD.effective_end IS DISTINCT FROM NEW.effective_end)
EXECUTE FUNCTION accesslens.invalidate_workspace_search_generation();

CREATE TRIGGER workspace_grants_invalidate_search_generation
AFTER INSERT OR UPDATE OF revoked_at ON accesslens.workspace_access_grants
FOR EACH ROW
EXECUTE FUNCTION accesslens.invalidate_workspace_search_generation();

CREATE OR REPLACE FUNCTION accesslens.workspace_search_generation_ready(
    p_workspace_id uuid, p_generation bigint
)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT accesslens.is_workspace_member(
               p_workspace_id, accesslens.workspace_context_user()
           )
       AND EXISTS (
           SELECT 1 FROM accesslens.workspace_search_state AS state
            WHERE state.workspace_id = p_workspace_id
              AND state.state = 'ready'
              AND state.required_generation = state.active_generation
              AND (p_generation IS NULL OR state.active_generation = p_generation)
       )
$$;

CREATE OR REPLACE FUNCTION accesslens.get_workspace_search_status(
    p_workspace_id uuid, p_actor_user_id uuid
)
RETURNS TABLE(
    state text,
    required_generation bigint,
    active_generation bigint,
    failure_code text,
    last_attempt_at timestamptz,
    last_success_at timestamptz,
    updated_at timestamptz
)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT status.state, status.required_generation, status.active_generation,
           status.failure_code, status.last_attempt_at, status.last_success_at,
           status.updated_at
      FROM accesslens.workspace_search_state AS status
     WHERE status.workspace_id = p_workspace_id
       AND accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
$$;

CREATE OR REPLACE FUNCTION accesslens.rebuild_workspace_search_index(
    p_workspace_id uuid, p_actor_user_id uuid
)
RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    state_row accesslens.workspace_search_state%ROWTYPE;
    expected_count bigint;
    inserted_count bigint;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id) THEN
        RAISE EXCEPTION 'index refresh is not permitted';
    END IF;

    SELECT * INTO state_row
      FROM accesslens.workspace_search_state
     WHERE workspace_id = p_workspace_id
     FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'workspace index state is unavailable';
    END IF;

    UPDATE accesslens.workspace_search_state
       SET state = 'stale', failure_code = NULL,
           last_attempt_at = clock_timestamp(), updated_at = clock_timestamp()
     WHERE workspace_id = p_workspace_id;

    DELETE FROM accesslens.workspace_search_entries
     WHERE workspace_id = p_workspace_id
       AND generation = state_row.required_generation;

    INSERT INTO accesslens.workspace_search_entries(
        workspace_id, generation, version_id, passage_id, search_vector
    )
    SELECT p_workspace_id, state_row.required_generation, version.version_id,
           passage.passage_id, passage.search_vector
      FROM accesslens.workspace_passages AS passage
      JOIN accesslens.workspace_versions AS version USING (version_id)
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE document.workspace_id = p_workspace_id
       AND version.status = 'published';
    GET DIAGNOSTICS inserted_count = ROW_COUNT;

    SELECT count(*) INTO expected_count
      FROM accesslens.workspace_passages AS passage
      JOIN accesslens.workspace_versions AS version USING (version_id)
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE document.workspace_id = p_workspace_id
       AND version.status = 'published';
    IF inserted_count <> expected_count THEN
        RAISE EXCEPTION 'workspace search index count mismatch';
    END IF;

    UPDATE accesslens.workspace_search_state
       SET active_generation = state_row.required_generation,
           state = 'ready', failure_code = NULL,
           last_success_at = clock_timestamp(), updated_at = clock_timestamp()
     WHERE workspace_id = p_workspace_id
       AND required_generation = state_row.required_generation;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'workspace access changed during index refresh';
    END IF;

    DELETE FROM accesslens.workspace_search_entries
     WHERE workspace_id = p_workspace_id
       AND generation <> state_row.required_generation;

    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'index_refresh_completed',
        jsonb_build_object('generation', state_row.required_generation,
                           'passage_count', inserted_count)
    );
    RETURN state_row.required_generation;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.mark_workspace_search_failed(
    p_workspace_id uuid, p_actor_user_id uuid
)
RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id) THEN
        RAISE EXCEPTION 'index refresh is not permitted';
    END IF;
    UPDATE accesslens.workspace_search_state
       SET state = 'failed', failure_code = 'refresh_failed',
           last_attempt_at = clock_timestamp(), updated_at = clock_timestamp()
     WHERE workspace_id = p_workspace_id
       AND required_generation > active_generation;
    IF FOUND THEN
        INSERT INTO accesslens.workspace_audit_events(
            workspace_id, actor_user_id, event_type, details
        ) VALUES (
            p_workspace_id, p_actor_user_id, 'index_refresh_failed',
            jsonb_build_object('failure_code', 'refresh_failed')
        );
    END IF;
END
$$;

ALTER TABLE accesslens.workspace_audit_events
    DROP CONSTRAINT workspace_audit_events_event_type_check;
ALTER TABLE accesslens.workspace_audit_events
    ADD CONSTRAINT workspace_audit_events_event_type_check CHECK (event_type IN (
        'workspace_created', 'member_joined', 'invite_created', 'draft_created',
        'version_published', 'grant_created', 'grant_revoked',
        'index_refresh_failed', 'index_refresh_completed'
    ));

ALTER TABLE accesslens.workspace_search_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE accesslens.workspace_search_state FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_search_state_helper_all ON accesslens.workspace_search_state
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER TABLE accesslens.workspace_search_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE accesslens.workspace_search_entries FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_search_entries_helper_all ON accesslens.workspace_search_entries
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_search_entries_member_read ON accesslens.workspace_search_entries
    FOR SELECT TO accesslens_runtime
    USING (
        workspace_id = accesslens.workspace_context_id()
        AND accesslens.workspace_search_generation_ready(workspace_id, generation)
        AND accesslens.can_read_workspace_version(version_id, accesslens.context_as_of())
    );

ALTER FUNCTION accesslens.initialize_workspace_search_state() OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.invalidate_workspace_search_generation() OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.workspace_search_generation_ready(uuid, bigint) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.get_workspace_search_status(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.rebuild_workspace_search_index(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.mark_workspace_search_failed(uuid, uuid) OWNER TO accesslens_policy_owner;

REVOKE ALL ON accesslens.workspace_search_state, accesslens.workspace_search_entries FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA accesslens FROM PUBLIC;

GRANT SELECT, INSERT, UPDATE, DELETE ON accesslens.workspace_search_state,
    accesslens.workspace_search_entries TO accesslens_policy_owner;
GRANT SELECT ON accesslens.workspace_search_entries TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.workspace_search_generation_ready(uuid, bigint)
    TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.get_workspace_search_status(uuid, uuid)
    TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.rebuild_workspace_search_index(uuid, uuid)
    TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.mark_workspace_search_failed(uuid, uuid)
    TO accesslens_runtime;
