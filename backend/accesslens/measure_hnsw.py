from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from uuid import UUID

from .domain import EVALUATION_DATE
from .models import ProfileId
from .postgres import EMBEDDING_MODEL_ID, PostgresContentRepository, vector_literal

TOP_K = 20
VECTOR_SQL = """
    SELECT passage.passage_id
    FROM accesslens.passages AS passage
    ORDER BY passage.embedding <=> $1::text::public.vector
    LIMIT 20
"""
DATASET_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "evaluation" / "live-cases-v1.json"
)
HNSW_INDEX = "passages_embedding_hnsw_idx"


def _uses_index(value: object, index_name: str) -> bool:
    if isinstance(value, dict):
        if value.get("Index Name") == index_name:
            return True
        return any(_uses_index(child, index_name) for child in value.values())
    if isinstance(value, list):
        return any(_uses_index(child, index_name) for child in value)
    return False


def _decode_plan(value: object) -> object:
    return json.loads(value) if isinstance(value, str) else value


def _plan_nodes(value: object) -> list[dict[str, str]]:
    nodes: list[dict[str, str]] = []
    if isinstance(value, dict):
        node_type = value.get("Node Type")
        if isinstance(node_type, str):
            item = {"node_type": node_type}
            index_name = value.get("Index Name")
            relation_name = value.get("Relation Name")
            if isinstance(index_name, str):
                item["index_name"] = index_name
            if isinstance(relation_name, str):
                item["relation_name"] = relation_name
            nodes.append(item)
        for child in value.values():
            nodes.extend(_plan_nodes(child))
    elif isinstance(value, list):
        for child in value:
            nodes.extend(_plan_nodes(child))
    return nodes


