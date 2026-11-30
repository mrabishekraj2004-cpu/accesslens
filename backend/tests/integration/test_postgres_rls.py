from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import NAMESPACE_URL, UUID, uuid5

import asyncpg
import pytest
import pytest_asyncio

from accesslens.domain import (
    EVALUATION_DATE,
    AccessSnapshot,
    CitationRef,
    CitationResolution,
    RepositoryError,
    RepositoryFailure,
)
from accesslens.migrate import apply_migrations
from accesslens.models import ProfileId
from accesslens.postgres import PostgresContentRepository, citation_identifier
from accesslens.rate_limit import PostgresQuestionRateLimiter
from accesslens.seed import seed_database
from accesslens.services import citation_ref

RUNTIME_DSN = os.getenv("ACCESSLENS_TEST_RUNTIME_DSN")
MIGRATION_DSN = os.getenv("ACCESSLENS_TEST_MIGRATION_DSN")
DISPOSABLE = os.getenv("ACCESSLENS_TEST_DATABASE_IS_DISPOSABLE") == "1"
pytestmark = [
    pytest.mark.asyncio(loop_scope="module"),
    pytest.mark.skipif(
        not RUNTIME_DSN or not MIGRATION_DSN,
        reason=(
            "requires a migrated and seeded PostgreSQL database plus separate "
            "accesslens_runtime and accesslens_migrator DSNs"
        ),
    ),
]


def stable_id(kind: str, name: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"accesslens-{kind}:{name}")


@asynccontextmanager
async def runtime_connection() -> AsyncIterator[asyncpg.Connection]:
    assert RUNTIME_DSN
    connection = await asyncpg.connect(RUNTIME_DSN)
    try:
        yield connection
    finally:
        await connection.close()


async def set_context(
    connection: asyncpg.Connection, profile: ProfileId, snapshot: AccessSnapshot
) -> None:
    await connection.execute("SELECT set_config('app.demo_profile_id', $1, true)", profile.value)
    await connection.execute(
        "SELECT set_config('app.as_of', $1, true)", EVALUATION_DATE.isoformat()
    )
    await connection.execute(
        "SELECT set_config('app.required_generation', $1, true)", snapshot.generation
    )
    await connection.execute(
        "SELECT set_config('app.security_epoch', $1, true)", str(snapshot.epoch)
    )


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def repository() -> PostgresContentRepository:
    assert RUNTIME_DSN
    repo = PostgresContentRepository(RUNTIME_DSN, min_size=1, max_size=1)
    await repo.open()
    yield repo
    await repo.close()


async def test_runtime_role_is_restricted_and_rls_is_forced(repository) -> None:
    assert repository.authoritative_access
    async with runtime_connection() as connection:
        row = await connection.fetchrow(
            """
            SELECT current_user, role.rolsuper, role.rolbypassrls,
                   pg_has_role(current_user, 'accesslens_owner', 'MEMBER') AS owner_member,
                   pg_has_role(current_user, 'accesslens_migrator', 'MEMBER') AS migrator_member,
                   pg_has_role(current_user, 'accesslens_policy_owner', 'MEMBER') AS policy_member,
                   pg_has_role(current_user, 'accesslens_eval_runner', 'MEMBER') AS eval_member
            FROM pg_catalog.pg_roles AS role WHERE role.rolname = current_user
            """
        )
        assert row["current_user"] == "accesslens_runtime"
        assert not row["rolsuper"] and not row["rolbypassrls"]
        assert not any(
            row[key] for key in ("owner_member", "migrator_member", "policy_member", "eval_member")
        )
        for table in ("document_versions", "version_lifecycle", "passages", "prepared_samples"):
            flags = await connection.fetchrow(
                """
                SELECT relrowsecurity, relforcerowsecurity
                FROM pg_catalog.pg_class WHERE oid = $1::regclass
                """,
                f"accesslens.{table}",
            )
            assert flags["relrowsecurity"] and flags["relforcerowsecurity"]
        can_write_grants = await connection.fetchval(
            "SELECT has_table_privilege(current_user, 'accesslens.access_grants', 'UPDATE')"
        )
        assert not can_write_grants


async def test_migrations_and_fictional_seed_repeat_without_changes() -> None:
    assert MIGRATION_DSN
    assert await apply_migrations(MIGRATION_DSN) == []
    assert await seed_database(MIGRATION_DSN) is False


