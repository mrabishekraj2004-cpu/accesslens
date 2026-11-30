from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import cast
from uuid import NAMESPACE_URL, uuid5

import asyncpg  # type: ignore[import-untyped]

from .domain import RetrievedPassage
from .errors import AccessLensError
from .models import CitationResponse


@dataclass(frozen=True)
class WorkspacePrincipal:
    user_id: str
    email: str
    display_name: str


@dataclass(frozen=True)
class WorkspaceMembership:
    workspace_id: str
    slug: str
    name: str
    role: str


@dataclass(frozen=True)
class WorkspaceDocument:
    document_id: str
    policy_key: str
    title: str
    version_id: str
    version_label: str
    status: str
    effective_start: date
    effective_end: date | None
    created_by: str
    created_at: datetime
    published_by: str | None
    published_at: datetime | None


@dataclass(frozen=True)
class WorkspaceDocumentView:
    document_id: str
    version_id: str
    title: str
    version_label: str
    effective_start: date
    effective_end: date | None
    as_of: date
    historical: bool
    content: str


@dataclass(frozen=True)
class WorkspaceMember:
    user_id: str
    email: str
    display_name: str
    role: str
    joined_at: datetime


@dataclass(frozen=True)
class WorkspaceGrant:
    grant_id: str
    version_id: str
    user_id: str
    email: str
    version_label: str
    title: str
    created_by: str
    created_at: datetime
    revoked_by: str | None
    revoked_at: datetime | None


@dataclass(frozen=True)
class WorkspaceAuditEvent:
    event_id: str
    actor_email: str | None
    event_type: str
    target_id: str | None
    details: dict[str, object]
    occurred_at: datetime


@dataclass(frozen=True)
class WorkspaceIndexStatus:
    state: str
    required_generation: int
    active_generation: int
    failure_code: str | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    updated_at: datetime


