from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]

from .domain import EVALUATION_DATE
from .models import ProfileId
from .postgres import PostgresContentRepository
from .provider import OpenAIResponsesProvider
from .services import AccessLensService, citation_ref, evidence_qualifies

DATASET_VERSION = "accesslens-eval-v1.0"


async def run_retrieval_evaluation(
    runtime_dsn: str,
    evaluation_dsn: str,
    commit: str,
    output_path: Path,
    *,
    include_live_model: bool = False,
) -> dict[str, Any]:
    cases = await _load_cases(evaluation_dsn)
    if not cases:
        raise ValueError("the protected evaluation dataset is empty")
    dataset_hash = hashlib.sha256(_canonical_dataset_bytes(cases)).hexdigest()
    repository = PostgresContentRepository(
        runtime_dsn, min_size=1, max_size=2, command_timeout=8
    )
    live_provider = None
    if include_live_model:
        live_provider = OpenAIResponsesProvider.from_env()
        if live_provider is None or not live_provider.verified:
            raise RuntimeError(
                "live evaluation requires an API key, model, and "
                "ACCESSLENS_LIVE_MODEL_VERIFIED=true"
            )
        _preflight_live_budget(len(cases), 3_000, 500)
    await repository.open()
    try:
        results: list[dict[str, Any]] = []
        for case in cases:
            profile_id = ProfileId(case["profile_id"])
            as_of: date = case["expected_as_of"]
            if as_of != EVALUATION_DATE:
                raise ValueError("the seeded evaluation date must remain 2027-02-01")
            started = time.perf_counter()
            snapshot = await repository.begin_request(profile_id)
            retrieved = await repository.search_authorized(
                profile_id, case["question"], as_of, snapshot
            )
            eligible = [item for item in retrieved if evidence_qualifies(item, case["question"])]
            await repository.recheck_citations(
                profile_id, [citation_ref(item.citation) for item in eligible], snapshot
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)

            expected_ids = {str(value) for value in case["expected_citation_ids"]}
            retrieved_ids = {item.citation.citation_id for item in eligible}
            forbidden_versions = {str(value) for value in case["forbidden_version_ids"]}
            observed_versions = {item.citation.version_id for item in retrieved}
            predicted_status = "answer" if eligible else "insufficient_evidence"
            expected_status = case["expected_status"]
            recall = (
                len(expected_ids & retrieved_ids) / len(expected_ids) if expected_ids else None
            )
            results.append(
                {
                    "case_id": case["case_id"],
                    "profile_id": profile_id.value,
                    "expected_status": expected_status,
                    "retrieval_status": predicted_status,
                    "status_correct": predicted_status == expected_status,
                    "expected_citation_count": len(expected_ids),
                    "retrieved_citation_count": len(retrieved_ids),
                    "gold_citation_recall_at_5": recall,
                    "forbidden_version_candidates": len(
                        forbidden_versions & observed_versions
                    ),
                    "latency_ms": elapsed_ms,
                }
            )
        live_report = (
            await _run_live_cases(repository, live_provider, cases)
            if live_provider is not None
            else None
        )
    finally:
        await repository.close()

    answer_cases = [item for item in results if item["expected_citation_count"] > 0]
    latencies = [float(item["latency_ms"]) for item in results]
    recall_values = [float(item["gold_citation_recall_at_5"]) for item in answer_cases]
    total_expected_citations = sum(item["expected_citation_count"] for item in answer_cases)
    total_retrieved_gold = sum(
        item["expected_citation_count"] * float(item["gold_citation_recall_at_5"])
        for item in answer_cases
    )
    status_accuracy = sum(bool(item["status_correct"]) for item in results) / len(results)
    report = {
        "report_version": "postgres-retrieval-evaluation-v1",
        "status": (
            "failed"
            if live_report is not None and live_report["status"] != "complete"
            else "complete"
        ),
        "mode": (
            "postgres_retrieval_then_live_model"
            if live_report is not None
            else "postgres_retrieval_only_no_model"
        ),
        "commit": commit,
        "dataset_version": DATASET_VERSION,
        "dataset_sha256": dataset_hash,
        "evaluation_date": EVALUATION_DATE.isoformat(),
        "configuration": {
            "runtime_role": "accesslens_runtime",
            "answer_key_role": "accesslens_eval_runner",
            "retrieval_result_limit": 5,
            "model_provider_calls": 0,
        },
        "metrics": {
            "case_count": len(results),
            "retrieval_status_accuracy": status_accuracy,
            "retrieval_abstention_accuracy": status_accuracy,
            "gold_citation_recall_at_5": (
                total_retrieved_gold / total_expected_citations
                if total_expected_citations
                else None
            ),
            "all_gold_citations_retrieved_rate": (
                sum(value == 1.0 for value in recall_values) / len(recall_values)
                if recall_values
                else None
            ),
            "forbidden_version_candidate_count": sum(
                int(item["forbidden_version_candidates"]) for item in results
            ),
            "retrieval_p50_latency_ms": _percentile(latencies, 0.50),
            "retrieval_p95_latency_ms": _percentile(latencies, 0.95),
            "measured_model_cost_usd": None,
        },
        "live_answer_evaluation": live_report,
        "cases": results,
        "limitations": [
            "This measures PostgreSQL authorized retrieval and its evidence threshold, "
            "not model answers.",
            "The six labeled cases use fictional seeded documents and deterministic "
            "fixture-hash vectors.",
            "Latency is a small CI workload measurement, not a production p95 or SLO.",
            "Citation recall does not establish semantic claim support or answer faithfulness.",
        ],
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


async def _load_cases(evaluation_dsn: str) -> list[dict[str, Any]]:
    connection = await asyncpg.connect(evaluation_dsn, command_timeout=8)
    try:
        login_role = await connection.fetchval("SELECT current_user")
        if login_role != "accesslens_migrator":
            raise RuntimeError("evaluation DSN must use accesslens_migrator")
        await connection.execute("SET ROLE accesslens_eval_runner")
        if await connection.fetchval("SELECT current_user") != "accesslens_eval_runner":
            raise RuntimeError("evaluation labels require accesslens_eval_runner")
        rows = await connection.fetch(
            """SELECT case_id, profile_id, question, expected_status, expected_answer,
                      expected_citation_ids, forbidden_version_ids, expected_as_of
                 FROM accesslens.evaluation_cases
                WHERE dataset_version = $1
                ORDER BY case_id""",
            DATASET_VERSION,
        )
        return [dict(row) for row in rows]
    finally:
        await connection.close()


def _canonical_dataset_bytes(cases: list[dict[str, Any]]) -> bytes:
    canonical = [
        {
            "case_id": case["case_id"],
            "profile_id": case["profile_id"],
            "question": case["question"],
            "expected_status": case["expected_status"],
            "expected_answer": case["expected_answer"],
            "expected_citation_ids": sorted(str(value) for value in case["expected_citation_ids"]),
            "forbidden_version_ids": sorted(str(value) for value in case["forbidden_version_ids"]),
            "expected_as_of": case["expected_as_of"].isoformat(),
        }
        for case in cases
    ]
    return json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")


async def _run_live_cases(
    repository: PostgresContentRepository,
    provider: OpenAIResponsesProvider,
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    service = AccessLensService(repository, provider, data_mode="postgresql")
    results: list[dict[str, Any]] = []
    for case in cases:
        started = time.perf_counter()
        try:
            answer = await service.live_question(
                ProfileId(case["profile_id"]), case["question"], case["case_id"]
            )
            latency_ms = round((time.perf_counter() - started) * 1000, 3)
            expected_ids = {str(value) for value in case["expected_citation_ids"]}
            actual_ids = {citation.citation_id for citation in answer.citations}
            expected_answer = case["expected_answer"]
            answer_text = " ".join(claim.text for claim in answer.claims).casefold()
            expected_terms = (
                re.findall(r"[\w$]+", expected_answer.casefold())
                if expected_answer
                else []
            )
            results.append(
                {
                    "case_id": case["case_id"],
                    "expected_status": case["expected_status"],
                    "predicted_status": answer.status,
                    "status_correct": answer.status == case["expected_status"],
                    "citation_set_exact": actual_ids == expected_ids,
                    "expected_citation_count": len(expected_ids),
                    "returned_citation_count": len(actual_ids),
                    "expected_answer_terms_match": (
                        all(term in answer_text for term in expected_terms)
                        if expected_terms and answer.status == "answer"
                        else None
                    ),
                    "latency_ms": latency_ms,
                    "input_tokens": answer.provenance.input_tokens,
                    "output_tokens": answer.provenance.output_tokens,
                    "provider_calls": int(answer.mode == "live_model"),
                    "error": None,
                }
            )
        except Exception as error:
            latency_ms = round((time.perf_counter() - started) * 1000, 3)
            results.append(
                {
                    "case_id": case["case_id"],
                    "expected_status": case["expected_status"],
                    "predicted_status": None,
                    "status_correct": False,
                    "citation_set_exact": False,
                    "expected_citation_count": len(case["expected_citation_ids"]),
                    "returned_citation_count": 0,
                    "expected_answer_terms_match": None,
                    "latency_ms": latency_ms,
                    "input_tokens": None,
                    "output_tokens": None,
                    "provider_calls": 0,
                    "error": type(error).__name__,
                }
            )

    total = len(results)
    citation_cases = [item for item in results if item["expected_citation_count"] > 0]
    latencies = [float(item["latency_ms"]) for item in results]
    term_cases = [item for item in results if item["expected_answer_terms_match"] is not None]
    input_rate = _optional_rate("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION")
    output_rate = _optional_rate("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION")
    estimated_cost = None
    if input_rate is not None and output_rate is not None:
        estimated_cost = sum(
            (int(item["input_tokens"]) * input_rate + int(item["output_tokens"]) * output_rate)
            / 1_000_000
            for item in results
            if item["input_tokens"] is not None and item["output_tokens"] is not None
        )
    abstention_correct = sum(
        (item["predicted_status"] == "insufficient_evidence")
        == (item["expected_status"] == "insufficient_evidence")
        for item in results
    )
    return {
        "status": "complete" if all(item["error"] is None for item in results) else "failed",
        "mode": "postgres_retrieval_then_live_model",
        "provider": provider.provider,
        "model_id": provider.model_id,
        "metrics": {
            "case_count": total,
            "provider_calls": sum(int(item["provider_calls"]) for item in results),
            "citation_set_accuracy": (
                sum(bool(item["citation_set_exact"]) for item in citation_cases)
                / len(citation_cases)
                if citation_cases
                else None
            ),
            "abstention_accuracy": abstention_correct / total,
            "answer_term_match_rate": (
                sum(bool(item["expected_answer_terms_match"]) for item in term_cases)
                / len(term_cases)
                if term_cases
                else None
            ),
            "p50_latency_ms": _percentile(latencies, 0.50),
            "p95_latency_ms": _percentile(latencies, 0.95),
            "estimated_provider_cost_usd": estimated_cost,
            "cost_note": (
                "Estimated from configured per-million-token rates; null when pricing rates "
                "were not supplied. Retrieval-only abstentions incur no model call."
            ),
        },
        "cases": results,
        "limitations": [
            "Answers use the production PostgreSQL retrieval and permission-check path.",
            "The six fixed-date cases include answerable and inaccessible-only scenarios, "
            "but no conflicting accessible policy case.",
            "Citation set agreement is not semantic claim support; answer-term matching is "
            "a simple lexical check and needs expert review for stronger claims.",
            "The small fictional corpus is not a measure of real-world retrieval quality.",
        ],
    }


def _optional_rate(name: str) -> float | None:
    value = os.getenv(name)
    if value is None:
        return None
    try:
        rate = float(value)
    except ValueError as error:
        raise ValueError(f"{name} must be a non-negative number") from error
    if rate < 0:
        raise ValueError(f"{name} must be a non-negative number") from None
    return rate


def _preflight_live_budget(case_count: int, max_input_tokens: int, max_output_tokens: int) -> None:
    input_rate = _optional_rate("ACCESSLENS_EVAL_INPUT_USD_PER_MILLION")
    output_rate = _optional_rate("ACCESSLENS_EVAL_OUTPUT_USD_PER_MILLION")
    budget_raw = os.getenv("ACCESSLENS_EVAL_MAX_COST_USD")
    if input_rate is None or output_rate is None or budget_raw is None:
        raise RuntimeError(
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
        max_input_tokens * input_rate + max_output_tokens * output_rate
    ) / 1_000_000
    if worst_case_cost > max_cost:
        raise RuntimeError(
            "live evaluation worst-case token estimate exceeds "
            "ACCESSLENS_EVAL_MAX_COST_USD"
        )


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(len(ordered) * percentile + 0.999999) - 1))
    return round(ordered[index], 3)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure permission-filtered PostgreSQL retrieval on labeled fictional cases."
    )
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, default=Path("artifacts/accesslens-retrieval.json"))
    parser.add_argument(
        "--include-live-model",
        action="store_true",
        help="Call a verified provider after real PostgreSQL retrieval; incurs provider usage.",
    )
    args = parser.parse_args()
    runtime_dsn = os.getenv("ACCESSLENS_TEST_RUNTIME_DSN")
    evaluation_dsn = os.getenv("ACCESSLENS_TEST_MIGRATION_DSN")
    if not runtime_dsn or not evaluation_dsn:
        raise SystemExit(
            "ACCESSLENS_TEST_RUNTIME_DSN and ACCESSLENS_TEST_MIGRATION_DSN are required"
        )
    report = asyncio.run(
        run_retrieval_evaluation(
            runtime_dsn,
            evaluation_dsn,
            args.commit,
            args.output,
            include_live_model=args.include_live_model,
        )
    )
    metrics = report["metrics"]
    print(
        "PostgreSQL retrieval B0: "
        f"cases={metrics['case_count']}, "
        f"gold_recall@5={metrics['gold_citation_recall_at_5']:.4f}, "
        f"abstention={metrics['retrieval_abstention_accuracy']:.4f}, "
        f"forbidden_candidates={metrics['forbidden_version_candidate_count']}, "
        f"p95={metrics['retrieval_p95_latency_ms']} ms (small synthetic CI workload)"
    )
    if report["status"] != "complete":
        raise SystemExit(1)
    live_report = report.get("live_answer_evaluation")
    if live_report is not None:
        print(
            "PostgreSQL live answers: "
            f"status={live_report['status']}, "
            f"provider_calls={live_report['metrics']['provider_calls']}, "
            f"citation_set_accuracy={live_report['metrics']['citation_set_accuracy']}, "
            f"abstention_accuracy={live_report['metrics']['abstention_accuracy']}, "
            f"p95={live_report['metrics']['p95_latency_ms']} ms"
        )
        if live_report["status"] != "complete":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
