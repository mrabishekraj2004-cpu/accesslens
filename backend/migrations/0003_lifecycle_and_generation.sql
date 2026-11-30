SET search_path TO accesslens, pg_catalog, public;

CREATE OR REPLACE FUNCTION accesslens.guard_version_payload()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    is_deleted boolean;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.normalized_text IS NOT NULL
           AND NEW.normalized_text IS NULL
           AND NEW.title = 'Deleted version'
           AND (to_jsonb(NEW) - 'normalized_text' - 'title')
               = (to_jsonb(OLD) - 'normalized_text' - 'title')
           AND EXISTS (
               SELECT 1 FROM accesslens.version_lifecycle AS lifecycle
               WHERE lifecycle.version_id = OLD.version_id AND lifecycle.deleted_at IS NOT NULL
           ) THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'published document version payloads are immutable';
    END IF;

    SELECT lifecycle.deleted_at IS NOT NULL
      INTO is_deleted
      FROM accesslens.version_lifecycle AS lifecycle
     WHERE lifecycle.version_id = OLD.version_id;
    IF current_user <> 'accesslens_owner' OR is_deleted IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'document versions may only be purged by the owner after deletion';
    END IF;
    RETURN OLD;
END
$$;

CREATE TRIGGER document_versions_immutable
BEFORE UPDATE OR DELETE ON document_versions
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_version_payload();

CREATE OR REPLACE FUNCTION accesslens.guard_lifecycle_transition()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    has_active_grant boolean;
    logical_document_id text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'version lifecycle rows are tombstones and cannot be deleted';
    END IF;

    IF TG_OP = 'INSERT' AND NEW.published_at IS NOT NULL THEN
        SELECT EXISTS (
            SELECT 1 FROM accesslens.access_grants AS grant_row
            WHERE grant_row.version_id = NEW.version_id AND grant_row.revoked_at IS NULL
        ) INTO has_active_grant;
        IF NOT has_active_grant THEN
            RAISE EXCEPTION 'a version cannot be published without an explicit active grant';
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF NEW.version_id IS DISTINCT FROM OLD.version_id
           OR NEW.effective_start IS DISTINCT FROM OLD.effective_start THEN
            RAISE EXCEPTION 'version identity and effective start are immutable';
        END IF;
        IF OLD.published_at IS NOT NULL AND NEW.published_at IS DISTINCT FROM OLD.published_at THEN
            RAISE EXCEPTION 'published_at is write-once';
        END IF;
        IF OLD.published_at IS NULL AND NEW.published_at IS NULL THEN
            NULL;
        ELSIF OLD.published_at IS NULL AND NEW.published_at IS NOT NULL THEN
            SELECT EXISTS (
                SELECT 1 FROM accesslens.access_grants AS grant_row
                WHERE grant_row.version_id = NEW.version_id AND grant_row.revoked_at IS NULL
            ) INTO has_active_grant;
            IF NOT has_active_grant THEN
                RAISE EXCEPTION 'a version cannot be published without an explicit active grant';
            END IF;
        END IF;
        IF OLD.effective_end IS NOT NULL AND NEW.effective_end IS DISTINCT FROM OLD.effective_end THEN
            RAISE EXCEPTION 'effective_end may only be set once';
        END IF;
        IF OLD.effective_end IS NULL AND NEW.effective_end IS NOT NULL
           AND NEW.effective_end <= OLD.effective_start THEN
            RAISE EXCEPTION 'effective_end must be after effective_start';
        END IF;
        IF OLD.deleted_at IS NOT NULL AND NEW.deleted_at IS DISTINCT FROM OLD.deleted_at THEN
            RAISE EXCEPTION 'deleted_at is a write-once tombstone';
        END IF;
        NEW.updated_at := clock_timestamp();
    END IF;

    IF NEW.published_at IS NOT NULL AND NEW.deleted_at IS NULL THEN
        PERFORM 1 FROM accesslens.document_versions AS version
        WHERE version.version_id = NEW.version_id
        FOR UPDATE;
        SELECT document_id INTO logical_document_id
        FROM accesslens.document_versions WHERE version_id = NEW.version_id;
        PERFORM 1 FROM accesslens.documents WHERE document_id = logical_document_id FOR UPDATE;

        IF EXISTS (
            SELECT 1
            FROM accesslens.document_versions AS other_version
            JOIN accesslens.version_lifecycle AS other_lifecycle
              ON other_lifecycle.version_id = other_version.version_id
            WHERE other_version.document_id = logical_document_id
              AND other_version.version_id <> NEW.version_id
              AND other_lifecycle.published_at IS NOT NULL
              AND other_lifecycle.deleted_at IS NULL
              AND daterange(other_lifecycle.effective_start, other_lifecycle.effective_end, '[)')
                  && daterange(NEW.effective_start, NEW.effective_end, '[)')
        ) THEN
            RAISE EXCEPTION 'published effective intervals may not overlap for one document';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER version_lifecycle_guard
