from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import secrets
from datetime import UTC, datetime, timedelta

import asyncpg  # type: ignore[import-untyped]


async def bootstrap_workspace(name: str, slug: str, invite_days: int) -> None:
    dsn = os.environ.get("ACCESSLENS_MIGRATION_DSN")
    if not dsn:
        raise SystemExit("Set ACCESSLENS_MIGRATION_DSN to the accesslens_migrator DSN.")
    invite = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=invite_days)
    connection = await asyncpg.connect(dsn, command_timeout=10)
    try:
        role = await connection.fetchrow(
            """SELECT current_user AS role_name, role.rolsuper, role.rolbypassrls,
                      pg_has_role(current_user, 'accesslens_migrator', 'MEMBER') AS migrator_member
                 FROM pg_roles AS role WHERE role.rolname = current_user"""
        )
        if (
            role is None
            or role["role_name"] != "accesslens_migrator"
            or role["rolsuper"]
            or role["rolbypassrls"]
            or not role["migrator_member"]
        ):
            raise SystemExit(
                "Workspace bootstrap requires the non-superuser accesslens_migrator role."
            )
        workspace_id = await connection.fetchval(
            """SELECT accesslens.bootstrap_workspace($1, $2, $3, $4)""",
            name,
            slug,
            hashlib.sha256(invite.encode("utf-8")).digest(),
            expires,
        )
    finally:
        await connection.close()
    print(
        json.dumps(
            {
                "workspace_id": str(workspace_id),
                "slug": slug,
                "admin_invite_code": invite,
                "expires_at": expires.isoformat(),
                "warning": "Copy this admin invite now; it is not stored in plaintext.",
            },
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="accesslens-maintainer")
    commands = parser.add_subparsers(dest="command", required=True)
    bootstrap = commands.add_parser("bootstrap-workspace")
    bootstrap.add_argument("--name", required=True, help="Workspace display name")
    bootstrap.add_argument("--slug", required=True, help="Lowercase URL-safe workspace ID")
    bootstrap.add_argument("--invite-days", type=int, default=7, choices=range(1, 31))
    args = parser.parse_args()
    if args.command == "bootstrap-workspace":
        asyncio.run(bootstrap_workspace(args.name, args.slug, args.invite_days))


if __name__ == "__main__":
    main()
