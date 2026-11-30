from __future__ import annotations

from dataclasses import dataclass

from .models import ApiErrorCode

ERROR_STATUS: dict[ApiErrorCode, int] = {
    ApiErrorCode.INVALID_PROFILE: 400,
    ApiErrorCode.INVALID_REQUEST: 400,
    ApiErrorCode.SOURCE_UNAVAILABLE: 404,
    ApiErrorCode.CITATION_STALE: 409,
    ApiErrorCode.REQUEST_TOO_LARGE: 413,
    ApiErrorCode.RATE_LIMITED: 429,
    ApiErrorCode.INDEX_NOT_READY: 503,
    ApiErrorCode.ACCESS_STATE_CHANGED: 503,
    ApiErrorCode.LIVE_MODEL_UNAVAILABLE: 503,
    ApiErrorCode.RETRIEVAL_UNAVAILABLE: 503,
    ApiErrorCode.MODEL_TIMEOUT: 504,
    ApiErrorCode.MODEL_OUTPUT_REJECTED: 502,
    ApiErrorCode.AUTH_NOT_CONFIGURED: 503,
    ApiErrorCode.UNAUTHENTICATED: 401,
    ApiErrorCode.WORKSPACE_FORBIDDEN: 403,
    ApiErrorCode.WORKSPACE_UNAVAILABLE: 404,
    ApiErrorCode.INVITE_UNAVAILABLE: 400,
    ApiErrorCode.WORKSPACE_INPUT_INVALID: 400,
    ApiErrorCode.INTERNAL_ERROR: 500,
}

SAFE_MESSAGES: dict[ApiErrorCode, str] = {
    ApiErrorCode.INVALID_PROFILE: "Choose a valid fictional demo profile.",
    ApiErrorCode.INVALID_REQUEST: "The request could not be used.",
    ApiErrorCode.SOURCE_UNAVAILABLE: "This source is unavailable.",
    ApiErrorCode.CITATION_STALE: "This cited version is no longer current. Run the question again.",
    ApiErrorCode.REQUEST_TOO_LARGE: "Please shorten the question.",
    ApiErrorCode.RATE_LIMITED: "The demo request limit was reached. Try again shortly.",
    ApiErrorCode.INDEX_NOT_READY: "Sources are updating. Try again shortly.",
    ApiErrorCode.ACCESS_STATE_CHANGED: "Access changed while processing. Run the request again.",
    ApiErrorCode.LIVE_MODEL_UNAVAILABLE: (
        "Live answers are unavailable here. Use a prepared sample."
    ),
    ApiErrorCode.RETRIEVAL_UNAVAILABLE: "Sources are temporarily unavailable. Try again shortly.",
    ApiErrorCode.MODEL_TIMEOUT: (
        "The answer could not be completed. No partial answer was returned."
    ),
    ApiErrorCode.MODEL_OUTPUT_REJECTED: "The answer could not be verified.",
    ApiErrorCode.AUTH_NOT_CONFIGURED: "Sign-in is not configured for this workspace.",
    ApiErrorCode.UNAUTHENTICATED: "Sign in to continue.",
    ApiErrorCode.WORKSPACE_FORBIDDEN: "You do not have permission to do that in this workspace.",
    ApiErrorCode.WORKSPACE_UNAVAILABLE: "This workspace or source is unavailable.",
    ApiErrorCode.INVITE_UNAVAILABLE: "This invite is unavailable or has expired.",
    ApiErrorCode.WORKSPACE_INPUT_INVALID: "Review the workspace request and try again.",
    ApiErrorCode.INTERNAL_ERROR: "The service could not complete the request.",
}


@dataclass
class AccessLensError(Exception):
    code: ApiErrorCode
    retry_after: int | None = None

    def __init__(self, code: ApiErrorCode | str, retry_after: int | None = None) -> None:
        self.code = ApiErrorCode(code)
        self.retry_after = retry_after
        super().__init__(self.code.value)

    @property
    def status_code(self) -> int:
        return ERROR_STATUS[self.code]

    @property
    def safe_message(self) -> str:
        return SAFE_MESSAGES[self.code]
