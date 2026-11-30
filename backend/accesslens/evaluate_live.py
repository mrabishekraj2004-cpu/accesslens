from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .domain import ModelProvider, RetrievedPassage
from .errors import AccessLensError
from .models import CitationResponse
from .provider import OpenAIResponsesProvider
from .services import (
    MAX_EVIDENCE_CONTEXT_TOKENS,
    MAX_MODEL_OUTPUT_TOKENS,
    SYSTEM_INSTRUCTION,
    build_untrusted_evidence_payload,
    validate_model_result,
)

DATASET_PATH = Path(__file__).resolve().parent.parent / "data" / "evaluation" / "live-cases-v1.json"
RUNNER_VERSION = "accesslens-live-eval-v1"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the fictional live-answer evaluation set.")
    parser.add_argument("--commit", default=os.getenv("GITHUB_SHA", "uncommitted"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/accesslens-evaluation.json"))
    parser.add_argument(
        "--manifest-only",
        action="store_true",
        help="Record dataset and commit metadata without making provider calls.",
    )
    args = parser.parse_args()
    provider = None if args.manifest_only else OpenAIResponsesProvider.from_env()
    if provider is not None:
        cases = json.loads(DATASET_PATH.read_text(encoding="utf-8")).get("cases", [])
        _preflight_live_budget(len(cases))
    report = asyncio.run(run_evaluation(provider, args.commit, DATASET_PATH))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "status": report["status"],
                "commit": report["commit"],
                "dataset_sha256": report["dataset_sha256"],
                "output": str(args.output),
            },
            sort_keys=True,
        )
    )
    if report["status"] == "failed":
        raise SystemExit(1)


