from __future__ import annotations

import math
from pathlib import Path

from accesslens.domain import EVALUATION_DATE
from accesslens.postgres import EMBEDDING_DIMENSIONS, fixture_embedding
from accesslens.seed import _validate_manifest

ROOT = Path(__file__).resolve().parents[1]


def test_reviewed_seed_manifest_is_fixed_fictional_and_hash_validated() -> None:
    versions = _validate_manifest()
    assert len(versions) == 6
    assert all(item["synthetic"] and item["maintainer_reviewed"] for item in versions)
    assert EVALUATION_DATE.isoformat() == "2027-02-01"


def test_fixture_embedding_is_repeatable_and_dimension_bounded() -> None:
    first = fixture_embedding("a fictional company policy")
    second = fixture_embedding("a fictional company policy")
    assert first == second
    assert len(first) == EMBEDDING_DIMENSIONS
    assert all(math.isfinite(value) for value in first)


def test_policy_migrations_have_deny_by_default_and_runtime_role_checks() -> None:
    policy = (ROOT / "migrations" / "0002_rls_and_privileges.sql").read_text()
    lifecycle = (ROOT / "migrations" / "0003_lifecycle_and_generation.sql").read_text()
    assert "ALTER TABLE document_versions FORCE ROW LEVEL SECURITY" in policy
    assert "ALTER TABLE passages FORCE ROW LEVEL SECURITY" in policy
    assert "accesslens.can_read_version" in policy
    assert "REVOKE ALL ON ALL TABLES IN SCHEMA accesslens FROM PUBLIC" in policy
    assert "accesslens_runtime" in policy and "accesslens_eval_runner" in policy
    assert "purge_deleted_version" in lifecycle
    assert "guard_grant_transition" in lifecycle
    assert "guard_generation_transition" in lifecycle
