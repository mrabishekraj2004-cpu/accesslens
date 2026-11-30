SET search_path TO accesslens, pg_catalog, public;

CREATE TABLE workspace_users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    issuer text NOT NULL,
    subject text NOT NULL,
    email text NOT NULL,
    display_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (issuer, subject)
);

CREATE TABLE workspaces (
    workspace_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE workspace_memberships (
    workspace_id uuid NOT NULL REFERENCES workspaces(workspace_id),
    user_id uuid NOT NULL REFERENCES workspace_users(user_id),
    role text NOT NULL CHECK (role IN ('admin', 'member')),
    invited_by uuid REFERENCES workspace_users(user_id),
    joined_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX workspace_memberships_user_idx ON workspace_memberships(user_id, revoked_at);

CREATE TABLE workspace_invites (
    invite_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(workspace_id),
    code_sha256 bytea NOT NULL UNIQUE CHECK (octet_length(code_sha256) = 32),
    role text NOT NULL CHECK (role IN ('admin', 'member')),
    created_by uuid REFERENCES workspace_users(user_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    max_uses integer NOT NULL CHECK (max_uses BETWEEN 1 AND 1000),
    use_count integer NOT NULL DEFAULT 0 CHECK (use_count BETWEEN 0 AND max_uses),
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);

CREATE TABLE auth_sessions (
    token_sha256 bytea PRIMARY KEY CHECK (octet_length(token_sha256) = 32),
    user_id uuid NOT NULL REFERENCES workspace_users(user_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    CHECK (expires_at > created_at)
);
CREATE INDEX auth_sessions_user_idx ON auth_sessions(user_id, expires_at);

CREATE TABLE workspace_documents (
    document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(workspace_id),
    policy_key text NOT NULL CHECK (length(policy_key) BETWEEN 1 AND 100),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 240),
    created_by uuid NOT NULL REFERENCES workspace_users(user_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, policy_key)
);

CREATE TABLE workspace_versions (
    version_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id uuid NOT NULL REFERENCES workspace_documents(document_id),
    version_label text NOT NULL CHECK (length(version_label) BETWEEN 1 AND 40),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 240),
    body_text text NOT NULL CHECK (length(body_text) BETWEEN 1 AND 100000),
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    effective_start date NOT NULL,
    effective_end date,
    status text NOT NULL CHECK (status IN ('draft', 'published', 'deleted')),
    created_by uuid NOT NULL REFERENCES workspace_users(user_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_by uuid REFERENCES workspace_users(user_id),
    published_at timestamptz,
    CHECK (effective_end IS NULL OR effective_end > effective_start),
    CHECK ((status = 'published') = (published_at IS NOT NULL AND published_by IS NOT NULL)),
    UNIQUE (document_id, version_label)
);
CREATE INDEX workspace_versions_effective_idx
    ON workspace_versions(document_id, effective_start, effective_end)
    WHERE status = 'published';

CREATE TABLE workspace_access_grants (
    grant_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id uuid NOT NULL REFERENCES workspace_versions(version_id),
    user_id uuid NOT NULL REFERENCES workspace_users(user_id),
    created_by uuid NOT NULL REFERENCES workspace_users(user_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_by uuid REFERENCES workspace_users(user_id),
    revoked_at timestamptz,
    CHECK ((revoked_at IS NULL) = (revoked_by IS NULL))
);
CREATE UNIQUE INDEX workspace_access_grants_active_uq
    ON workspace_access_grants(version_id, user_id) WHERE revoked_at IS NULL;
CREATE INDEX workspace_access_grants_user_idx
    ON workspace_access_grants(user_id, version_id) WHERE revoked_at IS NULL;

CREATE TABLE workspace_passages (
    passage_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id uuid NOT NULL REFERENCES workspace_versions(version_id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    normalized_text text NOT NULL CHECK (length(normalized_text) BETWEEN 1 AND 4000),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    content_sha256 bytea NOT NULL CHECK (octet_length(content_sha256) = 32),
    search_vector tsvector GENERATED ALWAYS AS
        (to_tsvector('english'::regconfig, normalized_text)) STORED,
    UNIQUE (version_id, ordinal)
);
CREATE INDEX workspace_passages_search_idx ON workspace_passages USING gin(search_vector);
CREATE INDEX workspace_passages_version_idx ON workspace_passages(version_id, ordinal);

CREATE TABLE workspace_audit_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id uuid NOT NULL REFERENCES workspaces(workspace_id),
    actor_user_id uuid REFERENCES workspace_users(user_id),
    event_type text NOT NULL CHECK (event_type IN (
        'workspace_created', 'member_joined', 'invite_created', 'draft_created',
        'version_published', 'grant_created', 'grant_revoked'
    )),
    target_id uuid,
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX workspace_audit_events_order_idx
    ON workspace_audit_events(workspace_id, occurred_at DESC);

CREATE OR REPLACE FUNCTION accesslens.workspace_context_user()
RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path = pg_catalog
AS $$
BEGIN
    RETURN NULLIF(current_setting('app.workspace_user_id', true), '')::uuid;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.workspace_context_id()
RETURNS uuid
LANGUAGE plpgsql STABLE SET search_path = pg_catalog
AS $$
BEGIN
    RETURN NULLIF(current_setting('app.workspace_id', true), '')::uuid;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.is_workspace_member(p_workspace_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT EXISTS (
        SELECT 1 FROM accesslens.workspace_memberships AS membership
        WHERE membership.workspace_id = p_workspace_id
          AND membership.user_id = p_user_id
          AND membership.revoked_at IS NULL
    )
$$;

CREATE OR REPLACE FUNCTION accesslens.is_workspace_admin(p_workspace_id uuid, p_user_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT EXISTS (
        SELECT 1 FROM accesslens.workspace_memberships AS membership
        WHERE membership.workspace_id = p_workspace_id
          AND membership.user_id = p_user_id
          AND membership.role = 'admin'
          AND membership.revoked_at IS NULL
    )
$$;

CREATE OR REPLACE FUNCTION accesslens.can_read_workspace_version(
    p_version_id uuid, p_as_of date
)
RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    context_user uuid;
    context_workspace uuid;
    version_workspace uuid;
BEGIN
    context_user := accesslens.workspace_context_user();
    context_workspace := accesslens.workspace_context_id();
    IF context_user IS NULL OR context_workspace IS NULL OR p_version_id IS NULL OR p_as_of IS NULL THEN
        RETURN false;
    END IF;
    SELECT document.workspace_id INTO version_workspace
      FROM accesslens.workspace_versions AS version
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE version.version_id = p_version_id
       AND version.status = 'published'
       AND version.effective_start <= p_as_of
       AND (version.effective_end IS NULL OR p_as_of < version.effective_end);
    IF version_workspace IS DISTINCT FROM context_workspace
       OR NOT accesslens.is_workspace_member(context_workspace, context_user) THEN
        RETURN false;
    END IF;
    IF accesslens.is_workspace_admin(context_workspace, context_user) THEN
        RETURN true;
    END IF;
    RETURN EXISTS (
        SELECT 1 FROM accesslens.workspace_access_grants AS grant_row
        WHERE grant_row.version_id = p_version_id
          AND grant_row.user_id = context_user
          AND grant_row.revoked_at IS NULL
    );
EXCEPTION WHEN OTHERS THEN
    RETURN false;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.can_manage_workspace(p_workspace_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT p_workspace_id = accesslens.workspace_context_id()
       AND accesslens.is_workspace_admin(p_workspace_id, accesslens.workspace_context_user())
$$;

CREATE OR REPLACE FUNCTION accesslens.can_manage_workspace_document(p_document_id uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT EXISTS (
        SELECT 1 FROM accesslens.workspace_documents AS document
        WHERE document.document_id = p_document_id
          AND accesslens.can_manage_workspace(document.workspace_id)
    )
$$;

CREATE OR REPLACE FUNCTION accesslens.complete_external_login(
    p_issuer text,
    p_subject text,
    p_email text,
    p_display_name text,
    p_token_sha256 bytea,
    p_expires_at timestamptz
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    created_user_id uuid;
BEGIN
    IF length(p_issuer) NOT BETWEEN 8 AND 500
       OR length(p_subject) NOT BETWEEN 1 AND 500
       OR length(p_email) NOT BETWEEN 3 AND 320
       OR length(p_display_name) NOT BETWEEN 1 AND 160
       OR octet_length(p_token_sha256) <> 32
       OR p_expires_at <= clock_timestamp()
       OR p_expires_at > clock_timestamp() + interval '24 hours' THEN
        RAISE EXCEPTION 'invalid sign-in session input';
    END IF;
    INSERT INTO accesslens.workspace_users(issuer, subject, email, display_name)
    VALUES (p_issuer, p_subject, p_email, p_display_name)
    ON CONFLICT (issuer, subject) DO UPDATE
       SET email = EXCLUDED.email,
           display_name = EXCLUDED.display_name,
           updated_at = clock_timestamp()
    RETURNING user_id INTO created_user_id;
    INSERT INTO accesslens.auth_sessions(token_sha256, user_id, expires_at)
    VALUES (p_token_sha256, created_user_id, p_expires_at);
    RETURN created_user_id;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.resolve_external_session(p_token_sha256 bytea)
RETURNS TABLE(user_id uuid, email text, display_name text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT user_row.user_id, user_row.email, user_row.display_name
      FROM accesslens.auth_sessions AS session
      JOIN accesslens.workspace_users AS user_row USING (user_id)
     WHERE session.token_sha256 = p_token_sha256
       AND session.revoked_at IS NULL
       AND session.expires_at > clock_timestamp()
$$;

CREATE OR REPLACE FUNCTION accesslens.revoke_external_session(p_token_sha256 bytea)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    UPDATE accesslens.auth_sessions SET revoked_at = clock_timestamp()
     WHERE token_sha256 = p_token_sha256 AND revoked_at IS NULL
$$;

CREATE OR REPLACE FUNCTION accesslens.join_workspace_with_invite(
    p_user_id uuid, p_code_sha256 bytea
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    invite accesslens.workspace_invites%ROWTYPE;
BEGIN
    SELECT * INTO invite FROM accesslens.workspace_invites
     WHERE code_sha256 = p_code_sha256
     FOR UPDATE;
    IF invite.invite_id IS NULL OR invite.revoked_at IS NOT NULL
       OR invite.expires_at <= clock_timestamp() OR invite.use_count >= invite.max_uses THEN
        RAISE EXCEPTION 'invite unavailable';
    END IF;
    INSERT INTO accesslens.workspace_memberships(workspace_id, user_id, role, invited_by)
    VALUES (invite.workspace_id, p_user_id, invite.role, invite.created_by)
    ON CONFLICT (workspace_id, user_id) DO UPDATE
       SET revoked_at = NULL,
           role = EXCLUDED.role,
           joined_at = clock_timestamp(),
           invited_by = EXCLUDED.invited_by;
    UPDATE accesslens.workspace_invites
       SET use_count = use_count + 1 WHERE invite_id = invite.invite_id;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id
    ) VALUES (invite.workspace_id, p_user_id, 'member_joined', p_user_id);
    RETURN invite.workspace_id;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.create_workspace_invite(
    p_workspace_id uuid,
    p_actor_user_id uuid,
    p_code_sha256 bytea,
    p_role text,
    p_expires_at timestamptz,
    p_max_uses integer
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    created_id uuid;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
       OR p_role NOT IN ('admin', 'member')
       OR octet_length(p_code_sha256) <> 32
       OR p_expires_at <= clock_timestamp()
       OR p_expires_at > clock_timestamp() + interval '30 days'
       OR p_max_uses NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'invite cannot be created';
    END IF;
    INSERT INTO accesslens.workspace_invites(
        workspace_id, code_sha256, role, created_by, expires_at, max_uses
    ) VALUES (p_workspace_id, p_code_sha256, p_role, p_actor_user_id, p_expires_at, p_max_uses)
    RETURNING invite_id INTO created_id;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id, details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'invite_created', created_id,
        jsonb_build_object('role', p_role, 'max_uses', p_max_uses)
    );
    RETURN created_id;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.bootstrap_workspace(
    p_name text, p_slug text, p_admin_invite_sha256 bytea, p_expires_at timestamptz
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    created_workspace uuid;
BEGIN
    INSERT INTO accesslens.workspaces(slug, name) VALUES (p_slug, p_name)
    RETURNING workspace_id INTO created_workspace;
    INSERT INTO accesslens.workspace_invites(
        workspace_id, code_sha256, role, expires_at, max_uses
    ) VALUES (created_workspace, p_admin_invite_sha256, 'admin', p_expires_at, 1);
    INSERT INTO accesslens.workspace_audit_events(workspace_id, event_type, details)
    VALUES (created_workspace, 'workspace_created', jsonb_build_object('slug', p_slug));
    RETURN created_workspace;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.create_workspace_policy_draft(
    p_workspace_id uuid,
    p_actor_user_id uuid,
    p_policy_key text,
    p_version_label text,
    p_title text,
    p_body text,
    p_effective_start date,
    p_content_sha256 bytea,
    p_passages jsonb
)
RETURNS TABLE(document_id uuid, version_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    created_document uuid;
    created_version uuid;
    row_item record;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
       OR length(p_body) NOT BETWEEN 1 AND 100000
       OR octet_length(p_content_sha256) <> 32
       OR jsonb_typeof(p_passages) <> 'array'
       OR jsonb_array_length(p_passages) NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'policy draft cannot be created';
    END IF;
    INSERT INTO accesslens.workspace_documents(workspace_id, policy_key, title, created_by)
    VALUES (p_workspace_id, p_policy_key, p_title, p_actor_user_id)
    ON CONFLICT (workspace_id, policy_key) DO NOTHING;
    -- Keep the document-level label stable; a new draft title remains protected
    -- by workspace_versions RLS until that exact version is published/granted.
    SELECT document.document_id INTO created_document
      FROM accesslens.workspace_documents AS document
     WHERE document.workspace_id = p_workspace_id AND document.policy_key = p_policy_key;
    INSERT INTO accesslens.workspace_versions(
        document_id, version_label, title, body_text, content_sha256,
        effective_start, status, created_by
    ) VALUES (
        created_document, p_version_label, p_title, p_body, p_content_sha256,
        p_effective_start, 'draft', p_actor_user_id
    ) RETURNING accesslens.workspace_versions.version_id INTO created_version;
    FOR row_item IN SELECT * FROM jsonb_to_recordset(p_passages) AS p(
        ordinal integer, normalized_text text, start_offset integer, end_offset integer,
        content_sha256 text
    ) LOOP
        INSERT INTO accesslens.workspace_passages(
            version_id, ordinal, normalized_text, start_offset, end_offset, content_sha256
        ) VALUES (
            created_version, row_item.ordinal, row_item.normalized_text,
            row_item.start_offset, row_item.end_offset, decode(row_item.content_sha256, 'hex')
        );
    END LOOP;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id,
        details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'draft_created', created_version,
        jsonb_build_object('document_id', created_document, 'version_label', p_version_label)
    );
    RETURN QUERY SELECT created_document, created_version;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.publish_workspace_policy(
    p_workspace_id uuid,
    p_actor_user_id uuid,
    p_version_id uuid,
    p_user_ids uuid[]
)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    policy accesslens.workspace_versions%ROWTYPE;
    grant_count integer;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
       OR cardinality(p_user_ids) < 1 OR cardinality(p_user_ids) > 100 THEN
        RAISE EXCEPTION 'policy cannot be published';
    END IF;
    SELECT version.* INTO policy
      FROM accesslens.workspace_versions AS version
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE version.version_id = p_version_id
       AND document.workspace_id = p_workspace_id
       AND version.status = 'draft'
     FOR UPDATE OF version;
    IF policy.version_id IS NULL OR EXISTS (
        SELECT 1 FROM unnest(p_user_ids) AS target(user_id)
        WHERE NOT accesslens.is_workspace_member(p_workspace_id, target.user_id)
    ) THEN
        RAISE EXCEPTION 'policy cannot be published';
    END IF;
    IF EXISTS (
        SELECT 1 FROM accesslens.workspace_versions AS old_version
        WHERE old_version.document_id = policy.document_id
          AND old_version.status = 'published'
          AND old_version.effective_end IS NULL
          AND old_version.effective_start >= policy.effective_start
    ) THEN
        RAISE EXCEPTION 'effective date must follow the current version start';
    END IF;
    UPDATE accesslens.workspace_versions
       SET effective_end = policy.effective_start
     WHERE document_id = policy.document_id
       AND status = 'published'
       AND effective_end IS NULL;
    UPDATE accesslens.workspace_versions
       SET status = 'published', published_by = p_actor_user_id,
           published_at = clock_timestamp()
     WHERE version_id = p_version_id;
    INSERT INTO accesslens.workspace_access_grants(version_id, user_id, created_by)
    SELECT p_version_id, target.user_id, p_actor_user_id
      FROM (SELECT DISTINCT unnest(p_user_ids) AS user_id) AS target;
    GET DIAGNOSTICS grant_count = ROW_COUNT;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id, details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'version_published', p_version_id,
        jsonb_build_object('version_label', policy.version_label, 'grant_count', grant_count,
                           'effective_start', policy.effective_start)
    );
    RETURN grant_count;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.add_workspace_version_grant(
    p_workspace_id uuid, p_actor_user_id uuid, p_version_id uuid, p_user_id uuid
)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE created_grant uuid;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
       OR NOT accesslens.is_workspace_member(p_workspace_id, p_user_id)
       OR NOT EXISTS (
           SELECT 1 FROM accesslens.workspace_versions AS version
           JOIN accesslens.workspace_documents AS document USING (document_id)
           WHERE version.version_id = p_version_id
             AND document.workspace_id = p_workspace_id
             AND version.status = 'published'
       ) THEN
        RAISE EXCEPTION 'grant cannot be created';
    END IF;
    INSERT INTO accesslens.workspace_access_grants(version_id, user_id, created_by)
    VALUES (p_version_id, p_user_id, p_actor_user_id)
    RETURNING grant_id INTO created_grant;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id,
        details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'grant_created', created_grant,
        jsonb_build_object('version_id', p_version_id, 'user_id', p_user_id)
    );
    RETURN created_grant;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.revoke_workspace_version_grant(
    p_workspace_id uuid, p_actor_user_id uuid, p_grant_id uuid
)
RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
DECLARE affected_version uuid;
BEGIN
    IF NOT accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id) THEN
        RAISE EXCEPTION 'grant cannot be revoked';
    END IF;
    UPDATE accesslens.workspace_access_grants AS grant_row
       SET revoked_by = p_actor_user_id, revoked_at = clock_timestamp()
      FROM accesslens.workspace_versions AS version
      JOIN accesslens.workspace_documents AS document USING (document_id)
     WHERE grant_row.grant_id = p_grant_id
       AND grant_row.version_id = version.version_id
       AND document.workspace_id = p_workspace_id
       AND grant_row.revoked_at IS NULL
    RETURNING grant_row.version_id INTO affected_version;
    IF affected_version IS NULL THEN
        RETURN false;
    END IF;
    INSERT INTO accesslens.workspace_audit_events(
        workspace_id, actor_user_id, event_type, target_id, details
    ) VALUES (
        p_workspace_id, p_actor_user_id, 'grant_revoked', p_grant_id,
        jsonb_build_object('version_id', affected_version)
    );
    RETURN true;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.list_workspace_members(p_workspace_id uuid, p_actor_user_id uuid)
RETURNS TABLE(user_id uuid, email text, display_name text, role text, joined_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT user_row.user_id, user_row.email, user_row.display_name,
           membership.role, membership.joined_at
      FROM accesslens.workspace_memberships AS membership
      JOIN accesslens.workspace_users AS user_row USING (user_id)
     WHERE membership.workspace_id = p_workspace_id
       AND membership.revoked_at IS NULL
       AND accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
     ORDER BY membership.joined_at, user_row.email
$$;

CREATE OR REPLACE FUNCTION accesslens.list_workspace_grants(p_workspace_id uuid, p_actor_user_id uuid)
RETURNS TABLE(
    grant_id uuid, version_id uuid, user_id uuid, email text, version_label text, title text,
    created_by_email text, created_at timestamptz, revoked_by_email text, revoked_at timestamptz
)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT grant_row.grant_id, grant_row.version_id, grant_row.user_id,
           target.email, version.version_label, version.title,
           creator.email, grant_row.created_at, revoker.email, grant_row.revoked_at
      FROM accesslens.workspace_access_grants AS grant_row
      JOIN accesslens.workspace_versions AS version USING (version_id)
      JOIN accesslens.workspace_documents AS document USING (document_id)
      JOIN accesslens.workspace_users AS target ON target.user_id = grant_row.user_id
      JOIN accesslens.workspace_users AS creator ON creator.user_id = grant_row.created_by
      LEFT JOIN accesslens.workspace_users AS revoker ON revoker.user_id = grant_row.revoked_by
     WHERE document.workspace_id = p_workspace_id
       AND accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
     ORDER BY grant_row.created_at DESC
     LIMIT 500
$$;

CREATE OR REPLACE FUNCTION accesslens.list_workspace_audit(p_workspace_id uuid, p_actor_user_id uuid)
RETURNS TABLE(event_id uuid, actor_email text, event_type text, target_id uuid, details jsonb, occurred_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT event.event_id, actor.email, event.event_type, event.target_id,
           event.details, event.occurred_at
      FROM accesslens.workspace_audit_events AS event
      LEFT JOIN accesslens.workspace_users AS actor ON actor.user_id = event.actor_user_id
     WHERE event.workspace_id = p_workspace_id
       AND accesslens.is_workspace_admin(p_workspace_id, p_actor_user_id)
     ORDER BY event.occurred_at DESC
     LIMIT 200
$$;

CREATE OR REPLACE FUNCTION accesslens.workspace_actor_role(p_workspace_id uuid, p_actor_user_id uuid)
RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
    SELECT role FROM accesslens.workspace_memberships
     WHERE workspace_id = p_workspace_id
       AND user_id = p_actor_user_id
       AND revoked_at IS NULL
$$;

CREATE OR REPLACE FUNCTION accesslens.guard_workspace_version_mutation()
RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, accesslens
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'workspace policy versions are retained';
    END IF;
    IF OLD.status = 'published' THEN
        IF NEW.version_id IS DISTINCT FROM OLD.version_id
           OR NEW.document_id IS DISTINCT FROM OLD.document_id
           OR NEW.version_label IS DISTINCT FROM OLD.version_label
           OR NEW.title IS DISTINCT FROM OLD.title
           OR NEW.body_text IS DISTINCT FROM OLD.body_text
           OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
           OR NEW.effective_start IS DISTINCT FROM OLD.effective_start
           OR NEW.status IS DISTINCT FROM OLD.status
           OR NEW.created_by IS DISTINCT FROM OLD.created_by
           OR NEW.created_at IS DISTINCT FROM OLD.created_at
           OR NEW.published_by IS DISTINCT FROM OLD.published_by
           OR NEW.published_at IS DISTINCT FROM OLD.published_at
           OR (OLD.effective_end IS NOT NULL AND NEW.effective_end IS DISTINCT FROM OLD.effective_end)
           OR (OLD.effective_end IS NULL AND NEW.effective_end IS NOT NULL
               AND NEW.effective_end <= OLD.effective_start) THEN
            RAISE EXCEPTION 'published workspace policy versions are immutable';
        END IF;
    ELSIF OLD.status = 'draft' AND NEW.status = 'published' THEN
        IF NEW.version_id IS DISTINCT FROM OLD.version_id
           OR NEW.document_id IS DISTINCT FROM OLD.document_id
           OR NEW.version_label IS DISTINCT FROM OLD.version_label
           OR NEW.title IS DISTINCT FROM OLD.title
           OR NEW.body_text IS DISTINCT FROM OLD.body_text
           OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
           OR NEW.effective_start IS DISTINCT FROM OLD.effective_start
           OR NEW.created_by IS DISTINCT FROM OLD.created_by
           OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'publishing cannot alter draft content';
        END IF;
    ELSIF NEW.status = 'deleted' THEN
        RAISE EXCEPTION 'workspace versions are revoked through grants';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER workspace_versions_immutable
BEFORE UPDATE OR DELETE ON workspace_versions
FOR EACH ROW EXECUTE FUNCTION accesslens.guard_workspace_version_mutation();

ALTER TABLE workspace_users ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_users FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_users_helper_all ON workspace_users
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER TABLE workspaces ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspaces FORCE ROW LEVEL SECURITY;
CREATE POLICY workspaces_helper_all ON workspaces
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspaces_member_read ON workspaces
    FOR SELECT TO accesslens_runtime
    USING (accesslens.is_workspace_member(workspace_id, accesslens.workspace_context_user()));

ALTER TABLE workspace_memberships ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_memberships FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_memberships_helper_all ON workspace_memberships
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_memberships_self_read ON workspace_memberships
    FOR SELECT TO accesslens_runtime
    USING (user_id = accesslens.workspace_context_user() AND revoked_at IS NULL);

ALTER TABLE workspace_invites ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_invites FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_invites_helper_all ON workspace_invites
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE auth_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY auth_sessions_helper_all ON auth_sessions
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER TABLE workspace_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_documents FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_documents_helper_all ON workspace_documents
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_documents_member_read ON workspace_documents
    FOR SELECT TO accesslens_runtime
    USING (
        workspace_id = accesslens.workspace_context_id()
        AND accesslens.is_workspace_member(workspace_id, accesslens.workspace_context_user())
        AND (
            accesslens.is_workspace_admin(workspace_id, accesslens.workspace_context_user())
            OR EXISTS (
                SELECT 1 FROM accesslens.workspace_versions AS version
                WHERE version.document_id = workspace_documents.document_id
                  AND accesslens.can_read_workspace_version(
                      version.version_id, accesslens.context_as_of()
                  )
            )
        )
    );

ALTER TABLE workspace_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_versions FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_versions_helper_all ON workspace_versions
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_versions_member_read ON workspace_versions
    FOR SELECT TO accesslens_runtime
    USING (
        accesslens.can_read_workspace_version(version_id, accesslens.context_as_of())
        OR (
            status = 'draft'
            AND accesslens.can_manage_workspace_document(workspace_versions.document_id)
        )
    );

ALTER TABLE workspace_access_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_access_grants FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_access_grants_helper_all ON workspace_access_grants
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER TABLE workspace_passages ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_passages FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_passages_helper_all ON workspace_passages
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_passages_member_read ON workspace_passages
    FOR SELECT TO accesslens_runtime
    USING (accesslens.can_read_workspace_version(version_id, accesslens.context_as_of()));

ALTER TABLE workspace_audit_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_audit_events FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_audit_events_helper_all ON workspace_audit_events
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);
CREATE POLICY workspace_audit_events_admin_read ON workspace_audit_events
    FOR SELECT TO accesslens_runtime
    USING (accesslens.can_manage_workspace(workspace_id));

-- The maintainer CLI uses this role to call the narrowly granted bootstrap function.
GRANT USAGE ON SCHEMA accesslens TO accesslens_migrator;

ALTER FUNCTION accesslens.is_workspace_member(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.is_workspace_admin(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.can_read_workspace_version(uuid, date) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.can_manage_workspace(uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.can_manage_workspace_document(uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.complete_external_login(text, text, text, text, bytea, timestamptz) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.resolve_external_session(bytea) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.revoke_external_session(bytea) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.join_workspace_with_invite(uuid, bytea) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.create_workspace_invite(uuid, uuid, bytea, text, timestamptz, integer) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.bootstrap_workspace(text, text, bytea, timestamptz) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.create_workspace_policy_draft(uuid, uuid, text, text, text, text, date, bytea, jsonb) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.publish_workspace_policy(uuid, uuid, uuid, uuid[]) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.add_workspace_version_grant(uuid, uuid, uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.revoke_workspace_version_grant(uuid, uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.list_workspace_members(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.list_workspace_grants(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.list_workspace_audit(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.workspace_actor_role(uuid, uuid) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.guard_workspace_version_mutation() OWNER TO accesslens_policy_owner;

GRANT SELECT, INSERT, UPDATE, DELETE ON workspace_users, workspaces, workspace_memberships,
    workspace_invites, auth_sessions, workspace_documents, workspace_versions,
    workspace_access_grants, workspace_passages, workspace_audit_events
    TO accesslens_policy_owner;
GRANT SELECT ON workspace_users, workspaces, workspace_memberships, workspace_documents,
    workspace_versions, workspace_passages, workspace_audit_events TO accesslens_runtime;

GRANT EXECUTE ON FUNCTION accesslens.workspace_context_user() TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.workspace_context_id() TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.is_workspace_member(uuid, uuid) TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.is_workspace_admin(uuid, uuid) TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.can_read_workspace_version(uuid, date) TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.can_manage_workspace(uuid) TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.can_manage_workspace_document(uuid) TO accesslens_runtime, accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.complete_external_login(text, text, text, text, bytea, timestamptz) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.resolve_external_session(bytea) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.revoke_external_session(bytea) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.join_workspace_with_invite(uuid, bytea) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.create_workspace_invite(uuid, uuid, bytea, text, timestamptz, integer) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.bootstrap_workspace(text, text, bytea, timestamptz) TO accesslens_migrator;
GRANT EXECUTE ON FUNCTION accesslens.create_workspace_policy_draft(uuid, uuid, text, text, text, text, date, bytea, jsonb) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.publish_workspace_policy(uuid, uuid, uuid, uuid[]) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.add_workspace_version_grant(uuid, uuid, uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.revoke_workspace_version_grant(uuid, uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.list_workspace_members(uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.list_workspace_grants(uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.list_workspace_audit(uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.workspace_actor_role(uuid, uuid) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.guard_workspace_version_mutation() TO accesslens_policy_owner;
