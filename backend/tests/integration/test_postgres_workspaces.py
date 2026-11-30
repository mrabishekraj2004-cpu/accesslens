from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import asyncpg
import pytest

from accesslens.errors import AccessLensError
from accesslens.workspaces import PostgresWorkspaceRepository

RUNTIME_DSN = os.getenv("ACCESSLENS_TEST_RUNTIME_DSN")
MIGRATION_DSN = os.getenv("ACCESSLENS_TEST_MIGRATION_DSN")
pytestmark = pytest.mark.skipif(
    not RUNTIME_DSN or not MIGRATION_DSN,
    reason="requires the restricted runtime and migrator PostgreSQL test roles",
)


async def _login(
    repository: PostgresWorkspaceRepository, email: str, display_name: str
) -> tuple[str, str]:
    session_token = secrets.token_urlsafe(32)
    principal = await repository.complete_login(
        "https://identity.accesslens.test",
        secrets.token_urlsafe(24),
        email,
        display_name,
        session_token,
        datetime.now(UTC) + timedelta(hours=1),
    )
    return principal.user_id, session_token


@pytest.mark.asyncio
async def test_workspace_rls_versioning_revoke_and_audit_on_runtime_role() -> None:
    assert RUNTIME_DSN and MIGRATION_DSN
    suffix = secrets.token_hex(6)
    admin_email = f"admin-{suffix}@example.test"
    member_email = f"member-{suffix}@example.test"
    outsider_email = f"outsider-{suffix}@example.test"
    admin_invite = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=2)

    migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
    try:
        role_name = await migrator.fetchval("SELECT current_user")
        assert role_name == "accesslens_migrator"
        workspace_id = str(
            await migrator.fetchval(
                "SELECT accesslens.bootstrap_workspace($1, $2, $3, $4)",
                "AccessLens CI workspace",
                f"accesslens-ci-{suffix}",
                hashlib.sha256(admin_invite.encode()).digest(),
                expires,
            )
        )
    finally:
        await migrator.close()

    repository = PostgresWorkspaceRepository(RUNTIME_DSN, min_size=1, max_size=1)
    await repository.open()
    try:
        admin_id, _ = await _login(repository, admin_email, "CI Admin")
        member_id, _ = await _login(repository, member_email, "CI Member")
        outsider_id, _ = await _login(repository, outsider_email, "CI Outsider")

        assert await repository.join_workspace(admin_id, admin_invite) == workspace_id
        invite_code = secrets.token_urlsafe(32)
        await repository.create_invite(
            workspace_id,
            admin_id,
            invite_code,
            "member",
            datetime.now(UTC) + timedelta(days=1),
            1,
        )
        assert await repository.join_workspace(member_id, invite_code) == workspace_id
        assert await repository.require_member(workspace_id, admin_id) == "admin"
        assert await repository.require_member(workspace_id, member_id) == "member"
        assert await repository.require_member(workspace_id, outsider_id) is None

        document_id, version_one = await repository.create_draft(
            workspace_id,
            admin_id,
            "travel-policy",
            "v1",
            "Travel Policy",
            "Fictional Northstar Robotics travel rule. Meal allowance is $55 per day. "
            "This is version one.",
            date(2020, 1, 1),
        )
        assert document_id
        await repository.publish(workspace_id, admin_id, version_one, [admin_id])
        await repository.rebuild_index(workspace_id, admin_id)

        # No grant means direct version, passage, list, and citation paths return no data.
        assert (
            await repository.view_document(workspace_id, member_id, version_one, date(2021, 1, 1))
            is None
        )
        runtime = await asyncpg.connect(RUNTIME_DSN)
        try:
            async with runtime.transaction():
                await runtime.execute(
                    "SELECT set_config('app.workspace_user_id', $1, true)", member_id
                )
                await runtime.execute(
                    "SELECT set_config('app.workspace_id', $1, true)", workspace_id
                )
                await runtime.execute("SELECT set_config('app.as_of', $1, true)", "2021-01-01")
                assert (
                    await runtime.fetchrow(
                        "SELECT body_text FROM accesslens.workspace_versions WHERE version_id=$1",
                        version_one,
                    )
                    is None
                )
                assert (
                    await runtime.fetchrow(
                        """SELECT normalized_text
                             FROM accesslens.workspace_passages
                            WHERE version_id=$1""",
                        version_one,
                    )
                    is None
                )
        finally:
            await runtime.close()

        grant_one = await repository.add_grant(workspace_id, admin_id, version_one, member_id)
        await repository.rebuild_index(workspace_id, admin_id)
        historical_date = date(2021, 1, 1)
        old_passages = await repository.search(
            workspace_id, member_id, "meal allowance version one", historical_date
        )
        assert old_passages
        old_citation = old_passages[0].citation
        assert old_citation.version_id == version_one
        assert await repository.recheck_citations(
            workspace_id, member_id, [old_citation], historical_date
        )
        old_view = await repository.view_document(
            workspace_id, member_id, version_one, historical_date
        )
        assert old_view is not None and "version one" in old_view.content
        old_preview = await repository.preview(
            workspace_id,
            member_id,
            version_one,
            old_citation.passage_id,
            old_citation.content_hash,
            historical_date,
        )
        assert old_preview is not None and old_preview.citation_id == old_citation.citation_id

        current_date = date.today()
        _, version_two = await repository.create_draft(
            workspace_id,
            admin_id,
            "travel-policy",
            "v2",
            "Restricted Draft Title",
            "Fictional Northstar Robotics revised travel rule. Meal allowance is $80 per day. "
            "This is the revised current policy.",
            current_date,
        )
        member_connection = await asyncpg.connect(RUNTIME_DSN)
        try:
            async with member_connection.transaction():
                await member_connection.execute(
                    "SELECT set_config('app.workspace_user_id', $1, true)", member_id
                )
                await member_connection.execute(
                    "SELECT set_config('app.workspace_id', $1, true)", workspace_id
                )
                await member_connection.execute(
                    "SELECT set_config('app.as_of', $1, true)", current_date.isoformat()
                )
                visible_document = await member_connection.fetchval(
                    "SELECT title FROM accesslens.workspace_documents WHERE document_id=$1",
                    document_id,
                )
                restricted_draft = await member_connection.fetchval(
                    "SELECT title FROM accesslens.workspace_versions WHERE version_id=$1",
                    version_two,
                )
                assert visible_document == "Travel Policy"
                assert restricted_draft is None
        finally:
            await member_connection.close()
        await repository.publish(workspace_id, admin_id, version_two, [admin_id, member_id])
        await repository.rebuild_index(workspace_id, admin_id)
        current_passages = await repository.search(
            workspace_id, member_id, "revised meal allowance current", current_date
        )
        assert current_passages
        assert current_passages[0].citation.version_id == version_two
        assert "$80" in current_passages[0].citation.excerpt
        assert current_passages[0].citation.title == "Restricted Draft Title"

        assert await repository.revoke_grant(workspace_id, admin_id, grant_one)
        assert (
            await repository.view_document(workspace_id, member_id, version_one, historical_date)
            is None
        )
        assert (
            await repository.preview(
                workspace_id,
                member_id,
                version_one,
                old_citation.passage_id,
                old_citation.content_hash,
                historical_date,
            )
            is None
        )
        assert not await repository.recheck_citations(
            workspace_id, member_id, [old_citation], historical_date
        )
        with pytest.raises(AccessLensError, match="INDEX_NOT_READY"):
            await repository.search(
                workspace_id, member_id, "meal allowance version one", historical_date
            )
        await repository.rebuild_index(workspace_id, admin_id)
        assert await repository.search(
            workspace_id, member_id, "meal allowance version one", historical_date
        ) == []
        assert (
            await repository.view_document(workspace_id, member_id, version_two, current_date)
            is not None
        )

        events = await repository.audit(workspace_id, admin_id)
        publish_events = [event for event in events if event.event_type == "version_published"]
        revoke_events = [event for event in events if event.event_type == "grant_revoked"]
        assert len(publish_events) == 2
        assert all(
            event.actor_email == admin_email and event.occurred_at for event in publish_events
        )
        assert any(
            event.actor_email == admin_email and event.target_id == grant_one and event.occurred_at
            for event in revoke_events
        )

        # One-connection pooling must reset the prior request's transaction-local identity.
        assert repository._pool is not None
        async with repository._pool.acquire() as pooled:
            assert (
                await pooled.fetchval(
                    "SELECT NULLIF(current_setting('app.workspace_user_id', true), '')"
                )
                is None
            )
        assert await repository.list_documents(workspace_id, outsider_id, current_date) == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_workspace_isolation_for_direct_ids_and_citations_on_runtime_role() -> None:
    """A valid member in one workspace cannot address content from another."""
    assert RUNTIME_DSN and MIGRATION_DSN
    suffix = secrets.token_hex(6)
    expires = datetime.now(UTC) + timedelta(days=2)
    workspace_invites = {
        label: secrets.token_urlsafe(32) for label in ("alpha", "bravo")
    }

    migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
    try:
        assert await migrator.fetchval("SELECT current_user") == "accesslens_migrator"
        workspace_ids: dict[str, str] = {}
        for label, invite in workspace_invites.items():
            workspace_ids[label] = str(
                await migrator.fetchval(
                    "SELECT accesslens.bootstrap_workspace($1, $2, $3, $4)",
                    f"Workspace {label.title()} isolation test",
                    f"accesslens-{label}-{suffix}",
                    hashlib.sha256(invite.encode()).digest(),
                    expires,
                )
            )
    finally:
        await migrator.close()

    repository = PostgresWorkspaceRepository(RUNTIME_DSN, min_size=1, max_size=1)
    await repository.open()
    try:
        principals: dict[str, str] = {}
        for label in ("alpha", "bravo"):
            email = f"admin-{label}-{suffix}@example.test"
            principals[label], _ = await _login(
                repository, email, f"Workspace {label.title()} Admin"
            )
            assert (
                await repository.join_workspace(
                    principals[label], workspace_invites[label]
                )
                == workspace_ids[label]
            )

        versions: dict[str, str] = {}
        for label, allowance in (("alpha", "$41"), ("bravo", "$97")):
            _, versions[label] = await repository.create_draft(
                workspace_ids[label],
                principals[label],
                "travel-policy",
                "v1",
                f"{label.title()} Restricted Policy Title",
                f"Workspace {label.title()} private travel allowance is {allowance} per day. "
                f"Marker {label.upper()}-{suffix} is confidential.",
                date(2020, 1, 1),
            )
            await repository.publish(
                workspace_ids[label], principals[label], versions[label], [principals[label]]
            )
            await repository.rebuild_index(workspace_ids[label], principals[label])

        as_of = date(2027, 2, 1)
        alpha_citations = await repository.search(
            workspace_ids["alpha"],
            principals["alpha"],
            "private travel allowance",
            as_of,
        )
        bravo_citations = await repository.search(
            workspace_ids["bravo"],
            principals["bravo"],
            "private travel allowance",
            as_of,
        )
        assert alpha_citations and bravo_citations
        alpha_citation = alpha_citations[0].citation
        bravo_citation = bravo_citations[0].citation
        assert alpha_citation.version_id == versions["alpha"]
        assert bravo_citation.version_id == versions["bravo"]

        alpha_user = principals["alpha"]
        alpha_workspace = workspace_ids["alpha"]
        bravo_workspace = workspace_ids["bravo"]
        bravo_version = versions["bravo"]
        assert await repository.require_member(bravo_workspace, alpha_user) is None
        assert await repository.list_documents(bravo_workspace, alpha_user, as_of) == []
        assert await repository.list_documents(alpha_workspace, alpha_user, as_of)
        assert await repository.view_document(
            alpha_workspace, alpha_user, bravo_version, as_of
        ) is None
        assert await repository.view_document(
            bravo_workspace, alpha_user, bravo_version, as_of
        ) is None
        assert await repository.search(
            alpha_workspace, alpha_user, f"BRAVO {suffix}", as_of
        ) == []
        assert not await repository.recheck_citations(
            alpha_workspace, alpha_user, [bravo_citation], as_of
        )
        assert await repository.preview(
            alpha_workspace,
            alpha_user,
            bravo_citation.version_id,
            bravo_citation.passage_id,
            bravo_citation.content_hash,
            as_of,
        ) is None

        # Also address the exact IDs through SQL under the restricted role.
        connection = await asyncpg.connect(RUNTIME_DSN)
        try:
            async with connection.transaction():
                await connection.execute(
                    "SELECT set_config('app.workspace_user_id', $1, true)", alpha_user
                )
                await connection.execute(
                    "SELECT set_config('app.workspace_id', $1, true)", alpha_workspace
                )
                await connection.execute(
                    "SELECT set_config('app.as_of', $1, true)", as_of.isoformat()
                )
                assert await connection.fetchrow(
                    "SELECT title FROM accesslens.workspace_versions WHERE version_id=$1",
                    bravo_version,
                ) is None
                assert await connection.fetchrow(
                    "SELECT normalized_text FROM accesslens.workspace_passages WHERE passage_id=$1",
                    bravo_citation.passage_id,
                ) is None
                assert await connection.fetchrow(
                    "SELECT generation FROM accesslens.workspace_search_entries "
                    "WHERE passage_id=$1",
                    bravo_citation.passage_id,
                ) is None
        finally:
            await connection.close()
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_failed_index_refresh_after_revocation_pauses_and_recovers() -> None:
    """A stale/failed workspace search generation is never used for an answer."""
    assert RUNTIME_DSN and MIGRATION_DSN
    suffix = secrets.token_hex(6)
    admin_invite = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=2)
    migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
    try:
        workspace_id = str(
            await migrator.fetchval(
                "SELECT accesslens.bootstrap_workspace($1, $2, $3, $4)",
                "AccessLens index recovery drill",
                f"accesslens-recovery-{suffix}",
                hashlib.sha256(admin_invite.encode()).digest(),
                expires,
            )
        )
        database_version = await migrator.fetchval("SHOW server_version")
    finally:
        await migrator.close()

    repository = PostgresWorkspaceRepository(RUNTIME_DSN, min_size=1, max_size=1)
    await repository.open()
    trigger_installed = False
    try:
        admin_id, _ = await _login(
            repository, f"recovery-admin-{suffix}@example.test", "Recovery Admin"
        )
        member_id, _ = await _login(
            repository, f"recovery-member-{suffix}@example.test", "Recovery Member"
        )
        assert await repository.join_workspace(admin_id, admin_invite) == workspace_id
        invite = secrets.token_urlsafe(32)
        await repository.create_invite(
            workspace_id, admin_id, invite, "member", expires, 1
        )
        assert await repository.join_workspace(member_id, invite) == workspace_id

        _, version_id = await repository.create_draft(
            workspace_id,
            admin_id,
            "travel-policy",
            "v1",
            "Recovery Drill Travel Policy",
            "The recovery drill meal allowance is $70 per day.",
            date(2026, 1, 1),
        )
        await repository.publish(workspace_id, admin_id, version_id, [member_id])
        await repository.rebuild_index(workspace_id, admin_id)
        allowed = await repository.search(
            workspace_id, member_id, "recovery drill meal allowance", date(2027, 2, 1)
        )
        assert allowed and "$70 per day" in allowed[0].citation.excerpt
        citation = allowed[0].citation
        grant = next(
            item
            for item in await repository.list_grants(workspace_id, admin_id)
            if item.user_id == member_id and item.version_id == version_id
        )

        await repository.revoke_grant(workspace_id, admin_id, grant.grant_id)
        paused_at = time.perf_counter()
        stale = await repository.index_status(workspace_id, admin_id)
        assert stale is not None and stale.state == "stale"
        with pytest.raises(AccessLensError, match="INDEX_NOT_READY"):
            await repository.search(
                workspace_id, member_id, "recovery drill meal allowance", date(2027, 2, 1)
            )

        migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
        try:
            await migrator.execute("SET ROLE accesslens_owner")
            await migrator.execute(
                """CREATE OR REPLACE FUNCTION accesslens.ci_fail_workspace_search_insert()
                   RETURNS trigger LANGUAGE plpgsql AS $$
                   BEGIN RAISE EXCEPTION 'simulated workspace index refresh failure'; END
                   $$"""
            )
            await migrator.execute(
                "GRANT EXECUTE ON FUNCTION accesslens.ci_fail_workspace_search_insert() "
                "TO accesslens_policy_owner"
            )
            await migrator.execute(
                """CREATE TRIGGER ci_fail_workspace_search_insert
                   BEFORE INSERT ON accesslens.workspace_search_entries
                   FOR EACH ROW EXECUTE FUNCTION accesslens.ci_fail_workspace_search_insert()"""
            )
            trigger_installed = True
        finally:
            await migrator.close()

        with pytest.raises(asyncpg.PostgresError):
            await repository.rebuild_index(workspace_id, admin_id)
        failed = await repository.index_status(workspace_id, admin_id)
        assert failed is not None
        assert failed.state == "failed" and failed.failure_code == "refresh_failed"
        with pytest.raises(AccessLensError, match="INDEX_NOT_READY"):
            await repository.search(
                workspace_id, member_id, "recovery drill meal allowance", date(2027, 2, 1)
            )

        migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
        try:
            await migrator.execute("SET ROLE accesslens_owner")
            await migrator.execute(
                "DROP TRIGGER ci_fail_workspace_search_insert "
                "ON accesslens.workspace_search_entries"
            )
            await migrator.execute(
                "DROP FUNCTION accesslens.ci_fail_workspace_search_insert()"
            )
            trigger_installed = False
        finally:
            await migrator.close()

        ready = await repository.rebuild_index(workspace_id, admin_id)
        recovery_window_ms = round((time.perf_counter() - paused_at) * 1000, 3)
        assert ready.state == "ready"
        assert ready.active_generation == ready.required_generation
        assert await repository.search(
            workspace_id, member_id, "recovery drill meal allowance", date(2027, 2, 1)
        ) == []
        assert await repository.preview(
            workspace_id,
            member_id,
            version_id,
            citation.passage_id,
            citation.content_hash,
            date(2027, 2, 1),
        ) is None
        events = await repository.audit(workspace_id, admin_id)
        assert any(event.event_type == "index_refresh_failed" for event in events)
        assert any(event.event_type == "index_refresh_completed" for event in events)

        report = {
            "commit": os.getenv("GITHUB_SHA", "local-uncommitted"),
            "database_version": database_version,
            "scenario": "grant revocation while workspace search generation is stale",
            "injected_failure": "a test-only BEFORE INSERT trigger rejected the shadow-index build",
            "answers_paused_before_and_after_failure": True,
            "safe_rebuild_succeeded": True,
            "revoked_content_returned_after_rebuild": False,
            "measured_pause_window_ms": recovery_window_ms,
            "measurement_started": (
                "first stale-state check after the revocation transaction committed"
            ),
            "measurement_ended": "successful retry activated the required generation",
            "measurement_scope": (
                "hosted CI test-driver wall time including injected failure and retry; not "
                "production downtime or an availability SLO"
            ),
        }
        output = Path("artifacts/accesslens-recovery-drill.json")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    finally:
        if trigger_installed:
            migrator = await asyncpg.connect(MIGRATION_DSN, command_timeout=8)
            try:
                await migrator.execute("SET ROLE accesslens_owner")
                await migrator.execute(
                    "DROP TRIGGER IF EXISTS ci_fail_workspace_search_insert "
                    "ON accesslens.workspace_search_entries"
                )
                await migrator.execute(
                    "DROP FUNCTION IF EXISTS accesslens.ci_fail_workspace_search_insert()"
                )
            finally:
                await migrator.close()
        await repository.close()