async def run_evaluation(
    provider: ModelProvider | None,
    commit_sha: str,
    dataset_path: Path = DATASET_PATH,
) -> dict[str, Any]:
    raw_dataset = dataset_path.read_bytes()
    dataset_hash = hashlib.sha256(raw_dataset).hexdigest()
    dataset = json.loads(raw_dataset)
    cases = dataset.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("evaluation dataset must contain cases")
    base: dict[str, Any] = {
        "runner_version": RUNNER_VERSION,
        "commit": commit_sha,
        "dataset_version": dataset.get("dataset_version"),
        "dataset_sha256": dataset_hash,
        "dataset_case_count": len(cases),
        "synthetic_fiction_only": dataset.get("synthetic_fiction_only") is True,
        "evaluation_date": dataset.get("evaluation_date"),
        "measured_at_utc": datetime.now(UTC).isoformat(),
    }
    if provider is None:
        return {
            **base,
            "status": "not_run",
            "reason": "No provider key and model were configured; no provider request was made.",
            "metrics": None,
            "cases": [],
        }

    results: list[dict[str, Any]] = []
    usage_costs: list[float] = []
    for case in cases:
        case_id = str(case.get("case_id", "unknown"))
        question = case.get("question")
        expected_status = case.get("expected_status")
        if not isinstance(question, str) or expected_status not in {
            "answer",
            "conflict",
            "insufficient_evidence",
        }:
            raise ValueError(f"invalid evaluation case {case_id}")
        passages = [_passage(item) for item in case.get("authorized_evidence", [])]
        expected_ids = set(case.get("expected_citation_ids", []))
        allowed_ids = {item.citation.citation_id for item in passages}
        if not expected_ids.issubset(allowed_ids):
            raise ValueError(f"expected citations are not authorized in case {case_id}")
        payload = build_untrusted_evidence_payload(question, passages)
        for excluded in case.get("excluded_evidence", []):
            excluded_text = excluded.get("text", "")
            if excluded_text and excluded_text in payload:
                raise ValueError(f"inaccessible evidence entered model context in {case_id}")

        started = time.perf_counter()
        try:
            token_count = provider.count_input_tokens(SYSTEM_INSTRUCTION, payload)
            if (
                not isinstance(token_count, int)
                or isinstance(token_count, bool)
                or token_count < 0
                or token_count > MAX_EVIDENCE_CONTEXT_TOKENS
            ):
                raise ValueError("authorized evidence exceeds evaluation context limit")
            generated = await provider.generate(
                SYSTEM_INSTRUCTION, payload, max_output_tokens=MAX_MODEL_OUTPUT_TOKENS
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            output = validate_model_result(generated.output_json, allowed_ids)
            predicted_ids = set(output.citation_ids)
            exact_citations = predicted_ids == expected_ids
            expected_terms = [str(term).casefold() for term in case.get("answer_terms", [])]
            answer_text = " ".join(claim.text for claim in output.claims).casefold()
            support_match = (
                all(term in answer_text for term in expected_terms) if expected_terms else None
            )
            results.append(
                {
                    "case_id": case_id,
                    "expected_status": expected_status,
                    "predicted_status": output.status,
                    "status_correct": output.status == expected_status,
                    "expected_citation_ids": sorted(expected_ids),
                    "predicted_citation_ids": sorted(predicted_ids),
                    "citation_set_exact": exact_citations,
                    "answer_terms_match": support_match,
                    "latency_ms": latency_ms,
                    "input_tokens": generated.usage.input_tokens,
                    "output_tokens": generated.usage.output_tokens,
                    "error": None,
                }
            )
            input_rate = _optional_rate("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION")
            output_rate = _optional_rate("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION")
            input_tokens = generated.usage.input_tokens
            output_tokens = generated.usage.output_tokens
            if (
                input_rate is not None
                and output_rate is not None
                and input_tokens is not None
                and output_tokens is not None
            ):
                usage_costs.append(
                    input_tokens * input_rate / 1_000_000 + output_tokens * output_rate / 1_000_000
                )
        except (AccessLensError, TimeoutError, ValueError, RuntimeError):
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            results.append(
                {
                    "case_id": case_id,
                    "expected_status": expected_status,
                    "predicted_status": None,
                    "status_correct": False,
                    "expected_citation_ids": sorted(expected_ids),
                    "predicted_citation_ids": [],
                    "citation_set_exact": False,
                    "answer_terms_match": None,
                    "latency_ms": latency_ms,
                    "input_tokens": None,
                    "output_tokens": None,
                    "error": "provider_or_output_validation_failed",
                }
            )

    total = len(results)
    expected_citation_cases = [
        item for item in results if item["expected_citation_ids"]
    ]
    abstention_cases = [
        item for item in results if item["expected_status"] == "insufficient_evidence"
    ]
    latencies = sorted(float(item["latency_ms"]) for item in results)
    support_cases = [
        item for item in results if item["answer_terms_match"] is not None
    ]
    metrics = {
        "case_status_accuracy": sum(bool(item["status_correct"]) for item in results) / total,
        "citation_accuracy": (
            sum(bool(item["citation_set_exact"]) for item in expected_citation_cases)
            / len(expected_citation_cases)
            if expected_citation_cases
            else None
        ),
        "citation_accuracy_definition": (
            "Fraction of answer/conflict cases whose returned citation ID set "
            "exactly matches the gold permitted set."
        ),
        "abstention_accuracy": (
            sum(
                (item["predicted_status"] == "insufficient_evidence")
                == (item["expected_status"] == "insufficient_evidence")
                for item in results
            )
            / total
        ),
        "abstention_positive_cases": len(abstention_cases),
        "answer_term_match_rate": (
            sum(bool(item["answer_terms_match"]) for item in support_cases) / len(support_cases)
            if support_cases
            else None
        ),
        "p50_latency_ms": _percentile(latencies, 0.50),
        "p95_latency_ms": _percentile(latencies, 0.95),
        "measured_provider_cost_usd": sum(usage_costs) if usage_costs else None,
        "provider_cost_note": (
            "Estimated from supplied per-million-token rates. Null means rates were not configured."
        ),
    }
    return {
        **base,
        "status": (
            "complete" if all(item["error"] is None for item in results) else "failed"
        ),
        "model_provider": getattr(provider, "provider", "configured"),
        "model_id": getattr(provider, "model_id", "unknown"),
        "metrics": metrics,
        "cases": results,
        "limitations": [
            "Citation set and abstention metrics are measured against the labeled synthetic cases.",
            "Answer phrase matching is a simple substring check; it does not "
            "establish semantic faithfulness.",
            "This evaluation does not measure retrieval recall or real-document quality.",
        ],
    }


def _passage(item: dict[str, Any]) -> RetrievedPassage:
    excerpt = item["text"]
    digest = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()
    effective_start = date.fromisoformat(item["effective_start"])
    citation = CitationResponse(
        citation_id=item["citation_id"],
        version_id=item["version_id"],
        passage_id=item["passage_id"],
        start_offset=0,
        end_offset=len(excerpt),
        content_hash=digest,
        query_date_mode="current",
        as_of=date(2027, 2, 1),
        title=item["title"],
        version_label=item["version_label"],
        effective_start=effective_start,
        effective_end=None,
        excerpt=excerpt,
    )
    return RetrievedPassage(citation, lexical_match_terms=2, vector_similarity=0.0)


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    return values[max(0, math.ceil(quantile * len(values)) - 1)]


def _optional_rate(name: str) -> float | None:
    value = os.getenv(name)
    if value is None:
        return None
    try:
        rate = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a non-negative number") from error
    if rate < 0:
        raise ValueError(f"{name} must be a non-negative number")
    return rate


def _preflight_live_budget(case_count: int) -> None:
    input_rate = _optional_rate("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION")
    output_rate = _optional_rate("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION")
    budget_raw = os.getenv("ACCESSLENS_EVAL_MAX_COST_USD")
    if input_rate is None or output_rate is None or budget_raw is None:
        raise ValueError(
            "live evaluation requires input/output token rates and "
            "ACCESSLENS_EVAL_MAX_COST_USD as a spending ceiling"
        )
    try:
        max_cost = float(budget_raw)
    except ValueError as error:
        raise ValueError("ACCESSLENS_EVAL_MAX_COST_USD must be a non-negative number") from error
    if max_cost < 0:
        raise ValueError("ACCESSLENS_EVAL_MAX_COST_USD must be a non-negative number")
    worst_case_cost = case_count * (
        MAX_EVIDENCE_CONTEXT_TOKENS * input_rate
        + MAX_MODEL_OUTPUT_TOKENS * output_rate
    ) / 1_000_000
    if worst_case_cost > max_cost:
        raise ValueError(
            "live evaluation worst-case token estimate exceeds "
            "ACCESSLENS_EVAL_MAX_COST_USD"
        )


if __name__ == "__main__":
    main()
