from __future__ import annotations

from datetime import date

import pytest

from accesslens.evaluate_retrieval import (
    _canonical_dataset_bytes,
    _percentile,
    _preflight_live_budget,
)


def test_retrieval_dataset_hash_is_canonical_and_includes_answer_key() -> None:
    case = {
        "case_id": "case-1",
        "profile_id": "LENA",
        "question": "A question",
        "expected_status": "answer",
        "expected_answer": "Four hours.",
        "expected_citation_ids": ["b", "a"],
        "forbidden_version_ids": ["z"],
        "expected_as_of": date(2027, 2, 1),
    }
    reordered = {**case, "expected_citation_ids": ["a", "b"]}

    assert _canonical_dataset_bytes([case]) == _canonical_dataset_bytes([reordered])
    assert _canonical_dataset_bytes([case]) != _canonical_dataset_bytes(
        [{**case, "expected_answer": "Five hours."}]
    )


def test_retrieval_percentile_and_live_budget(monkeypatch) -> None:
    assert _percentile([7.0, 1.0, 3.0], 0.95) == 7.0

    monkeypatch.setenv("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION", "2")
    monkeypatch.setenv("ACCESSLENS_EVAL_MAX_COST_USD", "0.03")
    _preflight_live_budget(case_count=2, max_input_tokens=3_000, max_output_tokens=500)

    monkeypatch.setenv("ACCESSLENS_EVAL_MAX_COST_USD", "0.001")
    with pytest.raises(RuntimeError, match="exceeds"):
        _preflight_live_budget(case_count=2, max_input_tokens=3_000, max_output_tokens=500)