BEFORE INSERT OR UPDATE OR DELETE ON version_lifecycle
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_lifecycle_transition();

CREATE OR REPLACE FUNCTION accesslens.guard_passage_mutation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    version_deleted boolean;
    generation_building boolean;
    generation_retired boolean;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT lifecycle.deleted_at IS NULL,
               generation.status = 'building'
          INTO version_deleted, generation_building
          FROM accesslens.version_lifecycle AS lifecycle
          JOIN accesslens.index_generations AS generation
            ON generation.generation_id = NEW.generation_id
         WHERE lifecycle.version_id = NEW.version_id;
        IF current_user <> 'accesslens_owner'
           OR version_deleted IS DISTINCT FROM true
           OR generation_building IS DISTINCT FROM true THEN
            RAISE EXCEPTION 'passages may only be added to a building generation for a nondeleted version';
        END IF;
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'passage rows are immutable';
    END IF;
    SELECT lifecycle.deleted_at IS NOT NULL,
           generation.status = 'retired'
      INTO version_deleted, generation_retired
      FROM accesslens.version_lifecycle AS lifecycle
      JOIN accesslens.document_versions AS version USING (version_id)
      JOIN accesslens.index_generations AS generation ON generation.generation_id = OLD.generation_id
     WHERE lifecycle.version_id = OLD.version_id;
    IF current_user <> 'accesslens_owner'
       OR version_deleted IS DISTINCT FROM true
       OR generation_retired IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'passages may only be purged from retired generations after version deletion';
    END IF;
    RETURN OLD;
END
$$;

CREATE TRIGGER passages_immutable
BEFORE INSERT OR UPDATE OR DELETE ON passages
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_passage_mutation();

CREATE OR REPLACE FUNCTION accesslens.guard_generation_transition()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'index generation metadata is retained for audit';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'building' THEN
            RAISE EXCEPTION 'new generations must begin in building state';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.generation_id IS DISTINCT FROM OLD.generation_id
       OR NEW.parser_revision IS DISTINCT FROM OLD.parser_revision
       OR NEW.chunker_revision IS DISTINCT FROM OLD.chunker_revision
       OR NEW.embedding_model_id IS DISTINCT FROM OLD.embedding_model_id
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'generation identity and configuration are immutable';
    END IF;
    IF OLD.status = 'ready' THEN
        IF NEW.status <> 'retired'
           OR (to_jsonb(NEW) - 'status') <> (to_jsonb(OLD) - 'status') THEN
            RAISE EXCEPTION 'ready generations may only be retired';
        END IF;
    ELSIF OLD.status IN ('retired', 'failed') THEN
        RAISE EXCEPTION 'retired and failed generations are immutable';
    ELSIF NEW.status NOT IN ('building', 'ready', 'failed') THEN
        RAISE EXCEPTION 'invalid generation state transition';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER index_generation_guard
BEFORE INSERT OR UPDATE OR DELETE ON index_generations
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_generation_transition();

CREATE OR REPLACE FUNCTION accesslens.invalidate_generation_after_access_change()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    current_state accesslens.search_state%ROWTYPE;
    active_generation accesslens.index_generations%ROWTYPE;
    next_generation uuid;
    next_epoch bigint;
    affected_version uuid;
    event_name text;
