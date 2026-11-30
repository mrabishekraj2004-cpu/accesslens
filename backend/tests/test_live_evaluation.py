from __future__ import annotations

import json

import pytest

from accesslens.domain import ModelUsage, RawModelResult
from accesslens.evaluate_live import DATASET_PATH, _preflight_live_budget, run_evaluation


class LabeledProvider:
    verified = True
    provider = "test-double"
    model_id = "deterministic-test-double"
    prompt_revision = "test"

    def __init__(self) -> None:
        self.inputs: list[str] = []

    def count_input_tokens(self, _instruction: str, evidence: str) -> int:
        self.inputs.append(evidence)
        return 128

    async def generate(
        self,
        _instruction: str,
        evidence: str,
        *,
        max_output_tokens: int,
    ) -> RawModelResult:
        assert max_output_tokens > 0
        self.inputs.append(evidence)
        payload = json.loads(evidence)
        if payload["question"].startswith("What meal allowance applies"):
            citation_ids = ["eval-supported-v1"]
            output = {
                "status": "answer",
                "answer_text": "The daily allowance is $95 per day.",
                "claims": [
                    {
                        "text": "The daily allowance is $95 per day.",
                        "citation_ids": citation_ids,
                    }
                ],
                "citation_ids": citation_ids,
            }
        elif payload["question"].startswith("What is the meal allowance"):
            citation_ids = ["eval-conflict-general-v1", "eval-conflict-field-v1"]
            output = {
                "status": "conflict",
                "answer_text": "The accessible policies conflict.",
                "claims": [],
                "citation_ids": citation_ids,
            }
        else:
            output = {
                "status": "insufficient_evidence",
                "answer_text": "There is not enough authorized evidence.",
                "claims": [],
                "citation_ids": [],
            }
        return RawModelResult(json.dumps(output), ModelUsage(self.provider, self.model_id, 100, 30))


@pytest.mark.asyncio
async def test_evaluation_is_labeled_hashed_and_excludes_inaccessible_context() -> None:
    provider = LabeledProvider()
    report = await run_evaluation(provider, "a" * 40, DATASET_PATH)

    assert report["status"] == "complete"
    assert report["commit"] == "a" * 40
    assert report["dataset_case_count"] == 4
    assert len(report["dataset_sha256"]) == 64
    assert report["metrics"]["citation_accuracy"] == 1.0
    assert report["metrics"]["abstention_accuracy"] == 1.0
    assert report["metrics"]["answer_term_match_rate"] == 1.0
    assert report["metrics"]["measured_provider_cost_usd"] is None
    assert all("PRIVATE SYNTHETIC EVIDENCE" not in prompt for prompt in provider.inputs)


@pytest.mark.asyncio
async def test_missing_provider_records_not_run_without_fake_measurements() -> None:
    report = await run_evaluation(None, "b" * 40, DATASET_PATH)

    assert report["status"] == "not_run"
    assert report["dataset_case_count"] == 4
    assert report["metrics"] is None
    assert report["cases"] == []


def test_live_evaluation_requires_cost_rates_and_a_spending_ceiling(monkeypatch) -> None:
    monkeypatch.setenv("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION", "2")
    monkeypatch.setenv("ACCESSLENS_EVAL_MAX_COST_USD", "0.02")

    _preflight_live_budget(1)

    monkeypatch.setenv("ACCESSLENS_EVAL_MAX_COST_USD", "0.0001")
    with pytest.raises(ValueError, match="exceeds"):
        _preflight_live_budget(1)
