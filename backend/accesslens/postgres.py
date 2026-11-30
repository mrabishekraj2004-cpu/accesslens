from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import asyncpg  # type: ignore[import-untyped]

from .domain import (
    EVALUATION_DATE,
    AccessDecision,
    AccessSnapshot,
    CitationRef,
    CitationResolution,
    ContentRepository,
    PreparedRecord,
    RepositoryError,
    RepositoryFailure,
    RetrievedPassage,
)
from .models import (
    AnswerClaim,
    AnswerProvenance,
    AnswerResponse,
    CitationResponse,
    DemoProfile,
    DocumentSummary,
    DocumentViewResponse,
    PreparedSample,
    ProfileId,
)

SCHEMA = "accesslens"
EMBEDDING_DIMENSIONS = 1536
EMBEDDING_MODEL_ID = "accesslens-fixture-hash-v1"


def fixture_embedding(value: str) -> list[float]:
    """Stable feature hash for the fictional no-key corpus, not a semantic model."""
    features = re.findall(r"[a-z0-9]+", value.casefold())
    features.extend(f"{left}_{right}" for left, right in zip(features, features[1:], strict=False))
    vector = [0.0] * EMBEDDING_DIMENSIONS
    for feature in features:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        slot = int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[slot] += sign
    norm = math.sqrt(sum(component * component for component in vector))
    if norm:
        vector = [component / norm for component in vector]
    return vector


def vector_literal(value: str) -> str:
    return "[" + ",".join(f"{component:.8f}" for component in fixture_embedding(value)) + "]"


def citation_identifier(ref: CitationRef) -> str:
    canonical = "|".join(
        (
            ref.version_id,
            ref.passage_id,
            str(ref.start_offset),
            str(ref.end_offset),
            ref.content_hash,
            ref.query_date_mode,
            ref.as_of.isoformat(),
        )
    )
    return str(uuid5(NAMESPACE_URL, f"accesslens-citation:{canonical}"))


