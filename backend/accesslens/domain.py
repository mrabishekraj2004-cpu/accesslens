from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from .models import (
    AnswerResponse,
    CitationResponse,
    DemoProfile,
    DocumentSummary,
    DocumentViewResponse,
    PreparedSample,
    ProfileId,
)

EVALUATION_DATE = date(2027, 2, 1)
FIXTURE_REVISION = "accesslens-northstar-fixture-v1"


class RepositoryFailure(StrEnum):
    INDEX_NOT_READY = "INDEX_NOT_READY"
    ACCESS_STATE_CHANGED = "ACCESS_STATE_CHANGED"
    RETRIEVAL_UNAVAILABLE = "RETRIEVAL_UNAVAILABLE"


class RepositoryError(Exception):
    def __init__(self, code: RepositoryFailure) -> None:
        super().__init__(code.value)
        self.code = code


class CitationResolution(StrEnum):
    ALLOWED = "allowed"
    DENIED_OR_UNKNOWN = "denied_or_unknown"
    STALE = "stale"


@dataclass(frozen=True)
class AccessSnapshot:
    generation: str
    epoch: int


@dataclass(frozen=True)
class CitationRef:
    citation_id: str
    version_id: str
    passage_id: str
    start_offset: int
    end_offset: int
    content_hash: str
    query_date_mode: str
    as_of: date


@dataclass(frozen=True)
class PreparedRecord:
    sample: PreparedSample
    answer: AnswerResponse


@dataclass(frozen=True)
class RetrievedPassage:
    citation: CitationResponse
    lexical_match_terms: int
    vector_similarity: float
    exact_phrase: bool = False


@dataclass(frozen=True)
class ModelUsage:
    provider: str
    model_id: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class RawModelResult:
    output_json: str
    usage: ModelUsage


@dataclass(frozen=True)
class AccessDecision:
    result: CitationResolution
    citation: CitationResponse | None = None


class ContentRepository(Protocol):
    """Step 7 implementation must run every content method under PostgreSQL RLS."""

    @property
    def authoritative_access(self) -> bool: ...

    async def list_profiles(self) -> list[DemoProfile]: ...

    async def get_profile(self, profile_id: ProfileId) -> DemoProfile | None: ...

    async def begin_request(self, profile_id: ProfileId) -> AccessSnapshot: ...

    async def list_prepared_samples(
        self, profile_id: ProfileId, snapshot: AccessSnapshot
    ) -> list[PreparedSample]: ...

    async def load_prepared_record(
        self, profile_id: ProfileId, sample_id: str, snapshot: AccessSnapshot
    ) -> PreparedRecord | None: ...

    async def search_authorized(
        self, profile_id: ProfileId, query: str, as_of: date, snapshot: AccessSnapshot
    ) -> list[RetrievedPassage]: ...

    async def recheck_citations(
        self, profile_id: ProfileId, citations: list[CitationRef], snapshot: AccessSnapshot
    ) -> None: ...

    async def resolve_preview(
        self,
        profile_id: ProfileId,
        citation: CitationRef,
        snapshot: AccessSnapshot,
    ) -> AccessDecision: ...

    async def list_accessible_documents(
        self, profile_id: ProfileId, as_of: date, snapshot: AccessSnapshot
    ) -> list[DocumentSummary]: ...

    async def view_accessible_document(
        self, profile_id: ProfileId, version_id: str, as_of: date, snapshot: AccessSnapshot
    ) -> DocumentViewResponse | None: ...


class ModelProvider(Protocol):
    """Provider adapters receive only already-authorized evidence; no tools/history."""

    verified: bool
    provider: str
    model_id: str
    prompt_revision: str

    def count_input_tokens(self, system_instruction: str, untrusted_evidence_json: str) -> int: ...

    async def generate(
        self,
        system_instruction: str,
        untrusted_evidence_json: str,
        *,
        max_output_tokens: int,
    ) -> RawModelResult: ...


class RequestRateLimiter(Protocol):
    async def check_question(self, source_ip: str) -> int | None: ...


class UnavailableRepository:
    """Default repository. It denies all corpus operations until Step 7 is supplied."""

    authoritative_access = False

    async def list_profiles(self) -> list[DemoProfile]:
        from .fixtures import PUBLIC_PROFILES

        return list(PUBLIC_PROFILES)

    async def get_profile(self, profile_id: ProfileId) -> DemoProfile | None:
        return next(
            (item for item in await self.list_profiles() if item.profile_id == profile_id), None
        )

    async def begin_request(self, profile_id: ProfileId) -> AccessSnapshot:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def list_prepared_samples(
        self, profile_id: ProfileId, snapshot: AccessSnapshot
    ) -> list[PreparedSample]:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def load_prepared_record(
        self, profile_id: ProfileId, sample_id: str, snapshot: AccessSnapshot
    ) -> PreparedRecord | None:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def search_authorized(
        self, profile_id: ProfileId, query: str, as_of: date, snapshot: AccessSnapshot
    ) -> list[RetrievedPassage]:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def recheck_citations(
        self, profile_id: ProfileId, citations: list[CitationRef], snapshot: AccessSnapshot
    ) -> None:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def resolve_preview(
        self,
        profile_id: ProfileId,
        citation: CitationRef,
        snapshot: AccessSnapshot,
    ) -> AccessDecision:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def list_accessible_documents(
        self, profile_id: ProfileId, as_of: date, snapshot: AccessSnapshot
    ) -> list[DocumentSummary]:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)

    async def view_accessible_document(
        self, profile_id: ProfileId, version_id: str, as_of: date, snapshot: AccessSnapshot
    ) -> DocumentViewResponse | None:
        raise RepositoryError(RepositoryFailure.INDEX_NOT_READY)
