-- Run once as a database administrator. No password is embedded here.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        RAISE EXCEPTION 'pgvector is not installed on this PostgreSQL server; install pgvector before AccessLens migrations';
    END IF;
END
$$;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

DO $$
DECLARE
    vector_version text;
    vector_schema text;
BEGIN
    SELECT extension.extversion, namespace.nspname
      INTO vector_version, vector_schema
      FROM pg_extension AS extension
      JOIN pg_namespace AS namespace ON namespace.oid = extension.extnamespace
     WHERE extension.extname = 'vector';
    IF vector_version IS NULL OR string_to_array(vector_version, '.')::integer[] < ARRAY[0, 8, 0] THEN
        RAISE EXCEPTION 'AccessLens requires pgvector >= 0.8.0 for strict iterative HNSW scans; installed version is %', vector_version;
    END IF;
    IF vector_schema <> 'public' THEN
        RAISE EXCEPTION 'AccessLens migrations expect pgvector in schema public; found %', vector_schema;
    END IF;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'accesslens_owner') THEN
        EXECUTE 'CREATE ROLE accesslens_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'accesslens_policy_owner') THEN
        EXECUTE 'CREATE ROLE accesslens_policy_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'accesslens_runtime') THEN
        EXECUTE 'CREATE ROLE accesslens_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'accesslens_migrator') THEN
        EXECUTE 'CREATE ROLE accesslens_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'accesslens_eval_runner') THEN
        EXECUTE 'CREATE ROLE accesslens_eval_runner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS';
    END IF;
END
$$;

ALTER ROLE accesslens_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
ALTER ROLE accesslens_policy_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
ALTER ROLE accesslens_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
ALTER ROLE accesslens_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
ALTER ROLE accesslens_eval_runner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;

CREATE SCHEMA IF NOT EXISTS accesslens AUTHORIZATION accesslens_owner;
ALTER SCHEMA accesslens OWNER TO accesslens_owner;
DO $$
BEGIN
    EXECUTE format(
        'GRANT CONNECT, TEMPORARY ON DATABASE %I TO accesslens_runtime, accesslens_migrator',
        current_database()
    );
    -- Migrations run after SET ROLE accesslens_owner, but the migrator first
    -- connects as itself and must be allowed to create that schema role's
    -- migration ledger. PostgreSQL 15+ no longer grants CREATE on the public
    -- schema by default, so keep the capability explicit and database-scoped.
    EXECUTE format(
        'GRANT CREATE ON DATABASE %I TO accesslens_owner, accesslens_migrator',
        current_database()
    );
END
$$;

GRANT accesslens_owner, accesslens_policy_owner, accesslens_eval_runner TO accesslens_migrator;
GRANT accesslens_policy_owner TO accesslens_owner;
REVOKE accesslens_owner, accesslens_policy_owner, accesslens_eval_runner FROM accesslens_runtime;

-- Set database passwords or IAM authentication outside this file. The runtime
-- role must receive no membership in owner, migrator, policy, or eval roles.
