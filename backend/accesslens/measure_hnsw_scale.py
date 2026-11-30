from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import random
import time
from pathlib import Path
from statistics import median
from typing import Any

import asyncpg  # type: ignore[import-untyped]

PROFILES = ("LENA", "THEO", "AMINA")
DIMENSIONS = 64
TOP_K = 20
DEFAULT_ROWS = 20_000
DEFAULT_QUERIES_PER_PROFILE = 10
DEFAULT_SELECTIVITY = 0.05
DEFAULT_SEED = 20261130
EF_SEARCH_VALUES = (100, 200, 400)
INDEX_NAME = "accesslens_scale_bench_hnsw_idx"

_QUERY = """
    SELECT row_id
    FROM accesslens_scale_bench
    ORDER BY embedding <=> $1::public.vector(64)
    LIMIT $2
"""


def _unit_vector(rng: random.Random) -> tuple[float, ...]:
    components = [rng.gauss(0.0, 1.0) for _ in range(DIMENSIONS)]
    norm = math.sqrt(sum(component * component for component in components))
    return tuple(component / norm for component in components)


def _vector_literal(vector: tuple[float, ...]) -> str:
    return "[" + ",".join(f"{component:.8f}" for component in vector) + "]"


def _generate_rows(
    row_count: int, seed: int, selectivity: float
) -> tuple[list[tuple[int, list[str], str]], str]:
    if row_count < 1:
        raise ValueError("row_count must be positive")
    if not 0.0 < selectivity < 1.0:
        raise ValueError("selectivity must be between zero and one")

    rng = random.Random(seed)
    digest = hashlib.sha256()
    rows: list[tuple[int, list[str], str]] = []
    for row_id in range(row_count):
        allowed = [profile for profile in PROFILES if rng.random() < selectivity]
        vector = _vector_literal(_unit_vector(rng))
        digest.update(f"{row_id}\t{','.join(allowed)}\t{vector}\n".encode("ascii"))
        rows.append((row_id, allowed, vector))
    return rows, digest.hexdigest()


def _contains_index(value: object, index_name: str) -> bool:
    if isinstance(value, str):
        try:
            return _contains_index(json.loads(value), index_name)
        except json.JSONDecodeError:
            return False
    if isinstance(value, dict):
        if value.get("Index Name") == index_name:
            return True
        return any(_contains_index(child, index_name) for child in value.values())
    if isinstance(value, list):
        return any(_contains_index(child, index_name) for child in value)
    return False


def _plan_nodes(value: object) -> list[dict[str, str]]:
    nodes: list[dict[str, str]] = []
    if isinstance(value, str):
        try:
            return _plan_nodes(json.loads(value))
        except json.JSONDecodeError:
            return nodes
    if isinstance(value, dict):
        node_type = value.get("Node Type")
        if isinstance(node_type, str):
            node = {"node_type": node_type}
            index_name = value.get("Index Name")
            if isinstance(index_name, str):
                node["index_name"] = index_name
            nodes.append(node)
        for child in value.values():
            nodes.extend(_plan_nodes(child))
    elif isinstance(value, list):
        for child in value:
            nodes.extend(_plan_nodes(child))
    return nodes


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        raise ValueError("cannot calculate a percentile from no measurements")
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[index]