class PostgresWorkspaceRepository:
    """Authenticated workspace operations using the restricted runtime role."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 8,
        command_timeout: float = 8.0,
    ) -> None:
        self._dsn = dsn
        self._min_size = min_size
        self._max_size = max_size
        self._command_timeout = command_timeout
        self._pool: asyncpg.Pool | None = None

    async def open(self) -> None:
        if self._pool is not None:
            return
        pool = await asyncpg.create_pool(
            self._dsn,
            min_size=self._min_size,
            max_size=self._max_size,
            command_timeout=self._command_timeout,
            server_settings={"application_name": "accesslens-workspaces"},
        )
        try:
            async with pool.acquire() as connection:
                role = await connection.fetchrow(
                    """SELECT current_user AS role_name, role.rolsuper,
                              role.rolbypassrls,
                              pg_has_role(current_user, 'accesslens_owner', 'MEMBER')
                                  AS owner_member,
                              pg_has_role(current_user, 'accesslens_migrator', 'MEMBER')
                                  AS migrator_member
                         FROM pg_roles AS role
                         WHERE role.rolname = current_user"""
                )
                if (
                    role is None
                    or role["role_name"] != "accesslens_runtime"
                    or role["rolsuper"]
                    or role["rolbypassrls"]
                    or role["owner_member"]
                    or role["migrator_member"]
                ):
                    raise RuntimeError(
                        "workspace API requires the restricted accesslens_runtime role"
                    )
        except Exception:
            await pool.close()
            raise
        self._pool = pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _pool_or_raise(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("workspace repository is unavailable")
        return self._pool

    @staticmethod
    def token_hash(raw_token: str) -> bytes:
        return hashlib.sha256(raw_token.encode("utf-8")).digest()

    async def complete_login(
        self,
        issuer: str,
        subject: str,
        email: str,
        display_name: str,
        session_token: str,
        expires_at: datetime,
    ) -> WorkspacePrincipal:
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                """SELECT accesslens.complete_external_login($1, $2, $3, $4, $5, $6) AS user_id""",
                issuer,
                subject,
                email,
                display_name,
                self.token_hash(session_token),
                expires_at,
            )
            return WorkspacePrincipal(str(row["user_id"]), email, display_name)

    async def resolve_session(self, session_token: str) -> WorkspacePrincipal | None:
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM accesslens.resolve_external_session($1)",
                self.token_hash(session_token),
            )
        if row is None:
            return None
        return WorkspacePrincipal(str(row["user_id"]), row["email"], row["display_name"])

    async def revoke_session(self, session_token: str) -> None:
        async with self._pool_or_raise().acquire() as connection:
            await connection.execute(
                "SELECT accesslens.revoke_external_session($1)", self.token_hash(session_token)
            )

    async def list_workspaces(self, user_id: str) -> list[WorkspaceMembership]:
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id)
                rows = await connection.fetch(
                    """SELECT workspace.workspace_id, workspace.slug, workspace.name,
                              membership.role
                         FROM accesslens.workspace_memberships AS membership
                         JOIN accesslens.workspaces AS workspace USING (workspace_id)
                        WHERE membership.user_id = $1::uuid AND membership.revoked_at IS NULL
                        ORDER BY workspace.name""",
                    user_id,
                )
        return [
            WorkspaceMembership(str(row["workspace_id"]), row["slug"], row["name"], row["role"])
            for row in rows
        ]

    async def join_workspace(self, user_id: str, code: str) -> str:
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                "SELECT accesslens.join_workspace_with_invite($1::uuid, $2) AS workspace_id",
                user_id,
                hashlib.sha256(code.encode("utf-8")).digest(),
            )
        return str(row["workspace_id"])

    async def create_invite(
        self,
        workspace_id: str,
        actor_id: str,
        code: str,
        role: str,
        expires_at: datetime,
        max_uses: int,
    ) -> str:
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                """SELECT accesslens.create_workspace_invite(
                           $1::uuid, $2::uuid, $3, $4, $5, $6
                       ) AS invite_id""",
                workspace_id,
                actor_id,
                hashlib.sha256(code.encode("utf-8")).digest(),
                role,
                expires_at,
                max_uses,
            )
        return str(row["invite_id"])

    async def require_member(self, workspace_id: str, user_id: str) -> str | None:
        async with self._pool_or_raise().acquire() as connection:
            role = await connection.fetchval(
                "SELECT accesslens.workspace_actor_role($1::uuid, $2::uuid)",
                workspace_id,
                user_id,
            )
        return cast(str | None, role)

    async def list_members(self, workspace_id: str, actor_id: str) -> list[WorkspaceMember]:
        async with self._pool_or_raise().acquire() as connection:
            rows = await connection.fetch(
                "SELECT * FROM accesslens.list_workspace_members($1::uuid, $2::uuid)",
                workspace_id,
                actor_id,
            )
        return [
            WorkspaceMember(
                str(row["user_id"]),
                row["email"],
                row["display_name"],
                row["role"],
                row["joined_at"],
            )
            for row in rows
        ]

    async def list_documents(
        self, workspace_id: str, user_id: str, as_of: date
    ) -> list[WorkspaceDocument]:
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id, workspace_id, as_of)
                is_member = await connection.fetchval(
                    "SELECT accesslens.is_workspace_member($1::uuid, $2::uuid)",
                    workspace_id,
                    user_id,
                )
                if not is_member:
                    return []
                ready = await connection.fetchval(
                    "SELECT accesslens.workspace_search_generation_ready($1::uuid, NULL::bigint)",
                    workspace_id,
                )
                if not ready:
                    raise AccessLensError("INDEX_NOT_READY")
                rows = await connection.fetch(
                    """SELECT document.document_id, document.policy_key, version.title,
                              version.version_id, version.version_label, version.status,
                              version.effective_start, version.effective_end, version.created_by,
                              version.created_at, version.published_by, version.published_at
                         FROM accesslens.workspace_documents AS document
                         JOIN accesslens.workspace_versions AS version USING (document_id)
                        WHERE document.workspace_id = $1::uuid
                          AND (version.status = 'draft' OR
                               (version.status = 'published'
                                AND version.effective_start <= $2::date
                                AND (version.effective_end IS NULL
                                     OR $2::date < version.effective_end)))
                        ORDER BY version.title, version.effective_start DESC""",
                    workspace_id,
                    as_of,
                )
        return [_document(row) for row in rows]

    async def view_document(
        self, workspace_id: str, user_id: str, version_id: str, as_of: date
    ) -> WorkspaceDocumentView | None:
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id, workspace_id, as_of)
                row = await connection.fetchrow(
                    """SELECT document.document_id, version.version_id, version.title,
                              version.version_label, version.effective_start,
                              version.effective_end, version.body_text
                         FROM accesslens.workspace_versions AS version
                         JOIN accesslens.workspace_documents AS document USING (document_id)
                        WHERE document.workspace_id = $1::uuid
                          AND version.version_id = $2::uuid
                          AND version.status = 'published'
                          AND version.effective_start <= $3::date
                          AND (version.effective_end IS NULL
                               OR $3::date < version.effective_end)""",
                    workspace_id,
                    version_id,
                    as_of,
                )
        if row is None:
            return None
        return WorkspaceDocumentView(
            document_id=str(row["document_id"]),
            version_id=str(row["version_id"]),
            title=row["title"],
            version_label=row["version_label"],
            effective_start=row["effective_start"],
            effective_end=row["effective_end"],
            as_of=as_of,
            historical=as_of < date.today(),
            content=row["body_text"],
        )

    async def create_draft(
        self,
        workspace_id: str,
        actor_id: str,
        policy_key: str,
        version_label: str,
        title: str,
        body: str,
        effective_start: date,
    ) -> tuple[str, str]:
        normalized = _normalize_policy(body)
        passages = _split_passages(normalized)
        payload = [
            {
                "ordinal": index,
                "normalized_text": text,
                "start_offset": start,
                "end_offset": end,
                "content_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
            for index, (start, end, text) in enumerate(passages)
        ]
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                """SELECT * FROM accesslens.create_workspace_policy_draft(
                           $1::uuid, $2::uuid, $3, $4, $5, $6, $7, $8, $9::jsonb
                       )""",
                workspace_id,
                actor_id,
                policy_key,
                version_label,
                title,
                normalized,
                effective_start,
                hashlib.sha256(normalized.encode("utf-8")).digest(),
                json.dumps(payload, separators=(",", ":")),
            )
        return str(row["document_id"]), str(row["version_id"])

    async def publish(
        self, workspace_id: str, actor_id: str, version_id: str, user_ids: Sequence[str]
    ) -> int:
        async with self._pool_or_raise().acquire() as connection:
            count = await connection.fetchval(
                """SELECT accesslens.publish_workspace_policy(
                           $1::uuid, $2::uuid, $3::uuid, $4::uuid[]
                       )""",
                workspace_id,
                actor_id,
                version_id,
                list(user_ids),
            )
        return int(count)

    async def list_grants(self, workspace_id: str, actor_id: str) -> list[WorkspaceGrant]:
        async with self._pool_or_raise().acquire() as connection:
            rows = await connection.fetch(
                "SELECT * FROM accesslens.list_workspace_grants($1::uuid, $2::uuid)",
                workspace_id,
                actor_id,
            )
        return [
            WorkspaceGrant(
                grant_id=str(row["grant_id"]),
                version_id=str(row["version_id"]),
                user_id=str(row["user_id"]),
                email=row["email"],
                version_label=row["version_label"],
                title=row["title"],
                created_by=row["created_by_email"],
                created_at=row["created_at"],
                revoked_by=row["revoked_by_email"],
                revoked_at=row["revoked_at"],
            )
            for row in rows
        ]

    async def add_grant(
        self, workspace_id: str, actor_id: str, version_id: str, user_id: str
    ) -> str:
        async with self._pool_or_raise().acquire() as connection:
            grant_id = await connection.fetchval(
                """SELECT accesslens.add_workspace_version_grant(
                           $1::uuid, $2::uuid, $3::uuid, $4::uuid
                       )""",
                workspace_id,
                actor_id,
                version_id,
                user_id,
            )
        return str(grant_id)

    async def revoke_grant(self, workspace_id: str, actor_id: str, grant_id: str) -> bool:
        async with self._pool_or_raise().acquire() as connection:
            result = await connection.fetchval(
                "SELECT accesslens.revoke_workspace_version_grant($1::uuid, $2::uuid, $3::uuid)",
                workspace_id,
                actor_id,
                grant_id,
            )
        return bool(result)

    async def audit(self, workspace_id: str, actor_id: str) -> list[WorkspaceAuditEvent]:
        async with self._pool_or_raise().acquire() as connection:
            rows = await connection.fetch(
                "SELECT * FROM accesslens.list_workspace_audit($1::uuid, $2::uuid)",
                workspace_id,
                actor_id,
            )
        return [
            WorkspaceAuditEvent(
                str(row["event_id"]),
                row["actor_email"],
                row["event_type"],
                str(row["target_id"]) if row["target_id"] else None,
                json.loads(row["details"])
                if isinstance(row["details"], str)
                else dict(row["details"]),
                row["occurred_at"],
            )
            for row in rows
        ]

    async def index_status(
        self, workspace_id: str, actor_id: str
    ) -> WorkspaceIndexStatus | None:
        async with self._pool_or_raise().acquire() as connection:
            row = await connection.fetchrow(
                "SELECT * FROM accesslens.get_workspace_search_status($1::uuid, $2::uuid)",
                workspace_id,
                actor_id,
            )
        return _index_status(row) if row else None

    async def rebuild_index(
        self, workspace_id: str, actor_id: str
    ) -> WorkspaceIndexStatus:
        async with self._pool_or_raise().acquire() as connection:
            try:
                await connection.fetchval(
                    "SELECT accesslens.rebuild_workspace_search_index($1::uuid, $2::uuid)",
                    workspace_id,
                    actor_id,
                )
            except Exception:
                # The generation build rolled back. Record only a safe status
                # code in a second transaction, then preserve the original error.
                await connection.fetchval(
                    "SELECT accesslens.mark_workspace_search_failed($1::uuid, $2::uuid)",
                    workspace_id,
                    actor_id,
                )
                raise
        status = await self.index_status(workspace_id, actor_id)
        if status is None:
            raise RuntimeError("workspace index status is unavailable")
        return status

    async def search(
        self, workspace_id: str, user_id: str, question: str, as_of: date
    ) -> list[RetrievedPassage]:
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id, workspace_id, as_of)
                is_member = await connection.fetchval(
                    "SELECT accesslens.is_workspace_member($1::uuid, $2::uuid)",
                    workspace_id,
                    user_id,
                )
                if not is_member:
                    return []
                ready = await connection.fetchval(
                    "SELECT accesslens.workspace_search_generation_ready($1::uuid, NULL::bigint)",
                    workspace_id,
                )
                if not ready:
                    raise AccessLensError("INDEX_NOT_READY")
                rows = await connection.fetch(
                    """WITH query AS (
                              SELECT websearch_to_tsquery('english', $1) AS terms
                          )
                         SELECT passage.passage_id, version.version_id, passage.start_offset,
                                passage.end_offset,
                                encode(passage.content_sha256, 'hex') AS content_hash,
                                passage.normalized_text, version.title, version.version_label,
                                version.effective_start, version.effective_end,
                                ts_rank_cd(indexed.search_vector, query.terms) AS rank
                           FROM accesslens.workspace_search_entries AS indexed
                           JOIN accesslens.workspace_passages AS passage
                             ON passage.passage_id = indexed.passage_id
                            AND passage.version_id = indexed.version_id
                           JOIN accesslens.workspace_versions AS version
                             ON version.version_id = indexed.version_id
                           JOIN query ON true
                          WHERE indexed.workspace_id = $2::uuid
                            AND version.status = 'published'
                            AND indexed.search_vector @@ query.terms
                          ORDER BY rank DESC, version.version_id, passage.ordinal
                          LIMIT 20""",
                    question,
                    workspace_id,
                )
        return [
            RetrievedPassage(
                citation=_citation(row, as_of),
                lexical_match_terms=1,
                vector_similarity=0.0,
                exact_phrase=False,
            )
            for row in rows
        ]

    async def recheck_citations(
        self,
        workspace_id: str,
        user_id: str,
        citations: Sequence[CitationResponse],
        as_of: date,
    ) -> bool:
        if not citations:
            return True
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id, workspace_id, as_of)
                ready = await connection.fetchval(
                    "SELECT accesslens.workspace_search_generation_ready($1::uuid, NULL::bigint)",
                    workspace_id,
                )
                if not ready:
                    return False
                for citation in citations:
                    row = await connection.fetchrow(
                        """SELECT passage.passage_id, passage.start_offset, passage.end_offset,
                                  version.version_id,
                                  encode(passage.content_sha256, 'hex') AS content_hash,
                                  passage.normalized_text, version.title, version.version_label,
                                  version.effective_start, version.effective_end
                             FROM accesslens.workspace_passages AS passage
                             JOIN accesslens.workspace_versions AS version USING (version_id)
                            WHERE passage.passage_id = $1::uuid
                              AND version.version_id = $2::uuid
                              AND version.status = 'published'
                              AND version.effective_start <= $3::date
                              AND (version.effective_end IS NULL
                                   OR $3::date < version.effective_end)
                              AND passage.start_offset = $4
                              AND passage.end_offset = $5
                              AND encode(passage.content_sha256, 'hex') = $6""",
                        citation.passage_id,
                        citation.version_id,
                        as_of,
                        citation.start_offset,
                        citation.end_offset,
                        citation.content_hash,
                    )
                    if row is None or _citation(row, as_of).citation_id != citation.citation_id:
                        return False
        return True

    async def preview(
        self,
        workspace_id: str,
        user_id: str,
        version_id: str,
        passage_id: str,
        content_hash: str,
        as_of: date,
    ) -> CitationResponse | None:
        async with self._pool_or_raise().acquire() as connection:
            async with connection.transaction():
                await _set_context(connection, user_id, workspace_id, as_of)
                row = await connection.fetchrow(
                    """SELECT passage.passage_id, version.version_id, passage.start_offset,
                              passage.end_offset,
                              encode(passage.content_sha256, 'hex') AS content_hash,
                              passage.normalized_text, version.title, version.version_label,
                              version.effective_start, version.effective_end
                         FROM accesslens.workspace_passages AS passage
                         JOIN accesslens.workspace_versions AS version USING (version_id)
                        WHERE version.version_id = $1::uuid
                          AND passage.passage_id = $2::uuid
                          AND encode(passage.content_sha256, 'hex') = $3
                          AND version.status = 'published'
                          AND version.effective_start <= $4::date
                          AND (version.effective_end IS NULL
                               OR $4::date < version.effective_end)""",
                    version_id,
                    passage_id,
                    content_hash,
                    as_of,
                )
        return _citation(row, as_of) if row else None


async def _set_context(
    connection: asyncpg.Connection,
    user_id: str,
    workspace_id: str | None = None,
    as_of: date | None = None,
) -> None:
    await connection.execute("SELECT set_config('app.workspace_user_id', $1, true)", user_id)
    await connection.execute("SELECT set_config('app.workspace_id', $1, true)", workspace_id or "")
    if as_of is not None:
        await connection.execute("SELECT set_config('app.as_of', $1, true)", as_of.isoformat())


def _normalize_policy(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized or len(normalized) > 100_000 or "\x00" in normalized:
        raise ValueError("policy content is empty or exceeds the 100,000 character limit")
    if any(ord(char) < 32 and char not in "\t\n" for char in normalized):
        raise ValueError("policy content contains unsupported control characters")
    return normalized


def _split_passages(value: str, max_chars: int = 3000) -> list[tuple[int, int, str]]:
    passages: list[tuple[int, int, str]] = []
    start = 0
    while start < len(value):
        end = min(len(value), start + max_chars)
        if end < len(value):
            boundary = value.rfind("\n", start + 1, end)
            if boundary > start + max_chars // 2:
                end = boundary
        text = value[start:end].strip()
        if text:
            left = value.find(text, start, end)
            right = left + len(text)
            passages.append((left, right, text))
        start = end
    if not passages or len(passages) > 100:
        raise ValueError("policy must produce between 1 and 100 passages")
    return passages


def _citation(row: asyncpg.Record | None, as_of: date) -> CitationResponse:
    if row is None:
        raise ValueError("citation row is missing")
    content_hash = row["content_hash"]
    passage_id = str(row["passage_id"])
    version_id = str(row["version_id"])
    start_offset = row["start_offset"]
    end_offset = row["end_offset"]
    canonical = "|".join(
        (
            version_id,
            passage_id,
            str(start_offset),
            str(end_offset),
            content_hash,
            as_of.isoformat(),
        )
    )
    citation_id = str(uuid5(NAMESPACE_URL, "accesslens-workspace-citation:" + canonical))
    return CitationResponse(
        citation_id=citation_id,
        version_id=version_id,
        passage_id=passage_id,
        start_offset=start_offset,
        end_offset=end_offset,
        content_hash=content_hash,
        query_date_mode="historical" if as_of < date.today() else "current",
        as_of=as_of,
        title=row["title"],
        version_label=row["version_label"],
        effective_start=row["effective_start"],
        effective_end=row["effective_end"],
        excerpt=row["normalized_text"],
    )


def _document(row: asyncpg.Record) -> WorkspaceDocument:
    return WorkspaceDocument(
        document_id=str(row["document_id"]),
        policy_key=row["policy_key"],
        title=row["title"],
        version_id=str(row["version_id"]),
        version_label=row["version_label"],
        status=row["status"],
        effective_start=row["effective_start"],
        effective_end=row["effective_end"],
        created_by=str(row["created_by"]),
        created_at=row["created_at"],
        published_by=str(row["published_by"]) if row["published_by"] else None,
        published_at=row["published_at"],
    )


def _index_status(row: asyncpg.Record) -> WorkspaceIndexStatus:
    return WorkspaceIndexStatus(
        state=row["state"],
        required_generation=row["required_generation"],
        active_generation=row["active_generation"],
        failure_code=row["failure_code"],
        last_attempt_at=row["last_attempt_at"],
        last_success_at=row["last_success_at"],
        updated_at=row["updated_at"],
    )