BEGIN
    SELECT * INTO current_state FROM accesslens.search_state WHERE singleton FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    next_epoch := current_state.security_epoch + 1;
    IF current_state.state = 'building' AND current_state.required_generation IS NOT NULL THEN
        next_generation := current_state.required_generation;
        UPDATE accesslens.index_generations
           SET security_epoch = next_epoch
         WHERE generation_id = next_generation;
    ELSE
        next_generation := gen_random_uuid();
        SELECT * INTO active_generation
        FROM accesslens.index_generations
        WHERE generation_id = current_state.active_generation;
        INSERT INTO accesslens.index_generations (
            generation_id, security_epoch, manifest_sha256, parser_revision,
            chunker_revision, embedding_model_id, status
        ) VALUES (
            next_generation, next_epoch, NULL,
            COALESCE(active_generation.parser_revision, 'accesslens-parser-v1'),
            COALESCE(active_generation.chunker_revision, 'accesslens-chunker-v1'),
            COALESCE(active_generation.embedding_model_id, 'accesslens-fixture-hash-v1'),
            'building'
        );
    END IF;

    UPDATE accesslens.search_state
       SET required_generation = next_generation,
           state = 'building',
           security_epoch = next_epoch,
           failure_code = NULL,
           updated_at = clock_timestamp()
     WHERE singleton;

    IF TG_TABLE_NAME = 'access_grants' THEN
        IF TG_OP = 'DELETE' THEN
            affected_version := OLD.version_id;
        ELSE
            affected_version := NEW.version_id;
        END IF;
        event_name := 'access_grants_' || lower(TG_OP);
    ELSIF TG_TABLE_NAME = 'version_lifecycle' THEN
        IF TG_OP = 'DELETE' THEN
            affected_version := OLD.version_id;
        ELSE
            affected_version := NEW.version_id;
        END IF;
        event_name := 'version_lifecycle_' || lower(TG_OP);
    ELSE
        event_name := TG_TABLE_NAME || '_' || lower(TG_OP);
    END IF;

    INSERT INTO accesslens.audit_events (
        event_type, actor_category, affected_version_id, before_epoch, after_epoch, outcome_code
    ) VALUES (
        event_name, 'maintainer', affected_version, current_state.security_epoch, next_epoch, 'committed'
    );
    RETURN NULL;
END
$$;

CREATE TRIGGER access_grants_invalidate_generation
AFTER INSERT OR UPDATE OR DELETE ON access_grants
FOR EACH ROW EXECUTE FUNCTION accesslens.invalidate_generation_after_access_change();

CREATE OR REPLACE FUNCTION accesslens.guard_grant_transition()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'grants are immutable; revoke them with a write-once revoked_at timestamp';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF NEW.grant_id IS DISTINCT FROM OLD.grant_id
           OR NEW.version_id IS DISTINCT FROM OLD.version_id
           OR NEW.profile_id IS DISTINCT FROM OLD.profile_id
           OR NEW.group_id IS DISTINCT FROM OLD.group_id
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.actor_category IS DISTINCT FROM OLD.actor_category THEN
            RAISE EXCEPTION 'grant identity and provenance are immutable';
        END IF;
        IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
            RAISE EXCEPTION 'revocation is write-once';
        END IF;
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER access_grants_transition_guard
BEFORE UPDATE OR DELETE ON access_grants
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_grant_transition();

CREATE TRIGGER lifecycle_invalidate_generation
AFTER INSERT OR UPDATE ON version_lifecycle
FOR EACH ROW
WHEN (
    NEW.published_at IS NOT NULL
    OR NEW.deleted_at IS NOT NULL
    OR NEW.effective_end IS NOT NULL
)
EXECUTE FUNCTION accesslens.invalidate_generation_after_access_change();

CREATE TRIGGER memberships_invalidate_generation
AFTER INSERT OR UPDATE OR DELETE ON profile_groups
FOR EACH ROW EXECUTE FUNCTION accesslens.invalidate_generation_after_access_change();

