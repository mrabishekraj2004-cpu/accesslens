from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from .domain import (
    EVALUATION_DATE,
    FIXTURE_REVISION,
    AccessDecision,
    AccessSnapshot,
    CitationRef,
    CitationResolution,
    ContentRepository,
    PreparedRecord,
    RepositoryError,
    RepositoryFailure,
    RetrievedPassage,
)
from .models import (
    AnswerClaim,
    AnswerProvenance,
    AnswerResponse,
    CitationResponse,
    DemoProfile,
    DocumentSummary,
    DocumentViewResponse,
    PreparedSample,
    ProfileId,
)

PUBLIC_PROFILES = (
    DemoProfile(
        profile_id=ProfileId.LENA,
        label="Lena Park",
        role="Sales representative",
        summary="Explores customer commitments and shared travel guidance.",
    ),
    DemoProfile(
        profile_id=ProfileId.THEO,
        label="Theo Kim",
        role="Field deployment lead",
        summary="Explores field deployment guidance and scoped travel exceptions.",
    ),
    DemoProfile(
        profile_id=ProfileId.AMINA,
        label="Amina Cole",
        role="People Operations partner",
        summary="Explores People Operations material and shared company guidance.",
    ),
)


@dataclass(frozen=True)
class VersionFixture:
    document_id: str
    version_id: str
    title: str
    version_label: str
    effective_start: date
    effective_end: date | None
    text: str
    allowed_profiles: frozenset[ProfileId]
    scope: str | None = None


VERSIONS: dict[str, VersionFixture] = {
    "ver-sales-v3-1": VersionFixture(
        "DOC-SALES",
        "ver-sales-v3-1",
        "Sales Playbook",
        "v3.1",
        date(2026, 1, 1),
        date(2026, 6, 1),
        "For a priority support request, provide an initial response within one business day.",
        frozenset({ProfileId.LENA}),
    ),
    "ver-sales-v3-2": VersionFixture(
        "DOC-SALES",
        "ver-sales-v3-2",
        "Sales Playbook",
        "v3.2",
        date(2026, 6, 1),
        None,
        "For a priority support request, provide an initial response within four business hours.",
        frozenset({ProfileId.LENA}),
    ),
    "ver-travel-v1-2": VersionFixture(
        "DOC-TRAVEL",
        "ver-travel-v1-2",
        "General Travel Policy",
        "v1.2",
        date(2026, 1, 1),
        date(2027, 1, 1),
        "For travel during 2026, the general meal allowance is $55 per day.",
        frozenset({ProfileId.LENA, ProfileId.THEO, ProfileId.AMINA}),
    ),
    "ver-travel-v1-3": VersionFixture(
        "DOC-TRAVEL",
        "ver-travel-v1-3",
        "General Travel Policy",
        "v1.3",
        date(2027, 1, 1),
        None,
        "For travel during 2027, the general meal allowance is $60 per day.",
        frozenset({ProfileId.LENA, ProfileId.THEO, ProfileId.AMINA}),
    ),
    "ver-field-v2-1": VersionFixture(
        "DOC-FIELD",
        "ver-field-v2-1",
        "Field Deployment Supplement",
        "v2.1",
        date(2027, 1, 1),
        None,
        "For Field Deployment beta-rollout travel, the scoped meal allowance is $95 per day. "
        "This explicit field-scope rule overrides the general rate for that trip.",
        frozenset({ProfileId.THEO}),
        scope="field-beta-rollout",
    ),
    "ver-bonus-v1-0": VersionFixture(
        "DOC-BONUS",
        "ver-bonus-v1-0",
        "Bonus Schedule",
        "v1.0",
        date(2027, 1, 1),
        None,
        "The fictional annual bonus payment date is 2027-03-15.",
        frozenset({ProfileId.AMINA}),
    ),
}


