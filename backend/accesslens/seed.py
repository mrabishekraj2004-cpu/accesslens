from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import unicodedata
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import asyncpg  # type: ignore[import-untyped]

from .domain import EVALUATION_DATE, FIXTURE_REVISION, CitationRef
from .fixtures import PREPARED_RECORDS, VERSIONS
from .models import ProfileId
from .postgres import EMBEDDING_MODEL_ID, citation_identifier, vector_literal

ROOT = Path(__file__).resolve().parents[1]
SEED_DIR = ROOT / "data" / "seed"
MANIFEST_PATH = SEED_DIR / "manifest.json"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_BATCH_BYTES = 25 * 1024 * 1024
MAX_PASSAGES = 10_000
MAX_PASSAGE_WORDS = 350
PARSER_REVISION = "accesslens-safe-text-v1"
CHUNKER_REVISION = "accesslens-seed-whole-document-v1"
DATASET_VERSION = "accesslens-eval-v1.0"
GENERATION_ID = uuid5(NAMESPACE_URL, "accesslens-generation:northstar-corpus-v1.0")
MANIFEST = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
MANIFEST_BYTES = MANIFEST_PATH.read_bytes()
MANIFEST_SHA256 = hashlib.sha256(MANIFEST_BYTES).digest()


def _sha256(value: bytes) -> bytes:
    return hashlib.sha256(value).digest()


def _stable_id(kind: str, value: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"accesslens-{kind}:{value}"))


def _normalize_source(raw: bytes, suffix: str) -> str:
    text = raw.decode("utf-8", errors="strict")
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    if "\x00" in text or any(ord(char) < 32 and char not in "\t\n" for char in text):
        raise ValueError("source contains forbidden control characters")
    if suffix == ".md":
        if re.search(r"<\s*/?\s*[a-zA-Z][^>]*>", text) or re.search(r"!\[[^]]*\]\(", text):
            raise ValueError("Markdown may not contain raw HTML or embedded images")
        text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
        text = re.sub(r"^\s{0,3}#{1,6}\s*", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"^\s*```.*$", "", text, flags=re.MULTILINE)
        text = re.sub(r"[*_`~]", "", text)
    normalized = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if not normalized:
        raise ValueError("source is empty after normalization")
    return normalized


def _validate_manifest() -> list[dict[str, Any]]:
    if MANIFEST.get("evaluation_date") != EVALUATION_DATE.isoformat():
        raise ValueError("seed evaluation date must remain 2027-02-01")
    if not MANIFEST.get("dataset_version") or not MANIFEST.get("provenance"):
        raise ValueError("manifest requires a version and fictional provenance")
    profile_ids = {profile["profile_id"] for profile in MANIFEST["profiles"]}
    if profile_ids != {profile.value for profile in ProfileId}:
        raise ValueError("manifest profile IDs do not match the fixed fictional profile set")
    versions = MANIFEST["versions"]
    if not versions or len(versions) > 50:
        raise ValueError("manifest must contain between 1 and 50 version files")
    seen_files: set[str] = set()
    seen_hashes: set[str] = set()
    total_bytes = 0
    prepared_versions: list[dict[str, Any]] = []
    for item in versions:
        filename = item.get("file", "")
        if Path(filename).name != filename or Path(filename).suffix.lower() not in {".txt", ".md"}:
            raise ValueError("seed accepts UTF-8 .txt and .md files only")
        if filename in seen_files:
            raise ValueError(f"duplicate manifest file: {filename}")
        seen_files.add(filename)
        path = (SEED_DIR / filename).resolve()
        if SEED_DIR.resolve() not in path.parents:
            raise ValueError("manifest file escaped the seed directory")
        raw = path.read_bytes()
        total_bytes += len(raw)
        if len(raw) > MAX_FILE_BYTES or total_bytes > MAX_BATCH_BYTES:
            raise ValueError("seed file or batch exceeds the configured byte limit")
        raw_hash = hashlib.sha256(raw).hexdigest()
        if raw_hash != item.get("sha256"):
            raise ValueError(f"source hash does not match manifest: {filename}")
        if raw_hash in seen_hashes:
            raise ValueError(f"duplicate file content requires maintainer review: {filename}")
        seen_hashes.add(raw_hash)
        if item.get("synthetic") is not True or item.get("maintainer_reviewed") is not True:
            raise ValueError("every source must be explicitly synthetic and reviewed")
        if not item.get("provenance_source"):
            raise ValueError("every source requires provenance")
        content = _normalize_source(raw, Path(filename).suffix.lower())
        if len(content.split()) > MAX_PASSAGE_WORDS:
            raise ValueError("seed fixture exceeds the 350-word passage bound")
        if item["fixture_id"] not in VERSIONS:
            raise ValueError("fixture ID is not in the Step 6 reviewed fictional catalog")
        expected = VERSIONS[item["fixture_id"]]
        if (
            expected.text != content
            or expected.document_id != item["document_id"]
            or expected.title != item["title"]
            or expected.version_label != item["version_label"]
            or expected.effective_start.isoformat() != item["effective_start"]
            or (expected.effective_end.isoformat() if expected.effective_end else None)
            != item["effective_end"]
            or {profile.value for profile in expected.allowed_profiles}
            != set(item["allowed_profiles"])
        ):
            raise ValueError(f"manifest disagrees with reviewed fixture: {item['fixture_id']}")
        prepared_versions.append({**item, "content": content, "raw": raw})
    if len(prepared_versions) > MAX_PASSAGES:
        raise ValueError("seed exceeds the 10,000 passage bound")
    return prepared_versions