class PostgresContentRepository(ContentRepository):
    """PostgreSQL repository; every content operation runs as the restricted runtime role."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 8,
        command_timeout: float = 5.0,
    ) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._command_timeout = command_timeout
        self._pool: asyncpg.Pool | None = None
        self._verified_runtime_role = False

    @property
    def authoritative_access(self) -> bool:
        return self._verified_runtime_role and self._pool is not None

    async def open(self) -> None:
        if self._pool is not None:
            return
        pool = await asyncpg.create_pool(
            self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=self._command_timeout,
            server_settings={"application_name": "accesslens-api"},
        )
        self._pool = pool
        try:
            async with pool.acquire() as connection:
                role = await connection.fetchrow(
                    """
                    SELECT current_user AS role_name, role.rolsuper, role.rolbypassrls,
                           pg_has_role(
                               current_user, 'accesslens_owner', 'MEMBER'
                           ) AS owner_member,
                           pg_has_role(
                               current_user, 'accesslens_migrator', 'MEMBER'
                           ) AS migrator_member,
                           pg_has_role(
                               current_user, 'accesslens_policy_owner', 'MEMBER'
                           ) AS policy_member,
                           pg_has_role(
                               current_user, 'accesslens_eval_runner', 'MEMBER'
                           ) AS eval_member,
                           EXISTS (
                               SELECT 1
                               FROM pg_catalog.pg_roles AS elevated
                               WHERE (elevated.rolsuper OR elevated.rolbypassrls)
                                 AND pg_has_role(current_user, elevated.rolname, 'MEMBER')
                           ) AS elevated_member,
                           EXISTS (
                               SELECT 1
                               FROM pg_catalog.pg_auth_members AS membership
                               WHERE membership.member = role.oid
                           ) AS has_role_membership
                    FROM pg_catalog.pg_roles AS role
                    WHERE role.rolname = current_user
                    """
                )
                if (
                    role is None
                    or role["role_name"] != "accesslens_runtime"
                    or role["rolsuper"]
                    or role["rolbypassrls"]
                    or role["owner_member"]
                    or role["migrator_member"]
                    or role["policy_member"]
                    or role["eval_member"]
                    or role["elevated_member"]
                    or role["has_role_membership"]
                ):
                    raise RuntimeError(
                        "database DSN must connect as accesslens_runtime "
                        "without elevated role membership"
                    )
                extension = await connection.fetchrow(
                    """
                    SELECT current_setting('server_version_num')::integer AS server_version_num,
                           extension.extversion AS vector_version,
                           namespace.nspname AS vector_schema
                    FROM pg_catalog.pg_extension AS extension
                    JOIN pg_catalog.pg_namespace AS namespace
                      ON namespace.oid = extension.extnamespace
                    WHERE extension.extname = 'vector'
                    """
                )
                if extension is None or _version_tuple(extension["vector_version"]) < (0, 8, 0):
                    raise RuntimeError(
                        "PostgreSQL requires pgvector >= 0.8.0 for strict iterative HNSW scans"
                    )
                if extension["vector_schema"] != "public":
                    raise RuntimeError("AccessLens expects pgvector installed in schema public")
                if extension["server_version_num"] < 150000:
                    raise RuntimeError("AccessLens requires PostgreSQL 15 or newer")
                migration_count = await connection.fetchval(
                    "SELECT count(*) FROM accesslens.schema_migrations"
                )
                if migration_count is None or migration_count < 3:
                    raise RuntimeError("AccessLens database migrations are incomplete")
            self._verified_runtime_role = True
        except Exception:
            await pool.close()
            self._pool = None
            raise

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
        self._pool = None
        self._verified_runtime_role = False

    async def list_profiles(self) -> list[DemoProfile]:
        try:
            async with self._connection() as connection:
                rows = await connection.fetch(
                    """
                    SELECT profile_id, display_name, fictional_role, summary
                    FROM accesslens.demo_profiles
                    WHERE is_active
                    ORDER BY profile_id
                    """
                )
            return [_profile(row) for row in rows]
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def get_profile(self, profile_id: ProfileId) -> DemoProfile | None:
        try:
            async with self._connection() as connection:
                row = await connection.fetchrow(
                    """
                    SELECT profile_id, display_name, fictional_role, summary
                    FROM accesslens.demo_profiles
                    WHERE profile_id = $1 AND is_active
                    """,
                    profile_id.value,
                )
            return _profile(row) if row else None
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def begin_request(self, profile_id: ProfileId) -> AccessSnapshot:
        try:
            async with self._request_context(profile_id, EVALUATION_DATE) as (connection, snapshot):
                await self._assert_snapshot(connection, snapshot)
                return snapshot
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.INDEX_NOT_READY) from error

    async def list_prepared_samples(
        self, profile_id: ProfileId, snapshot: AccessSnapshot
    ) -> list[PreparedSample]:
        try:
            async with self._request_context(profile_id, EVALUATION_DATE, snapshot) as (
                connection,
                _,
            ):
                rows = await connection.fetch(
                    """
                    SELECT sample_id, prompt
                    FROM accesslens.prepared_samples
                    WHERE generation_id = $1::uuid AND profile_id = $2 AND active
                    ORDER BY sample_id
                    """,
                    UUID(snapshot.generation),
                    profile_id.value,
                )
                await self._assert_snapshot(connection, snapshot)
                return [
                    PreparedSample(sample_id=row["sample_id"], prompt=row["prompt"]) for row in rows
                ]
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def load_prepared_record(
        self, profile_id: ProfileId, sample_id: str, snapshot: AccessSnapshot
    ) -> PreparedRecord | None:
        try:
            async with self._request_context(profile_id, EVALUATION_DATE, snapshot) as (
                connection,
                _,
            ):
                row = await connection.fetchrow(
                    """
                    SELECT sample_id, prompt, answer_status, answer_text, claims, fixture_revision
                    FROM accesslens.prepared_samples
                    WHERE generation_id = $1::uuid AND profile_id = $2 AND sample_id = $3 AND active
                    """,
                    UUID(snapshot.generation),
                    profile_id.value,
                    sample_id,
                )
                if row is None:
                    await self._assert_snapshot(connection, snapshot)
                    return None
                citations = await connection.fetch(
                    """
                    SELECT citation.citation_id, citation.version_id, citation.passage_id,
                           citation.start_offset, citation.end_offset, citation.content_sha256,
                           citation.query_date_mode, citation.as_of,
                           passage.normalized_text AS excerpt, version.title, version.version_label,
                           lifecycle.effective_start, lifecycle.effective_end
                    FROM accesslens.prepared_sample_citations AS citation
                    JOIN accesslens.passages AS passage
                      ON passage.generation_id = citation.generation_id
                     AND passage.passage_id = citation.passage_id
                     AND passage.version_id = citation.version_id
                    JOIN accesslens.document_versions AS version
                      ON version.version_id = citation.version_id
                    JOIN accesslens.version_lifecycle AS lifecycle
                      ON lifecycle.version_id = version.version_id
                    WHERE citation.generation_id = $1::uuid
                      AND citation.sample_id = $2 AND citation.profile_id = $3
                    ORDER BY citation.ordinal
                    """,
                    UUID(snapshot.generation),
                    sample_id,
                    profile_id.value,
                )
                answer = AnswerResponse(
                    request_id="prepared-record",
                    status=row["answer_status"],
                    mode="prepared_demo",
                    as_of=EVALUATION_DATE,
                    corpus_generation=snapshot.generation,
                    answer_text=row["answer_text"],
                    claims=_claims(row["claims"]),
                    citations=[_citation(item) for item in citations],
                    provenance=AnswerProvenance(
                        prepared_sample_id=sample_id,
                        fixture_revision=row["fixture_revision"],
                    ),
                )
                await self._assert_snapshot(connection, snapshot)
                return PreparedRecord(
                    sample=PreparedSample(sample_id=sample_id, prompt=row["prompt"]), answer=answer
                )
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def search_authorized(
        self, profile_id: ProfileId, query: str, as_of: date, snapshot: AccessSnapshot
    ) -> list[RetrievedPassage]:
        sql = """
            WITH query_lexemes AS (
                SELECT term
                FROM (
                    SELECT normalized.term, min(source.ordinality) AS first_position
                    FROM regexp_split_to_table($1, '[^[:alnum:]]+')
                         WITH ORDINALITY AS source(word, ordinality)
                    CROSS JOIN LATERAL unnest(
                        tsvector_to_array(to_tsvector('english', source.word))
                    ) AS normalized(term)
                    WHERE source.word <> ''
                    GROUP BY normalized.term
                    ORDER BY first_position
                    LIMIT 64
                ) AS bounded_terms
            ),
            query_terms AS (
                SELECT CASE WHEN count(*) = 0 THEN NULL
                            ELSE to_tsquery(
                                'english', string_agg(quote_literal(term), ' | ')
                            )
                       END AS query
                FROM query_lexemes
            ),
            lexical AS (
                SELECT passage.passage_id, passage.version_id,
                       row_number() OVER (
                           ORDER BY ts_rank_cd(
                               passage.search_vector, query_terms.query
                           ) DESC, passage.passage_id
                       ) AS rank
                FROM accesslens.passages AS passage CROSS JOIN query_terms
                WHERE passage.generation_id = $2::uuid
                  AND query_terms.query IS NOT NULL
                  AND passage.search_vector @@ query_terms.query
                ORDER BY ts_rank_cd(
                    passage.search_vector, query_terms.query
                ) DESC, passage.passage_id
                LIMIT 20
            ),
            lexical_counts AS (
                SELECT passage.passage_id, count(*)::integer AS matched_terms
                FROM accesslens.passages AS passage
                CROSS JOIN query_lexemes AS lexeme
                WHERE passage.generation_id = $2::uuid
                  AND passage.search_vector @@ plainto_tsquery('english', lexeme.term)
                GROUP BY passage.passage_id
            ),
            semantic AS (
                SELECT passage.passage_id, passage.version_id,
                       row_number() OVER (ORDER BY passage.embedding <=> $3::text::public.vector,
                                                  passage.passage_id) AS rank
                FROM accesslens.passages AS passage
                WHERE passage.generation_id = $2::uuid
                ORDER BY passage.embedding <=> $3::text::public.vector, passage.passage_id
                LIMIT 20
            ),
            ranks AS (
                SELECT passage_id, version_id, 1.0 / (60.0 + rank) AS score, true AS lexical_hit
                FROM lexical
                UNION ALL
                SELECT passage_id, version_id, 1.0 / (60.0 + rank) AS score, false AS lexical_hit
                FROM semantic
            ),
            fused AS (
                SELECT passage_id, version_id, sum(score) AS score,
                       bool_or(lexical_hit) AS lexical_hit
                FROM ranks GROUP BY passage_id, version_id
            )
            SELECT passage.passage_id, passage.version_id, passage.normalized_text,
                   passage.start_offset, passage.end_offset, passage.content_sha256,
                   1.0 - (passage.embedding <=> $3::text::public.vector) AS vector_similarity,
                   coalesce(lexical_counts.matched_terms, 0) AS lexical_match_terms,
                   fused.lexical_hit, version.title, version.version_label,
                   lifecycle.effective_start, lifecycle.effective_end
            FROM fused
            JOIN accesslens.passages AS passage
              ON passage.passage_id = fused.passage_id
             AND passage.version_id = fused.version_id
             AND passage.generation_id = $2::uuid
            JOIN accesslens.document_versions AS version
              ON version.version_id = passage.version_id
            LEFT JOIN lexical_counts ON lexical_counts.passage_id = passage.passage_id
            JOIN accesslens.version_lifecycle AS lifecycle
              ON lifecycle.version_id = version.version_id
            ORDER BY fused.score DESC, passage.passage_id
            LIMIT 5
        """
        try:
            async with self._request_context(profile_id, as_of, snapshot) as (connection, _):
                await connection.execute("SET LOCAL hnsw.ef_search = '100'")
                await connection.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")
                rows = await connection.fetch(
                    sql,
                    query,
                    UUID(snapshot.generation),
                    vector_literal(query),
                )
                await self._assert_snapshot(connection, snapshot)
                results: list[RetrievedPassage] = []
                for row in rows:
                    passage_text = row["normalized_text"]
                    start = row["start_offset"]
                    end = row["end_offset"]
                    digest = bytes(row["content_sha256"]).hex()
                    ref = CitationRef(
                        citation_id="pending",
                        version_id=str(row["version_id"]),
                        passage_id=str(row["passage_id"]),
                        start_offset=start,
                        end_offset=end,
                        content_hash=digest,
                        query_date_mode="historical" if as_of < EVALUATION_DATE else "current",
                        as_of=as_of,
                    )
                    citation = CitationResponse(
                        citation_id=citation_identifier(ref),
                        version_id=ref.version_id,
                        passage_id=ref.passage_id,
                        start_offset=start,
                        end_offset=end,
                        content_hash=digest,
                        query_date_mode=_query_date_mode(ref.query_date_mode),
                        as_of=as_of,
                        title=row["title"],
                        version_label=row["version_label"],
                        effective_start=row["effective_start"],
                        effective_end=row["effective_end"],
                        excerpt=passage_text,
                    )
                    results.append(
                        RetrievedPassage(
                            citation=citation,
                            lexical_match_terms=int(row["lexical_match_terms"]),
                            vector_similarity=float(row["vector_similarity"]),
                            exact_phrase=query.casefold().strip() in passage_text.casefold(),
                        )
                    )
                return results
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def recheck_citations(
        self, profile_id: ProfileId, citations: list[CitationRef], snapshot: AccessSnapshot
    ) -> None:
        as_of = citations[0].as_of if citations else EVALUATION_DATE
        if any(citation.as_of != as_of for citation in citations):
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
        try:
            async with self._request_context(profile_id, as_of, snapshot) as (connection, _):
                for citation in citations:
                    if citation.citation_id != citation_identifier(citation):
                        raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
                    row = await connection.fetchrow(
                        """
                        SELECT passage.passage_id
                        FROM accesslens.passages AS passage
                        JOIN accesslens.version_lifecycle AS lifecycle
                          ON lifecycle.version_id = passage.version_id
                        WHERE passage.generation_id = $1::uuid
                          AND passage.passage_id = $2::uuid
                          AND passage.version_id = $3::uuid
                          AND passage.start_offset = $4 AND passage.end_offset = $5
                          AND passage.content_sha256 = $6
                          AND lifecycle.effective_start <= $7
                          AND (lifecycle.effective_end IS NULL OR $7 < lifecycle.effective_end)
                        """,
                        UUID(snapshot.generation),
                        _as_uuid(citation.passage_id),
                        _as_uuid(citation.version_id),
                        citation.start_offset,
                        citation.end_offset,
                        bytes.fromhex(citation.content_hash),
                        citation.as_of,
                    )
                    if row is None:
                        raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
                await self._assert_snapshot(connection, snapshot)
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED) from error

    async def resolve_preview(
        self, profile_id: ProfileId, citation: CitationRef, snapshot: AccessSnapshot
    ) -> AccessDecision:
        try:
            version_uuid = UUID(citation.version_id)
            passage_uuid = UUID(citation.passage_id)
        except ValueError:
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        try:
            async with self._request_context(profile_id, citation.as_of, snapshot) as (
                connection,
                _,
            ):
                status = await connection.fetchval(
                    "SELECT accesslens.resolve_citation_access($1, $2::uuid, $3, $4)",
                    profile_id.value,
                    version_uuid,
                    citation.as_of,
                    citation.query_date_mode,
                )
                if status == "stale":
                    return AccessDecision(CitationResolution.STALE)
                if status != "allowed" or citation.citation_id != citation_identifier(citation):
                    return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
                row = await connection.fetchrow(
                    """
                    SELECT passage.passage_id, passage.version_id, passage.start_offset,
                           passage.end_offset, passage.content_sha256, passage.normalized_text,
                           version.title, version.version_label,
                           lifecycle.effective_start, lifecycle.effective_end
                    FROM accesslens.passages AS passage
                    JOIN accesslens.document_versions AS version
                      ON version.version_id = passage.version_id
                    JOIN accesslens.version_lifecycle AS lifecycle
                      ON lifecycle.version_id = version.version_id
                    WHERE passage.generation_id = $1::uuid
                      AND passage.passage_id = $2::uuid AND passage.version_id = $3::uuid
                    """,
                    UUID(snapshot.generation),
                    passage_uuid,
                    version_uuid,
                )
                if row is None or not _citation_row_matches(row, citation):
                    return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
                await self._assert_snapshot(connection, snapshot)
                return AccessDecision(CitationResolution.ALLOWED, _citation(row, citation))
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def list_accessible_documents(
        self, profile_id: ProfileId, as_of: date, snapshot: AccessSnapshot
    ) -> list[DocumentSummary]:
        try:
            async with self._request_context(profile_id, as_of, snapshot) as (connection, _):
                rows = await connection.fetch(
                    """
                    SELECT version.document_id, version.version_id, version.title,
                           version.version_label, lifecycle.effective_start, lifecycle.effective_end
                    FROM accesslens.document_versions AS version
                    JOIN accesslens.version_lifecycle AS lifecycle USING (version_id)
                    WHERE lifecycle.effective_start <= $1
                      AND (lifecycle.effective_end IS NULL OR $1 < lifecycle.effective_end)
                    ORDER BY version.document_id, version.version_label
                    """,
                    as_of,
                )
                await self._assert_snapshot(connection, snapshot)
                return [
                    DocumentSummary(
                        document_id=row["document_id"],
                        version_id=str(row["version_id"]),
                        title=row["title"],
                        version_label=row["version_label"],
                        effective_start=row["effective_start"],
                        effective_end=row["effective_end"],
                    )
                    for row in rows
                ]
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    async def view_accessible_document(
        self, profile_id: ProfileId, version_id: str, as_of: date, snapshot: AccessSnapshot
    ) -> DocumentViewResponse | None:
        try:
            version_uuid = UUID(version_id)
        except ValueError:
            return None
        try:
            async with self._request_context(profile_id, as_of, snapshot) as (connection, _):
                row = await connection.fetchrow(
                    """
                    SELECT version.document_id, version.version_id, version.title,
                           version.version_label, version.normalized_text,
                           lifecycle.effective_start, lifecycle.effective_end
                    FROM accesslens.document_versions AS version
                    JOIN accesslens.version_lifecycle AS lifecycle USING (version_id)
                    WHERE version.version_id = $1::uuid
                      AND lifecycle.effective_start <= $2
                      AND (lifecycle.effective_end IS NULL OR $2 < lifecycle.effective_end)
                    """,
                    version_uuid,
                    as_of,
                )
                await self._assert_snapshot(connection, snapshot)
                if row is None:
                    return None
                return DocumentViewResponse(
                    document_id=row["document_id"],
                    version_id=str(row["version_id"]),
                    title=row["title"],
                    version_label=row["version_label"],
                    effective_start=row["effective_start"],
                    effective_end=row["effective_end"],
                    as_of=as_of,
                    historical=as_of < EVALUATION_DATE,
                    content=row["normalized_text"],
                )
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[asyncpg.Connection]:
        if self._pool is None:
            raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)
        async with self._pool.acquire() as connection:
            yield connection

    @asynccontextmanager
    async def _request_context(
        self,
        profile_id: ProfileId,
        as_of: date,
        expected: AccessSnapshot | None = None,
    ) -> AsyncIterator[tuple[asyncpg.Connection, AccessSnapshot]]:
        if self._pool is None or not self._verified_runtime_role:
            raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)
        try:
            async with self._pool.acquire() as connection:
                async with connection.transaction(isolation="read_committed"):
                    active_profile = await connection.fetchval(
                        """SELECT is_active FROM accesslens.demo_profiles WHERE profile_id = $1""",
                        profile_id.value,
                    )
                    state = await connection.fetchrow(
                        """
                        SELECT required_generation, active_generation, security_epoch, state
                        FROM accesslens.search_state WHERE singleton
                        """
                    )
                    if not active_profile:
                        raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
                    if (
                        state is None
                        or state["state"] != "ready"
                        or state["required_generation"] is None
                        or state["active_generation"] != state["required_generation"]
                    ):
                        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)
                    snapshot = AccessSnapshot(
                        generation=str(state["required_generation"]), epoch=state["security_epoch"]
                    )
                    if expected is not None and snapshot != expected:
                        raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
                    await connection.execute(
                        "SELECT set_config('app.demo_profile_id', $1, true)", profile_id.value
                    )
                    await connection.execute(
                        "SELECT set_config('app.as_of', $1, true)", as_of.isoformat()
                    )
                    await connection.execute(
                        "SELECT set_config('app.required_generation', $1, true)",
                        snapshot.generation,
                    )
                    await connection.execute(
                        "SELECT set_config('app.security_epoch', $1, true)", str(snapshot.epoch)
                    )
                    yield connection, snapshot
        except RepositoryError:
            raise
        except asyncpg.PostgresError as error:
            raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE) from error

    @staticmethod
    async def _assert_snapshot(connection: asyncpg.Connection, expected: AccessSnapshot) -> None:
        state = await connection.fetchrow(
            """
            SELECT required_generation, active_generation, security_epoch, state
            FROM accesslens.search_state WHERE singleton
            """
        )
        if (
            state is None
            or state["state"] != "ready"
            or state["required_generation"] is None
            or state["required_generation"] != state["active_generation"]
            or str(state["required_generation"]) != expected.generation
            or state["security_epoch"] != expected.epoch
        ):
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)


def _profile(row: asyncpg.Record) -> DemoProfile:
    return DemoProfile(
        profile_id=ProfileId(row["profile_id"]),
        label=row["display_name"],
        role=row["fictional_role"],
        summary=row["summary"],
    )


def _citation(row: asyncpg.Record, expected: CitationRef | None = None) -> CitationResponse:
    digest = bytes(row["content_sha256"]).hex()
    ref = expected or CitationRef(
        citation_id=str(row["citation_id"]),
        version_id=str(row["version_id"]),
        passage_id=str(row["passage_id"]),
        start_offset=row["start_offset"],
        end_offset=row["end_offset"],
        content_hash=digest,
        query_date_mode=_query_date_mode(row["query_date_mode"]),
        as_of=row["as_of"],
    )
    return CitationResponse(
        citation_id=citation_identifier(ref),
        version_id=ref.version_id,
        passage_id=ref.passage_id,
        start_offset=ref.start_offset,
        end_offset=ref.end_offset,
        content_hash=digest,
        query_date_mode=_query_date_mode(ref.query_date_mode),
        as_of=ref.as_of,
        title=row["title"],
        version_label=row["version_label"],
        effective_start=row["effective_start"],
        effective_end=row["effective_end"],
        excerpt=row["excerpt"] if "excerpt" in row.keys() else row["normalized_text"],
    )


def _citation_row_matches(row: asyncpg.Record, citation: CitationRef) -> bool:
    return (
        str(row["passage_id"]) == citation.passage_id
        and str(row["version_id"]) == citation.version_id
        and row["start_offset"] == citation.start_offset
        and row["end_offset"] == citation.end_offset
        and bytes(row["content_sha256"]).hex() == citation.content_hash
        and len(row["normalized_text"]) == citation.end_offset - citation.start_offset
    )


def _json_value(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def _claims(value: object) -> list[AnswerClaim]:
    decoded = _json_value(value)
    if not isinstance(decoded, list):
        raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE)
    return [AnswerClaim.model_validate(item) for item in decoded]


def _query_date_mode(value: object) -> Literal["current", "historical"]:
    if value not in {"current", "historical"}:
        raise RepositoryError(RepositoryFailure.RETRIEVAL_UNAVAILABLE)
    return cast(Literal["current", "historical"], value)


def _version_tuple(value: str) -> tuple[int, int, int]:
    parts = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", value)
    if parts is None:
        return (0, 0, 0)
    return tuple(int(part or 0) for part in parts.groups())  # type: ignore[return-value]


def _as_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (TypeError, ValueError) as error:
        raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED) from error