async def _measure(dsn: str, commit: str, output_path: Path) -> dict[str, Any]:
    dataset_bytes = DATASET_PATH.read_bytes()
    dataset_hash = hashlib.sha256(dataset_bytes).hexdigest()
    dataset = json.loads(dataset_bytes)
    cases = dataset.get("cases")
    if (
        dataset.get("synthetic_fiction_only") is not True
        or not isinstance(cases, list)
        or not cases
    ):
        raise ValueError("HNSW benchmark requires the non-empty synthetic fictional case set")

    repository = PostgresContentRepository(dsn, min_size=1, max_size=1, command_timeout=15)
    await repository.open()
    try:
        summaries: list[dict[str, Any]] = []
        database_info: dict[str, str] | None = None
        for profile_value in ("LENA", "THEO", "AMINA"):
            profile_id = ProfileId(profile_value)
            for case in cases:
                case_id = case.get("case_id")
                question = case.get("question")
                if not isinstance(case_id, str) or not isinstance(question, str):
                    raise ValueError("each benchmark case requires an ID and a question")
                query_vector = vector_literal(question)

                async with repository._request_context(profile_id, EVALUATION_DATE) as (
                    connection,
                    snapshot,
                ):
                    if database_info is None:
                        database = await connection.fetchrow(
                            """
                            SELECT current_setting('server_version') AS postgres_version,
                                   extension.extversion AS pgvector_version
                            FROM pg_catalog.pg_extension AS extension
                            WHERE extension.extname = 'vector'
                            """
                        )
                        if database is None:
                            raise RuntimeError("pgvector is unavailable")
                        database_info = {
                            "postgres_version": str(database["postgres_version"]),
                            "pgvector_version": str(database["pgvector_version"]),
                        }

                    generation_id = UUID(snapshot.generation)
                    await connection.execute("SET LOCAL plan_cache_mode = 'force_custom_plan'")
                    await connection.execute("SET LOCAL hnsw.ef_search = '100'")
                    await connection.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")

                    visible_count = await connection.fetchval(
                        "SELECT count(*) FROM accesslens.passages WHERE generation_id = $1::uuid",
                        generation_id,
                    )
                    if not visible_count:
                        raise RuntimeError(
                            f"no authorized fixture passages for profile {profile_value}"
                        )
                    embedding_model_id = await connection.fetchval(
                        """
                        SELECT embedding_model_id
                        FROM accesslens.passages
                        WHERE generation_id = $1::uuid
                        LIMIT 1
                        """,
                        generation_id,
                    )
                    if embedding_model_id != EMBEDDING_MODEL_ID:
                        raise RuntimeError(
                            "authorized fixture passages use an unexpected embedding model"
                        )

                    await connection.execute("SET LOCAL enable_indexscan = off")
                    await connection.execute("SET LOCAL enable_indexonlyscan = off")
                    await connection.execute("SET LOCAL enable_bitmapscan = off")
                    await connection.execute("SET LOCAL enable_seqscan = on")
                    exact_plan = _decode_plan(
                        await connection.fetchval(
                            f"EXPLAIN (FORMAT JSON) {VECTOR_SQL}",
                            query_vector,
                        )
                    )
                    if _uses_index(exact_plan, HNSW_INDEX):
                        raise RuntimeError("exact-search control unexpectedly used the HNSW index")
                    exact_rows = await connection.fetch(VECTOR_SQL, query_vector)
                    exact_ids = {str(row["passage_id"]) for row in exact_rows}

                    await connection.execute("SET LOCAL enable_indexscan = on")
                    await connection.execute("SET LOCAL enable_indexonlyscan = on")
                    await connection.execute("SET LOCAL enable_bitmapscan = off")
                    await connection.execute("SET LOCAL enable_seqscan = off")
                    await connection.execute("SET LOCAL enable_sort = off")
                    approximate_plan = _decode_plan(
                        await connection.fetchval(
                            f"EXPLAIN (FORMAT JSON) {VECTOR_SQL}",
                            query_vector,
                        )
                    )
                    if not _uses_index(approximate_plan, HNSW_INDEX):
                        raise RuntimeError(
                            "approximate-search plan omitted HNSW: "
                            f"{json.dumps(_plan_nodes(approximate_plan), sort_keys=True)}"
                        )
                    approximate_rows = await connection.fetch(
                        VECTOR_SQL, query_vector
                    )
                    approximate_ids = {str(row["passage_id"]) for row in approximate_rows}
                    if not exact_ids:
                        raise RuntimeError("exact authorized search returned no fixture passages")

                    summaries.append(
                        {
                            "profile_id": profile_value,
                            "case_id": case_id,
                            "authorized_corpus_size": int(visible_count),
                            "exact_top_k_count": len(exact_ids),
                            "hnsw_top_k_count": len(approximate_ids),
                            "recall_at_20": len(exact_ids & approximate_ids) / len(exact_ids),
                        }
                    )

        if database_info is None:
            raise RuntimeError("no benchmark queries completed")
        values = [float(item["recall_at_20"]) for item in summaries]
        report = {
            "report_version": "hnsw-filtered-recall-v1",
            "commit": commit,
            "dataset_version": dataset.get("dataset_version"),
            "dataset_sha256": dataset_hash,
            "evaluation_date": EVALUATION_DATE.isoformat(),
            "measurement": {
                "metric": "mean and minimum per-query recall@20",
                "query_count": len(summaries),
                "profile_count": 3,
                "fixture_case_count": len(cases),
                "mean_recall_at_20": sum(values) / len(values),
                "minimum_recall_at_20": min(values),
                "top_k": TOP_K,
                "hnsw_ef_search": 100,
                "hnsw_iterative_scan": "strict_order",
                "exact_control": "sequential scan with index scans disabled",
                "approximate_control": f"forced {HNSW_INDEX} plan; plan checked before execution",
                "database_role": "accesslens_runtime",
                **database_info,
                "embedding_model_id": EMBEDDING_MODEL_ID,
                "embedding_provenance": (
                    "Deterministic accesslens fixture-hash vectors; this checks filtered index "
                    "recall on a small synthetic corpus, not semantic retrieval quality."
                ),
                "queries": summaries,
            },
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report
    finally:
        await repository.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare HNSW top-k recall with exact authorized PostgreSQL search."
    )
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/accesslens-hnsw-recall.json")
    )
    args = parser.parse_args()
    dsn = os.environ.get("ACCESSLENS_TEST_RUNTIME_DSN")
    if not dsn:
        raise SystemExit("ACCESSLENS_TEST_RUNTIME_DSN must use the restricted runtime role")
    report = asyncio.run(_measure(dsn, args.commit, args.output))
    measurement = report["measurement"]
    print(
        "HNSW filtered recall@20: "
        f"mean={measurement['mean_recall_at_20']:.4f}, "
        f"min={measurement['minimum_recall_at_20']:.4f}, "
        f"queries={measurement['query_count']} "
        "(deterministic synthetic fixture vectors)"
    )


if __name__ == "__main__":
    main()