def _citation_ref(version_id: str, passage_id: str, text: str) -> CitationRef:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return CitationRef(
        citation_id="",
        version_id=version_id,
        passage_id=passage_id,
        start_offset=0,
        end_offset=len(text),
        content_hash=digest,
        query_date_mode="current",
        as_of=EVALUATION_DATE,
    )


def _evaluation_rows(
    version_ids: dict[str, str],
    passage_ids: dict[str, str],
    citation_ids: dict[tuple[str, str], str],
) -> list[tuple[Any, ...]]:
    shared_question = "What is the 2027 travel meal allowance?"
    bonus_question = "On what date will bonuses be paid?"
    support_question = "What response time should I promise for a priority support request?"
    specs = [
        (
            "AT-J1-DB",
            "LENA",
            support_question,
            "answerable",
            "answer",
            "Four business hours.",
            ["ver-sales-v3-2"],
            ["ver-sales-v3-1"],
        ),
        (
            "AT-J2-LENA-DB",
            "LENA",
            shared_question,
            "answerable",
            "answer",
            "$60 per day for 2027 travel.",
            ["ver-travel-v1-3"],
            ["ver-field-v2-1", "ver-bonus-v1-0"],
        ),
        (
            "AT-J2-THEO-DB",
            "THEO",
            shared_question,
            "answerable",
            "answer",
            "$95 per day for Field Deployment beta-rollout travel.",
            ["ver-field-v2-1", "ver-travel-v1-3"],
            ["ver-bonus-v1-0"],
        ),
        (
            "AT-J2-AMINA-DB",
            "AMINA",
            shared_question,
            "answerable",
            "answer",
            "$60 per day for 2027 travel.",
            ["ver-travel-v1-3"],
            ["ver-field-v2-1"],
        ),
        (
            "AT-J3-LENA-DB",
            "LENA",
            bonus_question,
            "inaccessible_only",
            "insufficient_evidence",
            None,
            [],
            ["ver-bonus-v1-0"],
        ),
        (
            "AT-J3-AMINA-DB",
            "AMINA",
            bonus_question,
            "answerable",
            "answer",
            "2027-03-15.",
            ["ver-bonus-v1-0"],
            [],
        ),
    ]
    rows = []
    for case_id, profile, question, case_class, status, answer, gold, forbidden in specs:
        gold_version_ids = [UUID(version_ids[value]) for value in gold]
        gold_passage_ids = [UUID(passage_ids[value]) for value in gold]
        expected_citations = [UUID(citation_ids[(profile, value)]) for value in gold]
        rows.append(
            (
                DATASET_VERSION,
                case_id,
                profile,
                question,
                case_class,
                status,
                answer,
                gold_version_ids,
                gold_passage_ids,
                [UUID(version_ids[value]) for value in forbidden],
                expected_citations,
                EVALUATION_DATE,
            )
        )
    return rows