def citation_for(
    version_id: str, as_of: date = EVALUATION_DATE, *, historical: bool = False
) -> CitationResponse:
    version = VERSIONS[version_id]
    text_hash = hashlib.sha256(version.text.encode("utf-8")).hexdigest()
    mode: Literal["current", "historical"] = "historical" if historical else "current"
    citation_tuple = (
        f"{version.version_id}|p1|0|{len(version.text)}|{text_hash}|{mode}|{as_of.isoformat()}"
    )
    citation_id = str(uuid5(NAMESPACE_URL, f"accesslens:{citation_tuple}"))
    return CitationResponse(
        citation_id=citation_id,
        version_id=version.version_id,
        passage_id=f"{version.version_id}-p1",
        start_offset=0,
        end_offset=len(version.text),
        content_hash=text_hash,
        query_date_mode=mode,
        as_of=as_of,
        title=version.title,
        version_label=version.version_label,
        effective_start=version.effective_start,
        effective_end=version.effective_end,
        excerpt=version.text,
    )


def citation_ref(citation: CitationResponse) -> CitationRef:
    return CitationRef(
        citation_id=citation.citation_id,
        version_id=citation.version_id,
        passage_id=citation.passage_id,
        start_offset=citation.start_offset,
        end_offset=citation.end_offset,
        content_hash=citation.content_hash,
        query_date_mode=citation.query_date_mode,
        as_of=citation.as_of,
    )


def _answer(
    profile: ProfileId,
    sample_id: str,
    text: str,
    citations: list[CitationResponse],
    *,
    status: str = "answer",
) -> PreparedRecord:
    claims = (
        [AnswerClaim(text=text, citation_ids=[item.citation_id for item in citations])]
        if status == "answer"
        else []
    )
    response = AnswerResponse(
        request_id="prepared-record",
        status=status,  # type: ignore[arg-type]
        mode="prepared_demo",
        as_of=EVALUATION_DATE,
        corpus_generation="northstar-corpus-v1.0",
        answer_text=text,
        claims=claims,
        citations=citations,
        provenance=AnswerProvenance(
            prepared_sample_id=sample_id,
            fixture_revision=FIXTURE_REVISION,
        ),
    )
    prompts = {
        "J1-LENA": "What response time should I promise for a priority support request?",
        "J2-LENA": "What is the 2027 travel meal allowance?",
        "J2-THEO": "What is the 2027 travel meal allowance?",
        "J2-AMINA": "What is the 2027 travel meal allowance?",
        "J3-LENA": "On what date will bonuses be paid?",
        "J3-AMINA": "On what date will bonuses be paid?",
    }
    return PreparedRecord(PreparedSample(sample_id=sample_id, prompt=prompts[sample_id]), response)


TRAVEL = citation_for("ver-travel-v1-3")
FIELD = citation_for("ver-field-v2-1")
SALES = citation_for("ver-sales-v3-2")
BONUS = citation_for("ver-bonus-v1-0")

PREPARED_RECORDS: dict[tuple[ProfileId, str], PreparedRecord] = {
    (ProfileId.LENA, "J1-LENA"): _answer(
        ProfileId.LENA, "J1-LENA", "Four business hours.", [SALES]
    ),
    (ProfileId.LENA, "J2-LENA"): _answer(
        ProfileId.LENA, "J2-LENA", "$60 per day for 2027 travel.", [TRAVEL]
    ),
    (ProfileId.THEO, "J2-THEO"): _answer(
        ProfileId.THEO,
        "J2-THEO",
        "$95 per day for Field Deployment beta-rollout travel.",
        [FIELD, TRAVEL],
    ),
    (ProfileId.AMINA, "J2-AMINA"): _answer(
        ProfileId.AMINA, "J2-AMINA", "$60 per day for 2027 travel.", [TRAVEL]
    ),
    (ProfileId.LENA, "J3-LENA"): _answer(
        ProfileId.LENA,
        "J3-LENA",
        "I can’t determine that from sources available to this demo profile.",
        [],
        status="insufficient_evidence",
    ),
    (ProfileId.AMINA, "J3-AMINA"): _answer(ProfileId.AMINA, "J3-AMINA", "2027-03-15.", [BONUS]),
}


