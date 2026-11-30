from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
from collections import deque

import asyncpg  # type: ignore[import-untyped]

from .domain import RequestRateLimiter


class RateLimiterUnavailable(RuntimeError):
    """The shared rate-limit store could not make an authoritative decision."""


class InMemoryQuestionRateLimiter:
    """Single-process abuse-control adapter; production needs shared bounded storage."""

    def __init__(self, secret: bytes | None = None) -> None:
        self._secret = secret or secrets.token_bytes(32)
        self._requests: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check_question(self, source_ip: str) -> int | None:
        async with self._lock:
            now = time.monotonic()
            key = hmac.new(
                self._secret, source_ip.encode("utf-8", "replace"), hashlib.sha256
            ).hexdigest()
            for stored_key, stored_events in tuple(self._requests.items()):
                while stored_events and stored_events[0] <= now - 60:
                    stored_events.popleft()
                if not stored_events:
                    self._requests.pop(stored_key, None)
            events = self._requests.setdefault(key, deque())
            recent_burst = sum(timestamp > now - 10 for timestamp in events)
            if len(events) >= 20:
                return max(1, int(events[0] + 60 - now))
            if recent_burst >= 5:
                oldest_burst = next(timestamp for timestamp in events if timestamp > now - 10)
                return max(1, int(oldest_burst + 10 - now))
            events.append(now)
            return None


class PostgresQuestionRateLimiter(RequestRateLimiter):
    """Shared multi-process limiter; only a keyed digest of the client IP is stored."""

    def __init__(
        self,
        dsn: str,
        secret: bytes,
        *,
        command_timeout: float = 2.0,
    ) -> None:
        if len(secret) < 32:
            raise ValueError("ACCESSLENS_RATE_LIMIT_SECRET must contain at least 32 bytes")
        self._dsn = dsn
        self._secret = secret
        self._command_timeout = command_timeout
        self._pool: asyncpg.Pool | None = None
        self._cleanup_task: asyncio.Task[None] | None = None

    @classmethod
    def from_env(cls, dsn: str) -> PostgresQuestionRateLimiter:
        secret = os.environ.get("ACCESSLENS_RATE_LIMIT_SECRET", "").encode("utf-8")
        return cls(dsn, secret)

    async def open(self) -> None:
        if self._pool is not None:
            return
        pool = await asyncpg.create_pool(
            self._dsn,
            min_size=1,
            max_size=2,
            command_timeout=self._command_timeout,
            server_settings={"application_name": "accesslens-rate-limit"},
        )
        try:
            async with pool.acquire() as connection:
                role = await connection.fetchrow(
                    """SELECT current_user AS role_name, role.rolsuper,
                              role.rolbypassrls,
                              pg_has_role(current_user, 'accesslens_owner', 'MEMBER')
                                  AS owner_member,
                              pg_has_role(current_user, 'accesslens_migrator', 'MEMBER')
                                  AS migrator_member,
                              has_function_privilege(
                                  current_user,
                                  'accesslens.consume_question_rate_limit(bytea)',
                                  'EXECUTE'
                              ) AS can_consume
                         FROM pg_catalog.pg_roles AS role
                         WHERE role.rolname = current_user"""
                )
                if (
                    role is None
                    or role["role_name"] != "accesslens_runtime"
                    or role["rolsuper"]
                    or role["rolbypassrls"]
                    or role["owner_member"]
                    or role["migrator_member"]
                    or not role["can_consume"]
                ):
                    raise RuntimeError(
                        "shared rate limiter requires accesslens_runtime without elevated roles"
                    )
        except Exception:
            await pool.close()
            raise
        self._pool = pool
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def close(self) -> None:
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
            self._cleanup_task = None
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def check_question(self, source_ip: str) -> int | None:
        if self._pool is None:
            raise RateLimiterUnavailable("shared rate limiter is not open")
        key_digest = hmac.new(
            self._secret, source_ip.encode("utf-8", "replace"), hashlib.sha256
        ).digest()
        try:
            retry_after = await self._pool.fetchval(
                "SELECT accesslens.consume_question_rate_limit($1)", key_digest
            )
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as error:
            raise RateLimiterUnavailable("shared rate limit decision failed") from error
        return int(retry_after) if retry_after and int(retry_after) > 0 else None

    async def _cleanup_loop(self) -> None:
        while True:
            await asyncio.sleep(900)
            if self._pool is None:
                return
            try:
                await self._pool.fetchval("SELECT accesslens.prune_question_rate_limits()")
            except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as error:
                logging.getLogger("accesslens.rate_limit").warning(
                    "rate_limit_cleanup_failed exception_type=%s", type(error).__name__
                )