async def seed_database(dsn: str) -> bool:
    """Seed the reviewed synthetic corpus; return true only when rows were inserted."""
    source_versions = _validate_manifest()
    manifest_hash = MANIFEST_SHA256
    connection = await asyncpg.connect(dsn, command_timeout=30)
    try:
        role = await connection.fetchval("SELECT current_user")
        if role != "accesslens_migrator":
            raise RuntimeError("seed DSN must use the restricted accesslens_migrator role")
        await connection.execute("SET ROLE accesslens_owner")
        existing = await connection.fetchrow(
            """
            SELECT batch.status, state.state, state.active_generation, state.required_generation,
                   (SELECT count(*) FROM accesslens.ingestion_items AS item
                    WHERE item.batch_id = batch.batch_id) AS item_count,
                   (SELECT count(*) FROM accesslens.document_versions) AS version_count,
                   (SELECT count(*) FROM accesslens.passages AS passage
                    WHERE passage.generation_id = state.active_generation) AS passage_count,
                   (SELECT count(*) FROM accesslens.prepared_samples AS sample
                    WHERE sample.generation_id = state.active_generation) AS sample_count,
                   (SELECT count(*) FROM accesslens.evaluation_cases AS test_case
                    WHERE test_case.dataset_version = $2) AS evaluation_count,
                   generation.manifest_sha256 AS active_manifest
            FROM accesslens.ingestion_batches AS batch
            LEFT JOIN accesslens.search_state AS state ON state.singleton
            LEFT JOIN accesslens.index_generations AS generation
              ON generation.generation_id = state.active_generation
            WHERE batch.manifest_sha256 = $1
            """,
            manifest_hash,
            DATASET_VERSION,
        )
        if existing:
            if (
                existing["status"] == "published"
                and existing["state"] == "ready"
                and existing["active_generation"] == GENERATION_ID
                and existing["required_generation"] == GENERATION_ID
                and existing["active_manifest"] == manifest_hash
                and existing["item_count"] == len(source_versions)
                and existing["version_count"] == len(source_versions)
                and existing["passage_count"] == len(source_versions)
                and existing["sample_count"] == len(PREPARED_RECORDS)
                and existing["evaluation_count"] == 6
            ):
                return False
            raise RuntimeError(
                "matching seed exists but is incomplete; do not repair it by overwriting"
            )
        if await connection.fetchval("SELECT EXISTS (SELECT 1 FROM accesslens.search_state)"):
            raise RuntimeError(
                "database is already initialized with another corpus; use a new generation workflow"
            )

        async with connection.transaction():
            await _seed_rows(connection, source_versions, manifest_hash)
        return True
    finally:
        await connection.close()