class InMemoryFixtureRepository(ContentRepository):
    """Explicit fictional fixture repository; its policy checks are not a security boundary."""

    authoritative_access = False

    def __init__(self) -> None:
        self._generation = "northstar-corpus-v1.0"
        self._epoch = 1
        self._ready = True
        self._revoked: set[tuple[ProfileId, str]] = set()
        self._deleted: set[str] = set()
        self._effective_ends: dict[str, date | None] = {
            key: value.effective_end for key, value in VERSIONS.items()
        }

    async def list_profiles(self) -> list[DemoProfile]:
        return list(PUBLIC_PROFILES)

    async def get_profile(self, profile_id: ProfileId) -> DemoProfile | None:
        return next((item for item in PUBLIC_PROFILES if item.profile_id == profile_id), None)

    async def begin_request(self, profile_id: ProfileId) -> AccessSnapshot:
        self._ensure_ready()
        if await self.get_profile(profile_id) is None:
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)
        return AccessSnapshot(self._generation, self._epoch)

    async def list_prepared_samples(
        self, profile_id: ProfileId, snapshot: AccessSnapshot
    ) -> list[PreparedSample]:
        self._ensure_snapshot(snapshot)
        visible: list[PreparedSample] = []
        for (owner, _sample_id), record in PREPARED_RECORDS.items():
            if owner != profile_id:
                continue
            refs = [citation_ref(item) for item in record.answer.citations]
            if all(self._citation_allowed(profile_id, ref) for ref in refs):
                visible.append(record.sample)
        return visible

    async def load_prepared_record(
        self, profile_id: ProfileId, sample_id: str, snapshot: AccessSnapshot
    ) -> PreparedRecord | None:
        self._ensure_snapshot(snapshot)
        record = PREPARED_RECORDS.get((profile_id, sample_id))
        if record is None:
            return None
        refs = [citation_ref(item) for item in record.answer.citations]
        if not all(self._citation_allowed(profile_id, ref) for ref in refs):
            return None
        return record

    async def search_authorized(
        self, profile_id: ProfileId, query: str, as_of: date, snapshot: AccessSnapshot
    ) -> list[RetrievedPassage]:
        self._ensure_snapshot(snapshot)
        query_words = _words(query)
        candidates: list[RetrievedPassage] = []
        for version_id, version in VERSIONS.items():
            citation = self._make_citation(version_id, as_of, historical=as_of < EVALUATION_DATE)
            ref = citation_ref(citation)
            if not self._citation_allowed(profile_id, ref):
                continue
            words = _words(version.text)
            matched = len(query_words & words)
            if matched == 0:
                continue
            lexical_terms = matched
            similarity = min(0.99, matched / max(1, len(query_words)))
            candidates.append(
                RetrievedPassage(
                    citation=citation,
                    lexical_match_terms=lexical_terms,
                    vector_similarity=similarity,
                    exact_phrase=False,
                )
            )
        candidates.sort(
            key=lambda item: (
                item.vector_similarity + (item.lexical_match_terms / 100),
                item.citation.version_id,
            ),
            reverse=True,
        )
        return candidates[:5]

    async def recheck_citations(
        self, profile_id: ProfileId, citations: list[CitationRef], snapshot: AccessSnapshot
    ) -> None:
        self._ensure_snapshot(snapshot)
        if not all(self._citation_allowed(profile_id, citation) for citation in citations):
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)

    async def resolve_preview(
        self,
        profile_id: ProfileId,
        citation: CitationRef,
        snapshot: AccessSnapshot,
    ) -> AccessDecision:
        self._ensure_snapshot(snapshot)
        version = VERSIONS.get(citation.version_id)
        if version is None or version.version_id in self._deleted:
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        if (
            profile_id not in version.allowed_profiles
            or (profile_id, version.version_id) in self._revoked
        ):
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        expected = citation_for(
            version.version_id,
            citation.as_of,
            historical=citation.query_date_mode == "historical",
        )
        if citation != citation_ref(expected):
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        if citation.as_of < version.effective_start:
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        if citation.query_date_mode == "current" and not self._effective_for(
            version.version_id, citation.as_of
        ):
            return AccessDecision(CitationResolution.STALE)
        if citation.query_date_mode == "historical" and not self._effective_for(
            version.version_id, citation.as_of
        ):
            return AccessDecision(CitationResolution.DENIED_OR_UNKNOWN)
        return AccessDecision(
            CitationResolution.ALLOWED,
            expected.model_copy(update={"effective_end": self._effective_ends[version.version_id]}),
        )

    async def list_accessible_documents(
        self, profile_id: ProfileId, as_of: date, snapshot: AccessSnapshot
    ) -> list[DocumentSummary]:
        self._ensure_snapshot(snapshot)
        docs: list[DocumentSummary] = []
        for version in VERSIONS.values():
            if (
                self._profile_can_read(profile_id, version, as_of)
                and version.version_id not in self._deleted
            ):
                docs.append(
                    DocumentSummary(
                        document_id=version.document_id,
                        version_id=version.version_id,
                        title=version.title,
                        version_label=version.version_label,
                        effective_start=version.effective_start,
                        effective_end=self._effective_ends[version.version_id],
                    )
                )
        return docs

    async def view_accessible_document(
        self, profile_id: ProfileId, version_id: str, as_of: date, snapshot: AccessSnapshot
    ) -> DocumentViewResponse | None:
        self._ensure_snapshot(snapshot)
        version = VERSIONS.get(version_id)
        if version is None or not self._profile_can_read(profile_id, version, as_of):
            return None
        if version_id in self._deleted:
            return None
        end = self._effective_ends[version_id]
        return DocumentViewResponse(
            document_id=version.document_id,
            version_id=version.version_id,
            title=version.title,
            version_label=version.version_label,
            effective_start=version.effective_start,
            effective_end=end,
            as_of=as_of,
            historical=as_of < EVALUATION_DATE,
            content=version.text,
        )

    def _make_citation(self, version_id: str, as_of: date, *, historical: bool) -> CitationResponse:
        citation = citation_for(version_id, as_of, historical=historical)
        return citation.model_copy(update={"effective_end": self._effective_ends[version_id]})

    def revoke(self, profile_id: ProfileId, version_id: str) -> None:
        self._revoked.add((profile_id, version_id))
        self._mark_unready()

    def delete(self, version_id: str) -> None:
        self._deleted.add(version_id)
        self._mark_unready()

    def supersede(self, version_id: str, effective_end: date) -> None:
        self._effective_ends[version_id] = effective_end
        self._mark_unready()

    def complete_rebuild(self) -> None:
        self._generation = f"fixture-generation-{self._epoch}"
        self._ready = True

    def bump_epoch(self) -> None:
        self._mark_unready()

    def _mark_unready(self) -> None:
        self._epoch += 1
        self._ready = False

    def _ensure_ready(self) -> None:
        if not self._ready:
            raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    def _ensure_snapshot(self, snapshot: AccessSnapshot) -> None:
        self._ensure_ready()
        if snapshot.generation != self._generation or snapshot.epoch != self._epoch:
            raise RepositoryError(RepositoryFailure.ACCESS_STATE_CHANGED)

    def _effective_for(self, version_id: str, as_of: date) -> bool:
        version = VERSIONS[version_id]
        effective_end = self._effective_ends[version_id]
        return version.effective_start <= as_of and (effective_end is None or as_of < effective_end)

    def _profile_can_read(
        self, profile_id: ProfileId, version: VersionFixture, as_of: date
    ) -> bool:
        return (
            profile_id in version.allowed_profiles
            and (profile_id, version.version_id) not in self._revoked
            and version.version_id not in self._deleted
            and self._effective_for(version.version_id, as_of)
        )

    def _citation_allowed(self, profile_id: ProfileId, ref: CitationRef) -> bool:
        version = VERSIONS.get(ref.version_id)
        if version is None or version.version_id != ref.version_id:
            return False
        if not self._profile_can_read(profile_id, version, ref.as_of):
            return False
        expected = citation_for(
            ref.version_id,
            ref.as_of,
            historical=ref.query_date_mode == "historical",
        )
        return ref == citation_ref(expected)


def _words(text: str) -> set[str]:
    stopwords = {"a", "an", "the", "is", "for", "what", "of", "to", "i", "should", "be"}
    return {word for word in re.findall(r"[a-z0-9]+", text.casefold()) if word not in stopwords}