CREATE OR REPLACE FUNCTION accesslens.activate_generation(
    p_generation_id uuid,
    p_manifest_sha256 bytea,
    p_expected_passages integer
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    state_row accesslens.search_state%ROWTYPE;
    actual_passages integer;
    generation_epoch bigint;
BEGIN
    IF p_manifest_sha256 IS NULL OR octet_length(p_manifest_sha256) <> 32 OR p_expected_passages < 0 THEN
        RAISE EXCEPTION 'invalid generation activation metadata';
    END IF;
    SELECT * INTO state_row FROM accesslens.search_state WHERE singleton FOR UPDATE;
    IF NOT FOUND OR state_row.state <> 'building' OR state_row.required_generation <> p_generation_id THEN
        RAISE EXCEPTION 'generation is not the required building generation';
    END IF;

    SELECT count(*)::integer INTO actual_passages
      FROM accesslens.passages WHERE generation_id = p_generation_id;
    IF actual_passages <> p_expected_passages THEN
        RAISE EXCEPTION 'generation passage count mismatch: expected %, found %', p_expected_passages, actual_passages;
    END IF;

    SELECT security_epoch INTO generation_epoch
      FROM accesslens.index_generations
     WHERE generation_id = p_generation_id AND status = 'building'
     FOR UPDATE;
    IF NOT FOUND OR generation_epoch <> state_row.security_epoch THEN
        RAISE EXCEPTION 'generation security epoch is stale';
    END IF;

    UPDATE accesslens.index_generations
       SET status = 'retired'
     WHERE generation_id = state_row.active_generation
       AND generation_id <> p_generation_id;
    UPDATE accesslens.index_generations
       SET manifest_sha256 = p_manifest_sha256,
           expected_passages = p_expected_passages,
           built_passages = actual_passages,
           status = 'ready',
           built_at = clock_timestamp()
     WHERE generation_id = p_generation_id;
    UPDATE accesslens.search_state
       SET active_generation = p_generation_id,
           required_generation = p_generation_id,
           state = 'ready', failure_code = NULL,
           updated_at = clock_timestamp()
     WHERE singleton AND required_generation = p_generation_id
       AND security_epoch = state_row.security_epoch;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'generation changed before activation';
    END IF;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.purge_deleted_version(p_version_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    active_generation uuid;
BEGIN
    IF current_user <> 'accesslens_owner' THEN
        RAISE EXCEPTION 'purge requires the content owner role';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accesslens.version_lifecycle AS lifecycle
        WHERE lifecycle.version_id = p_version_id AND lifecycle.deleted_at IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'only tombstoned versions may be purged';
    END IF;
    SELECT search_state.active_generation INTO active_generation
    FROM accesslens.search_state WHERE singleton AND state = 'ready';
    IF active_generation IS NULL OR EXISTS (
        SELECT 1 FROM accesslens.passages AS passage
        WHERE passage.generation_id = active_generation AND passage.version_id = p_version_id
    ) THEN
        RAISE EXCEPTION 'the active generation must be ready and exclude the deleted version';
    END IF;

    UPDATE accesslens.prepared_samples AS sample
       SET active = false,
           answer_status = 'insufficient_evidence',
           answer_text = 'This prepared answer is no longer available.',
           claims = '[]'::jsonb
     WHERE EXISTS (
         SELECT 1 FROM accesslens.prepared_sample_citations AS citation
         WHERE citation.generation_id = sample.generation_id
           AND citation.sample_id = sample.sample_id
           AND citation.profile_id = sample.profile_id
           AND citation.version_id = p_version_id
     );
    DELETE FROM accesslens.prepared_sample_citations WHERE version_id = p_version_id;
    DELETE FROM accesslens.passages WHERE version_id = p_version_id;
    UPDATE accesslens.document_versions
       SET normalized_text = NULL, title = 'Deleted version'
     WHERE version_id = p_version_id;
    INSERT INTO accesslens.audit_events(event_type, affected_version_id, outcome_code)
    VALUES ('deleted_version_payload_purged', p_version_id, 'committed');
END
$$;

ALTER FUNCTION accesslens.guard_version_payload() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.guard_lifecycle_transition() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.guard_passage_mutation() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.guard_generation_transition() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.guard_grant_transition() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.invalidate_generation_after_access_change() OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.activate_generation(uuid, bytea, integer) OWNER TO accesslens_owner;
ALTER FUNCTION accesslens.purge_deleted_version(uuid) OWNER TO accesslens_owner;

REVOKE ALL ON ALL TABLES IN SCHEMA accesslens FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA accesslens FROM PUBLIC;
GRANT EXECUTE ON FUNCTION accesslens.activate_generation(uuid, bytea, integer) TO accesslens_migrator;
GRANT EXECUTE ON FUNCTION accesslens.purge_deleted_version(uuid) TO accesslens_migrator;