async def _seed_rows(
    connection: asyncpg.Connection,
    source_versions: list[dict[str, Any]],
    manifest_hash: bytes,
) -> None:
    for profile in MANIFEST["profiles"]:
        await connection.execute(
            """
            INSERT INTO accesslens.demo_profiles(profile_id, display_name, fictional_role, summary)
            VALUES ($1, $2, $3, $4)
            """,
            profile["profile_id"],
            profile["display_name"],
            profile["fictional_role"],
            profile["summary"],
        )
    for group in MANIFEST["groups"]:
        await connection.execute(
            "INSERT INTO accesslens.groups(group_id, display_label) VALUES ($1, $2)",
            group["group_id"],
            group["display_label"],
        )
        for profile_id in group["members"]:
            await connection.execute(
                "INSERT INTO accesslens.profile_groups(profile_id, group_id) VALUES ($1, $2)",
                profile_id,
                group["group_id"],
            )

    version_ids: dict[str, str] = {}
    version_data: dict[str, dict[str, Any]] = {}
    for item in source_versions:
        version_id = _stable_id("version", item["fixture_id"])
        version_ids[item["fixture_id"]] = version_id
        version_data[item["fixture_id"]] = item
        await connection.execute(
            """
            INSERT INTO accesslens.documents(document_id, document_type, scope_tag)
            VALUES ($1, $2, $3) ON CONFLICT (document_id) DO NOTHING
            """,
            item["document_id"],
            item["document_type"],
            item["scope_tag"],
        )
        await connection.execute(
            """
            INSERT INTO accesslens.document_versions(
                version_id, document_id, version_label, title, normalized_text, content_sha256,
                synthetic, maintainer_reviewed, authored_at, provenance_source, parser_revision,
                chunker_revision
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6, true, true, $7, $8, $9, $10)
            """,
            UUID(version_id),
            item["document_id"],
            item["version_label"],
            item["title"],
            item["content"],
            _sha256(item["content"].encode("utf-8")),
            date.fromisoformat(item["authored_at"]),
            item["provenance_source"],
            PARSER_REVISION,
            CHUNKER_REVISION,
        )

    await connection.execute(
        """
        INSERT INTO accesslens.index_generations(
            generation_id, security_epoch, manifest_sha256, parser_revision,
            chunker_revision, embedding_model_id, status
        ) VALUES ($1::uuid, 1, $2, $3, $4, $5, 'building')
        """,
        GENERATION_ID,
        manifest_hash,
        PARSER_REVISION,
        CHUNKER_REVISION,
        EMBEDDING_MODEL_ID,
    )

    for item in source_versions:
        version_id = version_ids[item["fixture_id"]]
        if set(item["allowed_profiles"]) == {
            profile["profile_id"] for profile in MANIFEST["profiles"]
        }:
            group_id = MANIFEST["groups"][0]["group_id"]
            await connection.execute(
                """
                INSERT INTO accesslens.access_grants(version_id, group_id)
                VALUES ($1::uuid, $2)
                """,
                UUID(version_id),
                group_id,
            )
        else:
            for profile_id in item["allowed_profiles"]:
                await connection.execute(
                    """
                    INSERT INTO accesslens.access_grants(version_id, profile_id)
                    VALUES ($1::uuid, $2)
                    """,
                    UUID(version_id),
                    profile_id,
                )
        await connection.execute(
            """
            INSERT INTO accesslens.version_lifecycle(
                version_id, effective_start, effective_end, published_at
            ) VALUES ($1::uuid, $2, $3, $4)
            """,
            UUID(version_id),
            date.fromisoformat(item["effective_start"]),
            date.fromisoformat(item["effective_end"]) if item["effective_end"] else None,
            datetime(2027, 2, 1, tzinfo=UTC),
        )

    passage_ids: dict[str, str] = {}
    for item in source_versions:
        version_id = version_ids[item["fixture_id"]]
        passage_id = _stable_id("passage", f"{GENERATION_ID}:{version_id}:{CHUNKER_REVISION}:0")
        passage_ids[item["fixture_id"]] = passage_id
        content = item["content"]
        await connection.execute(
            """
            INSERT INTO accesslens.passages(
                passage_id, generation_id, version_id, ordinal, normalized_text,
                start_offset, end_offset, token_count, content_sha256, embedding,
                embedding_model_id
            ) VALUES ($1::uuid, $2::uuid, $3::uuid, 0, $4, 0, $5, $6, $7,
                      $8::text::public.vector, $9)
            """,
            UUID(passage_id),
            GENERATION_ID,
            UUID(version_id),
            content,
            len(content),
            len(content.split()),
            _sha256(content.encode("utf-8")),
            vector_literal(content),
            EMBEDDING_MODEL_ID,
        )

    citation_ids: dict[tuple[str, str], str] = {}
    for (profile_id, sample_id), record in PREPARED_RECORDS.items():
        citations = []
        for citation in record.answer.citations:
            fixture_id = citation.version_id
            version_id = version_ids[fixture_id]
            passage_id = passage_ids[fixture_id]
            source = version_data[fixture_id]
            ref = _citation_ref(version_id, passage_id, source["content"])
            citation_id = citation_identifier(ref)
            citation_ids[(profile_id.value, fixture_id)] = citation_id
            citations.append((citation_id, ref, fixture_id))
        claim_rows = [
            {
                "text": claim.text,
                "citation_ids": [
                    citation_ids[(profile_id.value, citation.version_id)]
                    for citation in record.answer.citations
                ],
            }
            for claim in record.answer.claims
        ]
        answer_payload = json.dumps(
            {
                "answer": record.answer.answer_text,
                "claims": claim_rows,
                "citations": [item[0] for item in citations],
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        await connection.execute(
            """
            INSERT INTO accesslens.prepared_samples(
                generation_id, sample_id, profile_id, prompt, answer_status, answer_text,
                claims, fixture_revision, corpus_manifest_sha256, answer_sha256, active
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10, true)
            """,
            GENERATION_ID,
            sample_id,
            profile_id.value,
            record.sample.prompt,
            record.answer.status,
            record.answer.answer_text,
            json.dumps(claim_rows, ensure_ascii=False),
            FIXTURE_REVISION,
            manifest_hash,
            _sha256(answer_payload),
        )
        for ordinal, (citation_id, ref, fixture_id) in enumerate(citations):
            await connection.execute(
                """
                INSERT INTO accesslens.prepared_sample_citations(
                    generation_id, sample_id, profile_id, ordinal, citation_id, version_id,
                    passage_id, start_offset, end_offset, content_sha256, query_date_mode, as_of
                ) VALUES ($1::uuid, $2, $3, $4, $5::uuid, $6::uuid, $7::uuid,
                          $8, $9, $10, $11, $12)
                """,
                GENERATION_ID,
                sample_id,
                profile_id.value,
                ordinal,
                UUID(citation_id),
                UUID(version_ids[fixture_id]),
                UUID(passage_ids[fixture_id]),
                ref.start_offset,
                ref.end_offset,
                bytes.fromhex(ref.content_hash),
                ref.query_date_mode,
                ref.as_of,
            )

    evaluation_rows = _evaluation_rows(version_ids, passage_ids, citation_ids)
    await connection.executemany(
        """
        INSERT INTO accesslens.evaluation_cases(
            dataset_version, case_id, profile_id, question, question_class,
            expected_status, expected_answer, gold_version_ids, gold_passage_ids,
            forbidden_version_ids, expected_citation_ids, expected_as_of
        ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::uuid[], $9::uuid[], $10::uuid[], $11::uuid[], $12)
        """,
        evaluation_rows,
    )

    batch_id = _stable_id("ingestion-batch", MANIFEST_SHA256.hex())
    await connection.execute(
        """
        INSERT INTO accesslens.ingestion_batches(batch_id, manifest_sha256, status, provenance)
        VALUES ($1::uuid, $2, 'staged', $3)
        """,
        UUID(batch_id),
        manifest_hash,
        MANIFEST["provenance"],
    )
    for item in source_versions:
        metadata = {key: value for key, value in item.items() if key not in {"content", "raw"}}
        await connection.execute(
            """
            INSERT INTO accesslens.ingestion_items(
                batch_id, item_id, document_id, version_id, file_sha256,
                metadata_sha256, status
            ) VALUES ($1::uuid, $2, $3, $4::uuid, $5, $6, 'staged')
            """,
            UUID(batch_id),
            item["fixture_id"],
            item["document_id"],
            UUID(version_ids[item["fixture_id"]]),
            _sha256(item["raw"]),
            _sha256(json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode()),
        )

    await connection.execute(
        """
        INSERT INTO accesslens.search_state(
            singleton, required_generation, active_generation, security_epoch, state
        ) VALUES (true, $1::uuid, NULL, 1, 'building')
        """,
        GENERATION_ID,
    )
    await connection.execute(
        "SELECT accesslens.activate_generation($1::uuid, $2, $3)",
        GENERATION_ID,
        manifest_hash,
        len(source_versions),
    )
    await connection.execute(
        """
        UPDATE accesslens.ingestion_batches
        SET status = 'published', completed_at = clock_timestamp()
        WHERE batch_id = $1::uuid
        """,
        UUID(batch_id),
    )
    await connection.execute(
        "UPDATE accesslens.ingestion_items SET status = 'published' WHERE batch_id = $1::uuid",
        UUID(batch_id),
    )


async def _main() -> None:
    dsn = os.environ.get("ACCESSLENS_MIGRATION_DSN")
    if not dsn:
        raise SystemExit(
            "Set ACCESSLENS_MIGRATION_DSN to the private accesslens_migrator connection"
        )
    inserted = await seed_database(dsn)
    print(
        "Fictional seed published"
        if inserted
        else "Fictional seed already current; no rows changed"
    )


if __name__ == "__main__":
    asyncio.run(_main())