async def _measure(
    dsn: str,
    *,
    commit: str,
    output_path: Path,
    row_count: int,
    queries_per_profile: int,
    selectivity: float,
    seed: int,
) -> dict[str, Any]:
    rows, dataset_hash = _generate_rows(row_count, seed, selectivity)
    connection = await asyncpg.connect(dsn, command_timeout=180)
    try:
        async with connection.transaction():
            await connection.execute(
                """
                CREATE TEMP TABLE accesslens_scale_bench (
                    row_id bigint PRIMARY KEY,
                    allowed_profiles text[] NOT NULL,
                    embedding public.vector(64) NOT NULL
                ) ON COMMIT DROP
                """
            )
            await connection.execute(
                "ALTER TABLE accesslens_scale_bench ENABLE ROW LEVEL SECURITY"
            )
            await connection.execute(
                "ALTER TABLE accesslens_scale_bench FORCE ROW LEVEL SECURITY"
            )
            await connection.execute(
                """
                CREATE POLICY scale_bench_profile_filter
                ON accesslens_scale_bench
                FOR SELECT
                USING (
                    current_setting('app.demo_profile_id', true) = ANY (allowed_profiles)
                )
                """
            )
            await connection.execute(
                """
                CREATE POLICY scale_bench_fixture_insert
                ON accesslens_scale_bench
                FOR INSERT
                WITH CHECK (true)
                """
            )
            for start in range(0, len(rows), 1000):
                await connection.executemany(
                    """
                    INSERT INTO accesslens_scale_bench (row_id, allowed_profiles, embedding)
                    VALUES ($1, $2, $3::public.vector(64))
                    """,
                    rows[start : start + 1000],
                )
            await connection.execute(
                f"""
                CREATE INDEX {INDEX_NAME}
                ON accesslens_scale_bench
                USING hnsw (embedding public.vector_cosine_ops)
                WITH (m = 16, ef_construction = 64)
                """
            )
            await connection.execute("ANALYZE accesslens_scale_bench")

            database = await connection.fetchrow(
                """
                SELECT current_user AS role_name,
                       current_setting('server_version') AS postgres_version,
                       extension.extversion AS pgvector_version
                FROM pg_catalog.pg_extension AS extension
                WHERE extension.extname = 'vector'
                """
            )
            if database is None or database["role_name"] != "accesslens_runtime":
                role_name = None if database is None else database["role_name"]
                raise RuntimeError(
                    f"scale benchmark must run as accesslens_runtime, got {role_name}"
                )

            query_summaries: list[dict[str, Any]] = []
            exact_latencies: list[float] = []
            hnsw_latencies: dict[int, list[float]] = {
                ef_search: [] for ef_search in EF_SEARCH_VALUES
            }
            recalls_by_ef: dict[int, list[float]] = {
                ef_search: [] for ef_search in EF_SEARCH_VALUES
            }
            visible_counts: dict[str, int] = {}
            for profile_index, profile in enumerate(PROFILES):
                await connection.execute(
                    "SELECT set_config('app.demo_profile_id', $1, true)", profile
                )
                visible_count = int(
                    await connection.fetchval(
                        "SELECT count(*) FROM accesslens_scale_bench"
                    )
                )
                visible_counts[profile] = visible_count
                if visible_count < TOP_K:
                    raise RuntimeError(
                        f"profile {profile} sees only {visible_count} rows; need at least {TOP_K}"
                    )

                rng = random.Random(seed + 1_000_003 * (profile_index + 1))
                await connection.execute("SET LOCAL plan_cache_mode = 'force_custom_plan'")
                await connection.execute("SET LOCAL hnsw.ef_search = '100'")
                await connection.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")

                await connection.execute("SET LOCAL enable_indexscan = off")
                await connection.execute("SET LOCAL enable_indexonlyscan = off")
                await connection.execute("SET LOCAL enable_bitmapscan = off")
                await connection.execute("SET LOCAL enable_seqscan = on")
                exact_plan = await connection.fetchval(
                    f"EXPLAIN (FORMAT JSON) {_QUERY}",
                    _vector_literal(_unit_vector(rng)),
                    TOP_K,
                )
                if _contains_index(exact_plan, INDEX_NAME):
                    raise RuntimeError("exact-control plan unexpectedly used the HNSW index")

                await connection.execute("SET LOCAL enable_indexscan = on")
                await connection.execute("SET LOCAL enable_indexonlyscan = on")
                await connection.execute("SET LOCAL enable_bitmapscan = off")
                await connection.execute("SET LOCAL enable_seqscan = off")
                await connection.execute("SET LOCAL enable_sort = off")
                approximate_plan = await connection.fetchval(
                    f"EXPLAIN (FORMAT JSON) {_QUERY}",
                    _vector_literal(_unit_vector(rng)),
                    TOP_K,
                )
                if not _contains_index(approximate_plan, INDEX_NAME):
                    raise RuntimeError(
                        "filtered scale plan omitted HNSW: "
                        f"{json.dumps(_plan_nodes(approximate_plan), sort_keys=True)}"
                    )

                query_vectors = [
                    _vector_literal(_unit_vector(rng))
                    for _ in range(queries_per_profile)
                ]
                exact_results: list[set[int]] = []
                for query_vector in query_vectors:
                    await connection.execute("SET LOCAL enable_indexscan = off")
                    await connection.execute("SET LOCAL enable_indexonlyscan = off")
                    await connection.execute("SET LOCAL enable_bitmapscan = off")
                    await connection.execute("SET LOCAL enable_seqscan = on")
                    started = time.perf_counter()
                    exact_rows = await connection.fetch(_QUERY, query_vector, TOP_K)
                    exact_ms = (time.perf_counter() - started) * 1000
                    exact_ids = {int(row["row_id"]) for row in exact_rows}
                    if len(exact_ids) != TOP_K:
                        raise RuntimeError(
                            f"exact authorized scale query returned {len(exact_ids)} rows"
                        )
                    exact_results.append(exact_ids)
                    exact_latencies.append(exact_ms)

                for ef_search in EF_SEARCH_VALUES:
                    await connection.execute(
                        f"SET LOCAL hnsw.ef_search = '{ef_search}'"
                    )
                    # Warm once per profile and search setting before recording timings.
                    await connection.fetch(_QUERY, query_vectors[0], TOP_K)
                    for query_index, (query_vector, exact_ids) in enumerate(
                        zip(query_vectors, exact_results, strict=True)
                    ):
                        await connection.execute("SET LOCAL enable_indexscan = on")
                        await connection.execute("SET LOCAL enable_indexonlyscan = on")
                        await connection.execute("SET LOCAL enable_bitmapscan = off")
                        await connection.execute("SET LOCAL enable_seqscan = off")
                        await connection.execute("SET LOCAL enable_sort = off")
                        started = time.perf_counter()
                        approximate_rows = await connection.fetch(_QUERY, query_vector, TOP_K)
                        hnsw_ms = (time.perf_counter() - started) * 1000
                        approximate_ids = {int(row["row_id"]) for row in approximate_rows}
                        recall = len(exact_ids & approximate_ids) / len(exact_ids)
                        hnsw_latencies[ef_search].append(hnsw_ms)
                        recalls_by_ef[ef_search].append(recall)
                        query_summaries.append(
                            {
                                "profile_id": profile,
                                "query_index": query_index,
                                "ef_search": ef_search,
                                "exact_count": len(exact_ids),
                                "hnsw_count": len(approximate_ids),
                                "recall_at_20": recall,
                                "hnsw_ms": round(hnsw_ms, 3),
                            }
                        )

            primary_recalls = recalls_by_ef[100]
            ef_search_summary = [
                {
                    "ef_search": ef_search,
                    "mean_recall_at_20": sum(recalls_by_ef[ef_search])
                    / len(recalls_by_ef[ef_search]),
                    "minimum_recall_at_20": min(recalls_by_ef[ef_search]),
                    "hnsw_latency_ms": {
                        "median": median(hnsw_latencies[ef_search]),
                        "p95": _percentile(hnsw_latencies[ef_search], 0.95),
                    },
                }
                for ef_search in EF_SEARCH_VALUES
            ]
            report = {
                "report_version": "hnsw-scale-rls-v2",
                "commit": commit,
                "dataset_version": "accesslens-scale-random-v1",
                "dataset_sha256": dataset_hash,
                "measurement": {
                    "postgres_version": str(database["postgres_version"]),
                    "pgvector_version": str(database["pgvector_version"]),
                    "database_role": str(database["role_name"]),
                    "temporary_table_rls_forced": True,
                    "authorization_method": (
                        "isolated temporary-table RLS using allowed profile labels; "
                        "stress fixture only, not the canonical AccessLens grant policy"
                    ),
                    "row_count": row_count,
                    "dimensions": DIMENSIONS,
                    "top_k": TOP_K,
                    "query_count": queries_per_profile * len(PROFILES),
                    "comparison_count": len(query_summaries),
                    "queries_per_profile": queries_per_profile,
                    "profile_count": len(PROFILES),
                    "requested_filter_selectivity": selectivity,
                    "visible_rows_by_profile": visible_counts,
                    "seed": seed,
                    "hnsw_m": 16,
                    "hnsw_ef_construction": 64,
                    "hnsw_ef_search_values": list(EF_SEARCH_VALUES),
                    "hnsw_iterative_scan": "strict_order",
                    "exact_control": "sequential scan with index scans disabled",
                    "approximate_control": (
                        f"forced {INDEX_NAME} plan; plan checked before execution"
                    ),
                    "mean_recall_at_20": sum(primary_recalls) / len(primary_recalls),
                    "minimum_recall_at_20": min(primary_recalls),
                    "exact_latency_ms": {
                        "median": median(exact_latencies),
                        "p95": _percentile(exact_latencies, 0.95),
                    },
                    "ef_search_sweep": ef_search_summary,
                    "current_runtime_setting": 100,
                    "vector_provenance": (
                        "Seeded random 64-dimensional vectors; cardinality and filtered-index "
                        "stress only, not embeddings or semantic retrieval quality."
                    ),
                    "queries": query_summaries,
                },
            }
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            return report
    finally:
        await connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure HNSW filtered recall and latency at a larger synthetic scale."
    )
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", "local"))
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/accesslens-hnsw-scale.json")
    )
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    parser.add_argument(
        "--queries-per-profile", type=int, default=DEFAULT_QUERIES_PER_PROFILE
    )
    parser.add_argument("--selectivity", type=float, default=DEFAULT_SELECTIVITY)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    if args.queries_per_profile < 1:
        raise SystemExit("--queries-per-profile must be positive")
    dsn = os.environ.get("ACCESSLENS_TEST_RUNTIME_DSN")
    if not dsn:
        raise SystemExit("ACCESSLENS_TEST_RUNTIME_DSN must use the restricted runtime role")

    report = asyncio.run(
        _measure(
            dsn,
            commit=args.commit,
            output_path=args.output,
            row_count=args.rows,
            queries_per_profile=args.queries_per_profile,
            selectivity=args.selectivity,
            seed=args.seed,
        )
    )
    measurement = report["measurement"]
    sweep = "; ".join(
        f"ef_search={item['ef_search']} mean={item['mean_recall_at_20']:.4f} "
        f"min={item['minimum_recall_at_20']:.4f} "
        f"p95={item['hnsw_latency_ms']['p95']:.3f}ms"
        for item in measurement["ef_search_sweep"]
    )
    print(
        "Scale HNSW RLS fixture: "
        f"rows={measurement['row_count']}, queries={measurement['query_count']}, "
        f"comparisons={measurement['comparison_count']}; "
        f"ef_search sweep: {sweep} (synthetic random vectors)"
    )


if __name__ == "__main__":
    main()
