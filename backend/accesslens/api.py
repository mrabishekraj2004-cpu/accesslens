from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse

from .domain import RequestRateLimiter
from .errors import AccessLensError
from .models import (
    AnswerResponse,
    ApiErrorCode,
    CapabilityResponse,
    DocumentListResponse,
    DocumentViewRequest,
    DocumentViewResponse,
    EvidencePreviewRequest,
    EvidencePreviewResponse,
    PreparedAnswerRequest,
    PreparedSampleListResponse,
    ProfileId,
    ProfileListResponse,
    QuestionRequest,
    SelectProfileRequest,
    SelectProfileResponse,
)
from .rate_limit import RateLimiterUnavailable
from .services import AccessLensService

router = APIRouter(prefix="/api/v1")


def get_service(request: Request) -> AccessLensService:
    return cast(AccessLensService, request.app.state.accesslens_service)


def get_limiter(request: Request) -> RequestRateLimiter:
    return cast(RequestRateLimiter, request.app.state.question_limiter)


async def current_profile(
    request: Request,
    service: Annotated[AccessLensService, Depends(get_service)],
    x_demo_profile: Annotated[str | None, Header(alias="X-Demo-Profile")] = None,
) -> ProfileId:
    if x_demo_profile is None:
        raise AccessLensError("INVALID_PROFILE")
    profile = await service.selected_profile(x_demo_profile)
    request.state.validated_profile_id = profile.profile_id.value
    return profile.profile_id


@router.get("/healthz")
async def health() -> dict[str, str]:
    # Process liveness only. Never expose database, index, or provider readiness here.
    return {"status": "ok"}


@router.get("/demo/profiles", response_model=ProfileListResponse)
async def list_profiles(
    service: Annotated[AccessLensService, Depends(get_service)],
) -> ProfileListResponse:
    profiles = await service.profiles()
    return ProfileListResponse(
        profiles=profiles,
        identity_notice="These are fictional demo profiles, not authenticated users.",
    )


@router.get("/demo/capabilities", response_model=CapabilityResponse)
async def get_capabilities(
    service: Annotated[AccessLensService, Depends(get_service)],
) -> CapabilityResponse:
    return await service.capabilities()


@router.post("/demo/profile", response_model=SelectProfileResponse)
async def select_profile(
    body: SelectProfileRequest,
    service: Annotated[AccessLensService, Depends(get_service)],
) -> SelectProfileResponse:
    profile = await service.selected_profile(body.profile_id)
    return SelectProfileResponse(profile=profile)


@router.get("/demo/samples", response_model=PreparedSampleListResponse)
async def list_samples(
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
) -> PreparedSampleListResponse:
    return PreparedSampleListResponse(samples=await service.samples(profile_id))


@router.post("/demo/answers", response_model=AnswerResponse)
async def prepared_answer(
    body: PreparedAnswerRequest,
    request: Request,
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
) -> AnswerResponse:
    return await service.prepared_answer(profile_id, body.sample_id, request.state.request_id)


@router.post("/questions", response_model=AnswerResponse)
async def ask_question(
    body: QuestionRequest,
    request: Request,
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
    limiter: Annotated[RequestRateLimiter, Depends(get_limiter)],
) -> AnswerResponse:
    source_ip = request.client.host if request.client is not None else "unknown"
    try:
        retry_after = await limiter.check_question(source_ip)
    except RateLimiterUnavailable as error:
        raise AccessLensError("RETRIEVAL_UNAVAILABLE") from error
    if retry_after is not None:
        raise AccessLensError("RATE_LIMITED", retry_after=retry_after)
    return await service.live_question(profile_id, body.question, request.state.request_id)


@router.get("/documents", response_model=DocumentListResponse)
async def list_documents(
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
) -> DocumentListResponse:
    return await service.documents(profile_id)


@router.post("/documents/view", response_model=DocumentViewResponse)
async def view_document(
    body: DocumentViewRequest,
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
) -> DocumentViewResponse:
    return await service.document_view(profile_id, body.version_id, body.as_of)


@router.post("/evidence/preview", response_model=EvidencePreviewResponse)
async def preview_evidence(
    body: EvidencePreviewRequest,
    profile_id: Annotated[ProfileId, Depends(current_profile)],
    service: Annotated[AccessLensService, Depends(get_service)],
) -> EvidencePreviewResponse:
    return await service.preview(profile_id, body)


def error_response(request: Request, error: AccessLensError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", "unavailable")
    response = JSONResponse(
        status_code=error.status_code,
        content={
            "error": {
                "code": error.code.value,
                "request_id": request_id,
                "message": error.safe_message,
            }
        },
    )
    if error.retry_after is not None:
        response.headers["Retry-After"] = str(error.retry_after)
    return response


def validation_error_response(request: Request) -> JSONResponse:
    return error_response(request, AccessLensError(ApiErrorCode.INVALID_REQUEST))