async def test_shared_rate_limit_is_atomic_across_runtime_instances() -> None:
    assert RUNTIME_DSN
    source_ip = f"rate-limit-{secrets.token_hex(8)}"
    secret = b"integration-test-shared-rate-limit-secret-32-bytes"
    first = PostgresQuestionRateLimiter(RUNTIME_DSN, secret)
    second = PostgresQuestionRateLimiter(RUNTIME_DSN, secret)
    await first.open()
    await second.open()
    try:
        results = await asyncio.gather(
            first.check_question(source_ip),
            first.check_question(source_ip),
            first.check_question(source_ip),
            second.check_question(source_ip),
            second.check_question(source_ip),
            second.check_question(source_ip),
        )
        assert results.count(None) == 5
        blocked = [result for result in results if result is not None]
        assert len(blocked) == 1 and blocked[0] > 0
    finally:
        await first.close()
        await second.close()


async def test_direct_ids_and_search_rows_are_filtered_for_selected_profile(repository) -> None:
    lena = await repository.begin_request(ProfileId.LENA)
    async with runtime_connection() as connection:
        async with connection.transaction():
            await set_context(connection, ProfileId.LENA, lena)
            sales = await connection.fetchrow(
                "SELECT title FROM accesslens.document_versions WHERE version_id = $1",
                stable_id("version", "ver-sales-v3-2"),
            )
            bonus = await connection.fetchrow(
                "SELECT title FROM accesslens.document_versions WHERE version_id = $1",
                stable_id("version", "ver-bonus-v1-0"),
            )
            bonus_document = await connection.fetchrow(
                "SELECT document_id FROM accesslens.documents WHERE document_id = 'DOC-BONUS'"
            )
            bonus_passage = await connection.fetchrow(
                "SELECT normalized_text FROM accesslens.passages WHERE version_id = $1",
                stable_id("version", "ver-bonus-v1-0"),
            )
            assert sales and sales["title"] == "Sales Playbook"
            assert bonus is None and bonus_document is None and bonus_passage is None


async def test_profile_switch_reinitializes_context_and_no_context_denies(repository) -> None:
    lena_snapshot = await repository.begin_request(ProfileId.LENA)
    lena_samples = await repository.list_prepared_samples(ProfileId.LENA, lena_snapshot)
    assert "J3-LENA" in {sample.sample_id for sample in lena_samples}

    theo_snapshot = await repository.begin_request(ProfileId.THEO)
    theo_samples = await repository.list_prepared_samples(ProfileId.THEO, theo_snapshot)
    assert "J2-THEO" in {sample.sample_id for sample in theo_samples}
    assert "J3-LENA" not in {sample.sample_id for sample in theo_samples}

    assert repository._pool is not None
    async with repository._pool.acquire() as connection:
        async with connection.transaction():
            result = await connection.fetchrow(
                "SELECT version_id FROM accesslens.document_versions WHERE version_id = $1",
                stable_id("version", "ver-sales-v3-2"),
            )
            assert result is None


async def test_missing_profile_grant_denies_direct_version_and_passage_ids(repository) -> None:
    snapshot = await repository.begin_request(ProfileId.THEO)
    version_id = stable_id("version", "ver-sales-v3-2")
    async with runtime_connection() as connection:
        async with connection.transaction():
            await set_context(connection, ProfileId.THEO, snapshot)
            can_read = await connection.fetchval(
                "SELECT accesslens.can_read_version($1, $2::uuid, $3)",
                ProfileId.THEO.value,
                version_id,
                EVALUATION_DATE,
            )
            version = await connection.fetchrow(
                "SELECT title FROM accesslens.document_versions WHERE version_id = $1",
                version_id,
            )
            passage = await connection.fetchrow(
                "SELECT normalized_text FROM accesslens.passages WHERE version_id = $1",
                version_id,
            )
    assert can_read is False
    assert version is None and passage is None


async def test_concurrent_profile_requests_do_not_share_transaction_context(repository) -> None:
    async def visible_versions(profile_id: ProfileId) -> tuple[ProfileId, set[str]]:
        snapshot = await repository.begin_request(profile_id)
        rows = await repository.list_accessible_documents(profile_id, EVALUATION_DATE, snapshot)
        return profile_id, {row.version_id for row in rows}

    results = await asyncio.gather(
        *(visible_versions(profile) for _ in range(6) for profile in ProfileId)
    )
    expected = {
        ProfileId.LENA: {
            str(stable_id("version", "ver-sales-v3-2")),
            str(stable_id("version", "ver-travel-v1-3")),
        },
        ProfileId.THEO: {
            str(stable_id("version", "ver-field-v2-1")),
            str(stable_id("version", "ver-travel-v1-3")),
        },
        ProfileId.AMINA: {
            str(stable_id("version", "ver-bonus-v1-0")),
            str(stable_id("version", "ver-travel-v1-3")),
        },
    }
    for profile, result in results:
        assert result == expected[profile]


