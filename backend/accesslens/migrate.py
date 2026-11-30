from __future__ import annotations

import asyncio
import hashlib
import os
import re
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


async def apply_migrations(dsn: str) -> list[str]:
    """Apply immutable SQL migrations as accesslens_owner via a private migrator DSN."""
    connection = await asyncpg.connect(dsn, command_timeout=30)
    applied_now: list[str] = []
    try:
        role = await connection.fetchrow(
            """
            SELECT current_user AS role_name, role.rolsuper, role.rolbypassrls,
                   pg_has_role(current_user, 'accesslens_migrator', 'MEMBER') AS migrator_member,
                   EXISTS (
                       SELECT 1 FROM pg_catalog.pg_roles AS elevated
                       WHERE (elevated.rolsuper OR elevated.rolbypassrls)
                         AND pg_has_role(current_user, elevated.rolname, 'MEMBER')
                   ) AS elevated_member,
                   EXISTS (
                       SELECT 1
                       FROM pg_catalog.pg_auth_members AS membership
                       JOIN pg_catalog.pg_roles AS granted ON granted.oid = membership.roleid
                       WHERE membership.member = role.oid
                         AND granted.rolname NOT IN (
                             'accesslens_owner', 'accesslens_policy_owner', 'accesslens_eval_runner'
                         )
                   ) AS unexpected_membership
            FROM pg_catalog.pg_roles AS role WHERE role.rolname = current_user
            """
        )
        if (
            role is None
            or role["role_name"] != "accesslens_migrator"
            or role["rolsuper"]
            or role["rolbypassrls"]
            or not role["migrator_member"]
            or role["elevated_member"]
            or role["unexpected_membership"]
        ):
            raise RuntimeError("migration DSN must use the non-superuser accesslens_migrator role")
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
        if extension is None:
            raise RuntimeError(
                "required pgvector extension is missing; run "
                "backend/sql/bootstrap_database.sql as a database administrator"
            )
        if extension["server_version_num"] < 150000:
            raise RuntimeError("AccessLens requires PostgreSQL 15 or newer")
        version_match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", extension["vector_version"])
        installed_vector = (
            tuple(int(part or 0) for part in version_match.groups()) if version_match else (0, 0, 0)
        )
        if installed_vector < (0, 8, 0):
            raise RuntimeError(
                "AccessLens requires pgvector >= 0.8.0 for strict iterative HNSW scans"
            )
        if extension["vector_schema"] != "public":
            raise RuntimeError("AccessLens expects pgvector installed in schema public")

        await connection.execute("SET ROLE accesslens_owner")
        if await connection.fetchval("SELECT to_regclass('accesslens.schema_migrations')"):
            applied_rows = await connection.fetch(
                "SELECT version, checksum_sha256 FROM accesslens.schema_migrations"
            )
            applied = {row["version"]: bytes(row["checksum_sha256"]) for row in applied_rows}
        else:
            applied = {}

        files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
        if not files:
            raise RuntimeError(f"no migration SQL files found under {MIGRATIONS_DIR}")
        for path in files:
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode("utf-8")).digest()
            version = path.name
            if version in applied:
                if applied[version] != checksum:
                    raise RuntimeError(f"applied migration checksum changed: {version}")
                continue
            async with connection.transaction():
                await connection.execute(sql)
                await connection.execute(
                    """
                    INSERT INTO accesslens.schema_migrations(version, checksum_sha256)
                    VALUES ($1, $2)
                    """,
                    version,
                    checksum,
                )
            applied_now.append(version)
        return applied_now
    finally:
        await connection.close()


async def _main() -> None:
    dsn = os.environ.get("ACCESSLENS_MIGRATION_DSN")
    if not dsn:
        raise SystemExit(
            "Set ACCESSLENS_MIGRATION_DSN to the private accesslens_migrator connection"
        )
    applied = await apply_migrations(dsn)
    if applied:
        print("Applied migrations: " + ", ".join(applied))
    else:
        print("Database already has the current migration set")


if __name__ == "__main__":
    asyncio.run(_main())
