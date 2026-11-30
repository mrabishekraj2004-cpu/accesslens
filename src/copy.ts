import { ApiClientError, isAbortError } from "./api/errors";
import type { AppErrorState } from "./types";

export interface SafeMessage {
  readonly title: string;
  readonly body: string;
}

export const SAFE_MESSAGES: Record<AppErrorState, SafeMessage> = {
  invalidProfile: {
    title: "Choose a demo profile",
    body: "Choose one of the fictional demo profiles to continue.",
  },
  invalidRequest: {
    title: "That request could not be used",
    body: "Check the request and try again.",
  },
  requestTooLarge: {
    title: "Please shorten the question",
    body: "Questions can contain up to 2,000 characters.",
  },
  rateLimited: {
    title: "Demo request limit reached",
    body: "Try again in a little while.",
  },
  sourceUnavailable: {
    title: "This source is unavailable",
    body: "It may have changed. Run your question again.",
  },
  citationStale: {
    title: "This cited version is no longer current",
    body: "Run the question again for the current version. No old excerpt is shown.",
  },
  sourcesUpdating: {
    title: "Sources are updating",
    body: "Your answer was not shown. Try again shortly.",
  },
  retrievalUnavailable: {
    title: "Sources are temporarily unavailable",
    body: "Your answer was not shown. Try again shortly.",
  },
  liveUnavailable: {
    title: "Live answers are unavailable here",
    body: "Try a prepared sample. The backend has not reported a verified live capability.",
  },
  modelTimeout: {
    title: "The live answer could not be completed",
    body: "No partial answer was shown. Try a prepared sample or retry later.",
  },
  modelRefusal: {
    title: "The answer could not be verified",
    body: "No answer was shown. Try a prepared sample.",
  },
  invalidResult: {
    title: "The answer could not be verified",
    body: "The response did not pass validation, so it was not shown.",
  },
  serviceError: {
    title: "The service could not complete this request",
    body: "No answer was shown. Try again shortly. If the problem continues, check back later.",
  },
  networkUnavailable: {
    title: "The service could not be reached",
    body: "No answer was shown. Check the service and try again. Development fixtures are never substituted automatically.",
  },
};

export function toSafeErrorState(error: unknown): AppErrorState | null {
  if (isAbortError(error)) return null;
  if (!(error instanceof ApiClientError)) return "networkUnavailable";
  switch (error.code) {
    case "INVALID_PROFILE": return "invalidProfile";
    case "INVALID_REQUEST": return "invalidRequest";
    case "REQUEST_TOO_LARGE": return "requestTooLarge";
    case "RATE_LIMITED": return "rateLimited";
    case "SOURCE_UNAVAILABLE": return "sourceUnavailable";
    case "CITATION_STALE": return "citationStale";
    case "INDEX_NOT_READY":
    case "ACCESS_STATE_CHANGED": return "sourcesUpdating";
    case "RETRIEVAL_UNAVAILABLE": return "retrievalUnavailable";
    case "LIVE_MODEL_UNAVAILABLE": return "liveUnavailable";
    case "MODEL_TIMEOUT": return "modelTimeout";
    case "MODEL_OUTPUT_REJECTED": return "modelRefusal";
    case "INVALID_RESPONSE": return "invalidResult";
    case "INTERNAL_ERROR": return "serviceError";
    case "NETWORK_ERROR": return "networkUnavailable";
  }
  return "networkUnavailable";
}
