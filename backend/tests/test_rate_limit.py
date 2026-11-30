from __future__ import annotations

import asyncio

import pytest

from accesslens.rate_limit import InMemoryQuestionRateLimiter, PostgresQuestionRateLimiter


@pytest.mark.asyncio
async def test_in_memory_rate_limiter_enforces_burst_and_separates_clients() -> None:
    limiter = InMemoryQuestionRateLimiter(secret=b"test-secret-for-unit-rate-limiter")

    results = await asyncio.gather(
        *(limiter.check_question("192.0.2.10") for _ in range(6))
    )

    assert results.count(None) == 5
    retry_after = next(value for value in results if value is not None)
    assert retry_after > 0
    assert await limiter.check_question("192.0.2.11") is None


def test_postgres_rate_limiter_requires_a_long_key_secret() -> None:
    with pytest.raises(ValueError, match="at least 32 bytes"):
        PostgresQuestionRateLimiter("postgresql://unused", b"too-short")
