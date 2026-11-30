from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class ProfileId(StrEnum):
    LENA = "LENA"
    THEO = "THEO"
    AMINA = "AMINA"


class ApiErrorCode(StrEnum):
    INVALID_PROFILE = "INVALID_PROFILE"
    INVALID_REQUEST = "INVALID_REQUEST"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    CITATION_STALE = "CITATION_STALE"
    REQUEST_TOO_LARGE = "REQUEST_TOO_LARGE"
    RATE_LIMITED = "RATE_LIMITED"
    INDEX_NOT_READY = "INDEX_NOT_READY"
    ACCESS_STATE_CHANGED = "ACCESS_STATE_CHANGED"
    LIVE_MODEL_UNAVAILABLE = "LIVE_MODEL_UNAVAILABLE"
    RETRIEVAL_UNAVAILABLE = "RETRIEVAL_UNAVAILABLE"
    MODEL_TIMEOUT = "MODEL_TIMEOUT"
    MODEL_OUTPUT_REJECTED = "MODEL_OUTPUT_REJECTED"
    AUTH_NOT_CONFIGURED = "AUTH_NOT_CONFIGURED"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    WORKSPACE_FORBIDDEN = "WORKSPACE_FORBIDDEN"
    WORKSPACE_UNAVAILABLE = "WORKSPACE_UNAVAILABLE"
    INVITE_UNAVAILABLE = "INVITE_UNAVAILABLE"
    WORKSPACE_INPUT_INVALID = "WORKSPACE_INPUT_INVALID"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


ShortText = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]


class DemoProfile(StrictModel):
    profile_id: ProfileId
    label: ShortText
    role: ShortText
    summary: ShortText


class ProfileListResponse(StrictModel):
    profiles: list[DemoProfile]
    identity_notice: str


class SelectProfileRequest(StrictModel):
    profile_id: Annotated[str, StringConstraints(min_length=1, max_length=32)]


class SelectProfileResponse(StrictModel):
    profile: DemoProfile


class PreparedSample(StrictModel):
    sample_id: Identifier
    prompt: ShortText


class PreparedSampleListResponse(StrictModel):
    samples: list[PreparedSample]


class CapabilityResponse(StrictModel):
    live_answers_available: bool
    identity_mode: Literal["public_demo_selector"] = "public_demo_selector"
    data_mode: Literal["unavailable", "development_fixtures", "postgresql"]


class CitationResponse(StrictModel):
    citation_id: Identifier
    version_id: Identifier
    passage_id: Identifier
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    query_date_mode: Literal["current", "historical"]
    as_of: date
    title: ShortText
    version_label: ShortText
    effective_start: date
    effective_end: date | None
    excerpt: str = Field(min_length=1, max_length=20_000)

    @model_validator(mode="after")
    def validate_passage_span(self) -> CitationResponse:
        if self.start_offset >= self.end_offset:
            raise ValueError("citation span must have positive length")
        if self.effective_end is not None and self.effective_end <= self.effective_start:
            raise ValueError("effective interval must have positive length")
        return self


class AnswerClaim(StrictModel):
    text: ShortText
    citation_ids: list[Identifier] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def validate_unique_citations(self) -> AnswerClaim:
        if len(self.citation_ids) != len(set(self.citation_ids)):
            raise ValueError("claim citation IDs must be unique")
        return self


class AnswerProvenance(StrictModel):
    prepared_sample_id: str | None = None
    fixture_revision: str | None = None
    provider: str | None = None
    model_id: str | None = None
    embedding_model_id: str | None = None
    prompt_revision: str | None = None
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)


class AnswerResponse(StrictModel):
    request_id: str
    status: Literal["answer", "insufficient_evidence", "conflict"]
    mode: Literal["prepared_demo", "live_model", "retrieval_only", "retrieved_excerpt"]
    as_of: date
    corpus_generation: str
    answer_text: str = Field(min_length=1, max_length=12_000)
    claims: list[AnswerClaim]
    citations: list[CitationResponse]
    provenance: AnswerProvenance

    @model_validator(mode="after")
    def validate_status_and_provenance(self) -> AnswerResponse:
        citation_ids = {citation.citation_id for citation in self.citations}
        if len(citation_ids) != len(self.citations):
            raise ValueError("citation IDs must be unique")
        if any(
            not claim.citation_ids or not set(claim.citation_ids).issubset(citation_ids)
            for claim in self.claims
        ):
            raise ValueError("claims must use returned citations")
        if self.status == "answer" and (not self.claims or not self.citations):
            raise ValueError("answers require supported claims and citations")
        if self.status == "insufficient_evidence" and (self.claims or self.citations):
            raise ValueError("insufficient evidence cannot include claims or citations")
        if self.status == "conflict" and (len(self.citations) < 2 or self.claims):
            raise ValueError("conflicts require at least two citations and no selected claim")
        if self.mode == "prepared_demo":
            if not self.provenance.prepared_sample_id or not self.provenance.fixture_revision:
                raise ValueError("prepared answers require prepared provenance")
        elif self.mode == "live_model":
            if not self.provenance.provider or not self.provenance.model_id:
                raise ValueError("live answers require provider provenance")
        elif self.mode == "retrieval_only":
            if self.status != "insufficient_evidence" or self.claims or self.citations:
                raise ValueError("retrieval-only results must be evidence abstentions")
            if self.provenance.provider or self.provenance.model_id:
                raise ValueError("retrieval-only results cannot claim a model call")
        elif self.mode == "retrieved_excerpt":
            if self.status != "answer" or not self.claims or not self.citations:
                raise ValueError("retrieved excerpts require a cited source passage")
            if self.provenance.provider or self.provenance.model_id:
                raise ValueError("retrieved excerpts cannot claim a model call")
        return self


class PreparedAnswerRequest(StrictModel):
    sample_id: Identifier


class QuestionRequest(StrictModel):
    question: Annotated[str, StringConstraints(min_length=1)]
    mode: Literal["live"] = "live"


class EvidencePreviewRequest(StrictModel):
    citation_id: Identifier
    version_id: Identifier
    passage_id: Identifier
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    query_date_mode: Literal["current", "historical"]
    as_of: date

    @model_validator(mode="after")
    def validate_passage_span(self) -> EvidencePreviewRequest:
        if self.start_offset >= self.end_offset:
            raise ValueError("citation span must have positive length")
        return self


class EvidencePreviewResponse(StrictModel):
    title: ShortText
    version_label: ShortText
    effective_start: date
    effective_end: date | None
    as_of: date
    historical: bool
    excerpt: str = Field(min_length=1, max_length=20_000)


class DocumentSummary(StrictModel):
    document_id: Identifier
    version_id: Identifier
    title: ShortText
    version_label: ShortText
    effective_start: date
    effective_end: date | None


class DocumentListResponse(StrictModel):
    documents: list[DocumentSummary]
    as_of: date


class DocumentViewRequest(StrictModel):
    version_id: Identifier
    as_of: date


class DocumentViewResponse(StrictModel):
    document_id: Identifier
    version_id: Identifier
    title: ShortText
    version_label: ShortText
    effective_start: date
    effective_end: date | None
    as_of: date
    historical: bool
    content: str = Field(min_length=1, max_length=2_000_000)


class ApiErrorDetail(StrictModel):
    code: ApiErrorCode
    request_id: str
    message: str


class ApiErrorResponse(StrictModel):
    error: ApiErrorDetail