async def test_prepared_answer_and_exact_citation_recheck_are_profile_scoped(repository) -> None:
    amina_snapshot = await repository.begin_request(ProfileId.AMINA)
    amina_record = await repository.load_prepared_record(
        ProfileId.AMINA, "J3-AMINA", amina_snapshot
    )
    assert amina_record is not None
    assert amina_record.answer.citations[0].title == "Bonus Schedule"
    refs = [citation_ref(item) for item in amina_record.answer.citations]
    await repository.recheck_citations(ProfileId.AMINA, refs, amina_snapshot)
    preview = await repository.resolve_preview(ProfileId.AMINA, refs[0], amina_snapshot)
    assert preview.result == CitationResolution.ALLOWED
    assert preview.citation is not None

    lena_snapshot = await repository.begin_request(ProfileId.LENA)
    hidden = await repository.resolve_preview(ProfileId.LENA, refs[0], lena_snapshot)
    assert hidden.result == CitationResolution.DENIED_OR_UNKNOWN
    assert hidden.citation is None


async def test_retrieval_stemming_finds_the_permitted_bonus_schedule(repository) -> None:
    question = "On what date will bonuses be paid?"
    snapshot = await repository.begin_request(ProfileId.AMINA)
    passages = await repository.search_authorized(
        ProfileId.AMINA, question, EVALUATION_DATE, snapshot
    )
    bonus_version = str(stable_id("version", "ver-bonus-v1-0"))

    assert any(
        passage.citation.version_id == bonus_version and passage.lexical_match_terms >= 2
        for passage in passages
    )


async def test_old_index_and_stale_current_citation_are_rejected(repository) -> None:
    snapshot = await repository.begin_request(ProfileId.LENA)
    bad_snapshot = AccessSnapshot(
        generation=str(UUID(int=0)),
        epoch=snapshot.epoch,
    )
    with pytest.raises(RepositoryError) as stale_generation:
        await repository.search_authorized(
            ProfileId.LENA, "priority support response time", EVALUATION_DATE, bad_snapshot
        )
    assert stale_generation.value.code == RepositoryFailure.ACCESS_STATE_CHANGED

    version_id = str(stable_id("version", "ver-sales-v3-1"))
    passage_id = str(
        stable_id(
            "passage",
            f"{snapshot.generation}:{version_id}:accesslens-seed-whole-document-v1:0",
        )
    )
    text = "For a priority support request, provide an initial response within one business day."
    ref = CitationRef(
        citation_id="",
        version_id=version_id,
        passage_id=passage_id,
        start_offset=0,
        end_offset=len(text),
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        query_date_mode="current",
        as_of=EVALUATION_DATE,
    )
    ref = replace(ref, citation_id=citation_identifier(ref))
    stale = await repository.resolve_preview(ProfileId.LENA, ref, snapshot)
    assert stale.result == CitationResolution.STALE
    assert stale.citation is None


async def test_published_version_payload_is_immutable() -> None:
    assert MIGRATION_DSN
    connection = await asyncpg.connect(MIGRATION_DSN)
    try:
        assert await connection.fetchval("SELECT current_user") == "accesslens_migrator"
        await connection.execute("SET ROLE accesslens_owner")
        with pytest.raises(asyncpg.PostgresError):
            async with connection.transaction():
                await connection.execute(
                    """
                    UPDATE accesslens.document_versions
                    SET title = 'Changed' WHERE version_id = $1
                    """,
                    stable_id("version", "ver-sales-v3-2"),
                )
    finally:
        await connection.close()


async def test_revocation_invalidates_an_inflight_snapshot_before_the_next_read(repository) -> None:
    if not DISPOSABLE:
        pytest.skip(
            "mutates permissions and leaves the database rebuilding; requires a disposable DB"
        )
    assert MIGRATION_DSN
    snapshot = await repository.begin_request(ProfileId.LENA)
    record = await repository.load_prepared_record(ProfileId.LENA, "J1-LENA", snapshot)
    assert record is not None
    refs = [citation_ref(item) for item in record.answer.citations]

    connection = await asyncpg.connect(MIGRATION_DSN)
    try:
        await connection.execute("SET ROLE accesslens_owner")
        await connection.execute(
            """
            UPDATE accesslens.access_grants SET revoked_at = clock_timestamp()
            WHERE version_id = $1 AND profile_id = 'LENA' AND revoked_at IS NULL
            """,
            stable_id("version", "ver-sales-v3-2"),
        )
    finally:
        await connection.close()

    with pytest.raises(RepositoryError) as changed:
        await repository.recheck_citations(ProfileId.LENA, refs, snapshot)
    assert changed.value.code == RepositoryFailure.INDEX_NOT_READY
    with pytest.raises(RepositoryError) as next_request:
        await repository.begin_request(ProfileId.LENA)
    assert next_request.value.code == RepositoryFailure.INDEX_NOT_READY
