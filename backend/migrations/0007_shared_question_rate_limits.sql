SET search_path TO accesslens, pg_catalog, public;

CREATE TABLE question_rate_limits (
    key_digest bytea PRIMARY KEY CHECK (octet_length(key_digest) = 32),
    minute_bucket bigint NOT NULL,
    minute_count smallint NOT NULL CHECK (minute_count BETWEEN 0 AND 20),
    burst_bucket bigint NOT NULL,
    burst_count smallint NOT NULL CHECK (burst_count BETWEEN 0 AND 5),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX question_rate_limits_updated_idx ON question_rate_limits(updated_at);

CREATE OR REPLACE FUNCTION accesslens.consume_question_rate_limit(p_key_digest bytea)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    now_value timestamptz := clock_timestamp();
    now_epoch numeric;
    current_minute bigint;
    current_burst bigint;
    limit_row accesslens.question_rate_limits%ROWTYPE;
    retry_after integer;
BEGIN
    IF p_key_digest IS NULL OR octet_length(p_key_digest) <> 32 THEN
        RAISE EXCEPTION 'invalid rate limit key' USING ERRCODE = '22023';
    END IF;

    now_epoch := extract(epoch FROM now_value);
    current_minute := floor(now_epoch / 60)::bigint;
    current_burst := floor(now_epoch / 10)::bigint;

    INSERT INTO accesslens.question_rate_limits(
        key_digest, minute_bucket, minute_count, burst_bucket, burst_count, updated_at
    ) VALUES (p_key_digest, current_minute, 0, current_burst, 0, now_value)
    ON CONFLICT (key_digest) DO NOTHING;

    SELECT * INTO limit_row
      FROM accesslens.question_rate_limits
     WHERE key_digest = p_key_digest
     FOR UPDATE;

    IF limit_row.minute_bucket <> current_minute THEN
        limit_row.minute_bucket := current_minute;
        limit_row.minute_count := 0;
    END IF;
    IF limit_row.burst_bucket <> current_burst THEN
        limit_row.burst_bucket := current_burst;
        limit_row.burst_count := 0;
    END IF;

    IF limit_row.minute_count >= 20 THEN
        retry_after := GREATEST(
            1, CEIL((current_minute + 1) * 60 - now_epoch)::integer
        );
    ELSIF limit_row.burst_count >= 5 THEN
        retry_after := GREATEST(
            1, CEIL((current_burst + 1) * 10 - now_epoch)::integer
        );
    ELSE
        retry_after := 0;
        limit_row.minute_count := limit_row.minute_count + 1;
        limit_row.burst_count := limit_row.burst_count + 1;
    END IF;

    UPDATE accesslens.question_rate_limits
       SET minute_bucket = limit_row.minute_bucket,
           minute_count = limit_row.minute_count,
           burst_bucket = limit_row.burst_bucket,
           burst_count = limit_row.burst_count,
           updated_at = now_value
     WHERE key_digest = p_key_digest;

    RETURN retry_after;
END
$$;

CREATE OR REPLACE FUNCTION accesslens.prune_question_rate_limits()
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, accesslens
AS $$
DECLARE
    removed integer;
BEGIN
    IF NOT pg_catalog.pg_try_advisory_xact_lock(671235, 912) THEN
        RETURN 0;
    END IF;

    WITH expired AS (
        SELECT key_digest
          FROM accesslens.question_rate_limits
         WHERE updated_at < clock_timestamp() - interval '24 hours'
         ORDER BY updated_at
         FOR UPDATE SKIP LOCKED
         LIMIT 1000
    )
    DELETE FROM accesslens.question_rate_limits AS limits
     USING expired
     WHERE limits.key_digest = expired.key_digest;
    GET DIAGNOSTICS removed = ROW_COUNT;
    RETURN removed;
END
$$;

ALTER TABLE accesslens.question_rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE accesslens.question_rate_limits FORCE ROW LEVEL SECURITY;
CREATE POLICY question_rate_limits_policy_owner_all ON accesslens.question_rate_limits
    FOR ALL TO accesslens_policy_owner USING (true) WITH CHECK (true);

ALTER FUNCTION accesslens.consume_question_rate_limit(bytea) OWNER TO accesslens_policy_owner;
ALTER FUNCTION accesslens.prune_question_rate_limits() OWNER TO accesslens_policy_owner;

REVOKE ALL ON accesslens.question_rate_limits FROM PUBLIC;
REVOKE ALL ON FUNCTION accesslens.consume_question_rate_limit(bytea) FROM PUBLIC;
REVOKE ALL ON FUNCTION accesslens.prune_question_rate_limits() FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON accesslens.question_rate_limits TO accesslens_policy_owner;
GRANT EXECUTE ON FUNCTION accesslens.consume_question_rate_limit(bytea) TO accesslens_runtime;
GRANT EXECUTE ON FUNCTION accesslens.prune_question_rate_limits() TO accesslens_runtime;
