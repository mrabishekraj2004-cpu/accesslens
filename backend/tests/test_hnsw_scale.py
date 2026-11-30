from __future__ import annotations

from accesslens.measure_hnsw_scale import (
    DIMENSIONS,
    PROFILES,
    _contains_index,
    _generate_rows,
    _percentile,
)


def test_scale_fixture_is_reproducible_and_hashes_access_labels_and_vectors() -> None:
    first_rows, first_hash = _generate_rows(250, seed=41, selectivity=0.1)
    second_rows, second_hash = _generate_rows(250, seed=41, selectivity=0.1)
    changed_rows, changed_hash = _generate_rows(250, seed=41, selectivity=0.2)

    assert first_rows == second_rows
    assert first_hash == second_hash
    assert changed_rows != first_rows
    assert changed_hash != first_hash
    assert len(first_rows) == 250
    assert all(set(allowed) <= set(PROFILES) for _, allowed, _ in first_rows)
    assert all(vector.startswith("[") and vector.endswith("]") for _, _, vector in first_rows)
    assert len(first_rows[0][2].strip("[]").split(",")) == DIMENSIONS


def test_percentile_uses_nearest_rank_and_rejects_empty_samples() -> None:
    assert _percentile([10.0, 20.0, 30.0, 40.0], 0.5) == 20.0
    assert _percentile([10.0, 20.0, 30.0, 40.0], 0.95) == 40.0

    try:
        _percentile([], 0.95)
    except ValueError as error:
        assert "no measurements" in str(error)
    else:
        raise AssertionError("empty percentile input should fail")


def test_hnsw_plan_check_decodes_postgresql_json_strings() -> None:
    plan = '[{"Plan":{"Node Type":"Index Scan","Index Name":"scale_hnsw_idx"}}]'
    assert _contains_index(plan, "scale_hnsw_idx")
    assert not _contains_index(plan, "other_index")
