import { ApiClientError } from "./errors";
import type {
  AccessLensClient,
  AccessibleDocument,
  AnswerClaim,
  AnswerCapabilities,
  AnswerResponse,
  ApiErrorCode,
  Citation,
  DemoProfile,
  DocumentListResponse,
  DocumentVersionRequest,
  DocumentView,
  EvidencePreview,
  EvidencePreviewRequest,
  PreparedSample,
  ProfileId,
  ProfileListResponse,
} from "../types";
import { PROFILE_IDS } from "../types";

const PROFILE_PRESENTATION: Record<ProfileId, Pick<DemoProfile, "role" | "summary">> = {
  LENA: {
    role: "Sales representative",
    summary: "Explores customer commitments and shared travel guidance.",
  },
  THEO: {
    role: "Field deployment lead",
    summary: "Explores field deployment guidance and scoped travel exceptions.",
  },
  AMINA: {
    role: "People Operations partner",
    summary: "Explores People Operations material and shared company guidance.",
  },
};

export class HttpAccessLensClient implements AccessLensClient {
  readonly adapterMode = "api" as const;
  private readonly baseUrl: string;

  constructor(baseUrl = "") {
    this.baseUrl = baseUrl.replace(/\/$/, "");
  }

  async getProfiles(signal?: AbortSignal): Promise<ProfileListResponse> {
    const raw = await this.request<unknown>("/demo/profiles", {
      method: "GET",
      ...(signal ? { signal } : {}),
    });
    if (!isRecord(raw) || !Array.isArray(raw.profiles)) {
      throw new ApiClientError("INVALID_RESPONSE");
    }
    const profiles = raw.profiles.map(mapProfile);
    if (profiles.length === 0) throw new ApiClientError("INVALID_RESPONSE");
    return {
      profiles,
      identityNotice:
        readString(raw.identity_notice) ??
        "These are fictional demo profiles, not authenticated users.",
    };
  }

  async getCapabilities(signal?: AbortSignal): Promise<AnswerCapabilities> {
    const raw = await this.request<unknown>("/demo/capabilities", {
      method: "GET",
      ...(signal ? { signal } : {}),
    });
    if (
      !isRecord(raw) ||
      typeof raw.live_answers_available !== "boolean" ||
      raw.identity_mode !== "public_demo_selector" ||
      !isDataMode(raw.data_mode)
    ) {
      throw new ApiClientError("INVALID_RESPONSE");
    }
    return {
      liveAnswersAvailable: raw.live_answers_available,
      identityMode: "public_demo_selector",
      dataMode: raw.data_mode,
    };
  }

  async selectProfile(profileId: ProfileId, signal?: AbortSignal): Promise<DemoProfile> {
    const raw = await this.request<unknown>("/demo/profile", {
      method: "POST",
      body: { profile_id: profileId },
      ...(signal ? { signal } : {}),
    });
    const value = isRecord(raw) && isRecord(raw.profile) ? raw.profile : raw;
    return mapProfile(value);
  }

  async getSamples(profileId: ProfileId, signal?: AbortSignal): Promise<readonly PreparedSample[]> {
    const raw = await this.request<unknown>("/demo/samples", {
      method: "GET",
      profileId,
      ...(signal ? { signal } : {}),
    });
    if (!isRecord(raw) || !Array.isArray(raw.samples)) throw new ApiClientError("INVALID_RESPONSE");
    return raw.samples.map((sample): PreparedSample => {
      if (!isRecord(sample)) throw new ApiClientError("INVALID_RESPONSE");
      const id = readString(sample.sample_id);
      const prompt = readString(sample.prompt);
      if (!id || !prompt) throw new ApiClientError("INVALID_RESPONSE");
      return { id, prompt };
    });
  }

  async getPreparedAnswer(
    profileId: ProfileId,
    sampleId: string,
    signal?: AbortSignal,
  ): Promise<AnswerResponse> {
    const raw = await this.request<unknown>("/demo/answers", {
      method: "POST",
      profileId,
      body: { sample_id: sampleId },
      ...(signal ? { signal } : {}),
    });
    const answer = mapAnswer(raw);
    if (answer.mode !== "prepared_demo") throw new ApiClientError("INVALID_RESPONSE");
    return answer;
  }

  async askLiveQuestion(
    profileId: ProfileId,
    question: string,
    signal?: AbortSignal,
  ): Promise<AnswerResponse> {
    const raw = await this.request<unknown>("/questions", {
      method: "POST",
      profileId,
      body: { question, mode: "live" },
      ...(signal ? { signal } : {}),
    });
    return mapAnswer(raw);
  }

  async previewEvidence(
    profileId: ProfileId,
    citation: EvidencePreviewRequest,
    signal?: AbortSignal,
  ): Promise<EvidencePreview> {
    const raw = await this.request<unknown>("/evidence/preview", {
      method: "POST",
      profileId,
      body: {
        citation_id: citation.citationId,
        version_id: citation.versionId,
        passage_id: citation.passageId,
        start_offset: citation.startOffset,
        end_offset: citation.endOffset,
        content_hash: citation.contentHash,
        query_date_mode: citation.queryDateMode,
        as_of: citation.asOf,
      },
      ...(signal ? { signal } : {}),
    });
    if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
    const title = readString(raw.title);
    const versionLabel = readString(raw.version_label);
    const effectiveStart = readString(raw.effective_start);
    const asOf = readString(raw.as_of);
    const excerpt = readString(raw.excerpt);
    if (!title || !versionLabel || !effectiveStart || !asOf || !excerpt) {
      throw new ApiClientError("INVALID_RESPONSE");
    }
    return {
      title,
      versionLabel,
      effectiveStart,
      effectiveEnd: readNullableString(raw.effective_end),
      asOf,
      historical: raw.historical === true || citation.queryDateMode === "historical",
      excerpt,
    };
  }

  async listDocuments(
    profileId: ProfileId,
    signal?: AbortSignal,
  ): Promise<DocumentListResponse> {
    const raw = await this.request<unknown>("/documents", {
      method: "GET",
      profileId,
      ...(signal ? { signal } : {}),
    });
    if (!isRecord(raw) || !Array.isArray(raw.documents)) {
      throw new ApiClientError("INVALID_RESPONSE");
    }
    const asOf = readString(raw.as_of);
    if (!asOf) throw new ApiClientError("INVALID_RESPONSE");
    return { asOf, documents: raw.documents.map(mapDocument) };
  }

  async viewDocument(
    profileId: ProfileId,
    request: DocumentVersionRequest,
    signal?: AbortSignal,
  ): Promise<DocumentView> {
    const raw = await this.request<unknown>("/documents/view", {
      method: "POST",
      profileId,
      body: { version_id: request.versionId, as_of: request.asOf },
      ...(signal ? { signal } : {}),
    });
    if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
    const documentId = readString(raw.document_id);
    const versionId = readString(raw.version_id);
    const title = readString(raw.title);
    const versionLabel = readString(raw.version_label);
    const effectiveStart = readString(raw.effective_start);
    const asOf = readString(raw.as_of);
    const content = readString(raw.content);
    if (
      !documentId || !versionId || !title || !versionLabel || !effectiveStart ||
      !asOf || !content || typeof raw.historical !== "boolean"
    ) {
      throw new ApiClientError("INVALID_RESPONSE");
    }
    return {
      documentId,
      versionId,
      title,
      versionLabel,
      effectiveStart,
      effectiveEnd: readNullableString(raw.effective_end),
      asOf,
      historical: raw.historical,
      content,
    };
  }

  private async request<T>(
    path: string,
    options: {
      method: "GET" | "POST";
      profileId?: ProfileId;
      body?: unknown;
      signal?: AbortSignal;
    },
  ): Promise<T> {
    const headers = new Headers({ Accept: "application/json" });
    if (options.body !== undefined) headers.set("Content-Type", "application/json");
    if (options.profileId) headers.set("X-Demo-Profile", options.profileId);

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}/api/v1${path}`, {
        method: options.method,
        headers,
        ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
        ...(options.signal ? { signal: options.signal } : {}),
        cache: "no-store",
        credentials: "omit",
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      throw new ApiClientError("NETWORK_ERROR");
    }

    const payload: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const code = getApiErrorCode(payload, response.status);
      const retryHeader = response.headers.get("Retry-After");
      const retryAfter = retryHeader && /^\d+$/.test(retryHeader) ? Number(retryHeader) : null;
      throw new ApiClientError(code, response.status, retryAfter);
    }
    return payload as T;
  }
}

function mapProfile(raw: unknown): DemoProfile {
  if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
  const id = readProfileId(raw.profile_id) ?? readProfileId(raw.id);
  const name = readString(raw.label) ?? readString(raw.display_name) ?? readString(raw.name);
  if (!id || !name) throw new ApiClientError("INVALID_RESPONSE");
  return { id, name, ...PROFILE_PRESENTATION[id] };
}

function mapDocument(raw: unknown): AccessibleDocument {
  if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
  const documentId = readString(raw.document_id);
  const versionId = readString(raw.version_id);
  const title = readString(raw.title);
  const versionLabel = readString(raw.version_label);
  const effectiveStart = readString(raw.effective_start);
  if (!documentId || !versionId || !title || !versionLabel || !effectiveStart) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  return {
    documentId,
    versionId,
    title,
    versionLabel,
    effectiveStart,
    effectiveEnd: readNullableString(raw.effective_end),
  };
}

function mapAnswer(raw: unknown): AnswerResponse {
  if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
  const requestId = readString(raw.request_id);
  const status = raw.status;
  const mode = raw.mode;
  const asOf = readString(raw.as_of);
  const corpusGeneration = readString(raw.corpus_generation);
  const answerText = readString(raw.answer_text);
  if (
    !requestId ||
    !isAnswerStatus(status) ||
    !isAnswerMode(mode) ||
    !asOf ||
    !corpusGeneration ||
    answerText === null ||
    !Array.isArray(raw.citations)
  ) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  const citations = raw.citations.map(mapCitation);
  const claims: AnswerClaim[] = Array.isArray(raw.claims)
    ? raw.claims.map(mapClaim)
    : answerText && citations.length
      ? [{ text: answerText, citationIds: citations.map((citation) => citation.citationId) }]
      : [];
  const citationIds = new Set(citations.map((citation) => citation.citationId));
  if (claims.some((claim) => claim.citationIds.length === 0 || claim.citationIds.some((id) => !citationIds.has(id)))) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  if (status === "answer" && (claims.length === 0 || citations.length === 0)) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  if (status === "insufficient_evidence" && citations.length > 0) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  if (status === "conflict" && citations.length < 2) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  const provenanceRaw = isRecord(raw.provenance) ? raw.provenance : {};
  return {
    requestId,
    status,
    mode,
    asOf,
    corpusGeneration,
    answerText,
    claims,
    citations,
    provenance: {
      ...(readString(provenanceRaw.prepared_sample_id)
        ? { preparedSampleId: readString(provenanceRaw.prepared_sample_id)! }
        : {}),
      ...(readString(provenanceRaw.fixture_revision)
        ? { fixtureRevision: readString(provenanceRaw.fixture_revision)! }
        : {}),
      ...(readString(provenanceRaw.provider) ? { provider: readString(provenanceRaw.provider)! } : {}),
      ...(readString(provenanceRaw.model_id) ? { modelId: readString(provenanceRaw.model_id)! } : {}),
      ...(readString(provenanceRaw.embedding_model_id)
        ? { embeddingModelId: readString(provenanceRaw.embedding_model_id)! }
        : {}),
      ...(readString(provenanceRaw.prompt_revision)
        ? { promptRevision: readString(provenanceRaw.prompt_revision)! }
        : {}),
      ...(isFiniteNumber(provenanceRaw.input_tokens) ? { inputTokens: provenanceRaw.input_tokens } : {}),
      ...(isFiniteNumber(provenanceRaw.output_tokens)
        ? { outputTokens: provenanceRaw.output_tokens }
        : {}),
    },
  };
}

function mapCitation(raw: unknown): Citation {
  if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
  const citationId = readString(raw.citation_id);
  const versionId = readString(raw.version_id);
  const passageId = readString(raw.passage_id);
  const contentHash = readString(raw.content_hash);
  const queryDateMode = raw.query_date_mode;
  const asOf = readString(raw.as_of);
  const title = readString(raw.title);
  const versionLabel = readString(raw.version_label);
  const effectiveStart = readString(raw.effective_start);
  const passageExcerpt = readString(raw.excerpt) ?? readString(raw.passage_excerpt);
  const startOffset = raw.start_offset;
  const endOffset = raw.end_offset;
  if (
    !citationId || !versionId || !passageId || !contentHash ||
    (queryDateMode !== "current" && queryDateMode !== "historical") || !asOf || !title ||
    !versionLabel || !effectiveStart || !passageExcerpt || !isFiniteNumber(startOffset) ||
    !isFiniteNumber(endOffset)
  ) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  return {
    citationId,
    versionId,
    passageId,
    startOffset,
    endOffset,
    contentHash,
    queryDateMode,
    asOf,
    title,
    versionLabel,
    effectiveStart,
    effectiveEnd: readNullableString(raw.effective_end),
    passageExcerpt,
  };
}

function mapClaim(raw: unknown): AnswerClaim {
  if (!isRecord(raw)) throw new ApiClientError("INVALID_RESPONSE");
  const text = readString(raw.text) ?? readString(raw.claim);
  const citationIds = raw.citation_ids ?? raw.citationIds;
  if (!text || !Array.isArray(citationIds) || citationIds.some((id) => typeof id !== "string")) {
    throw new ApiClientError("INVALID_RESPONSE");
  }
  return { text, citationIds };
}

function getApiErrorCode(payload: unknown, status: number): ApiErrorCode {
  const rawCode = isRecord(payload)
    ? (isRecord(payload.error) ? payload.error.code : payload.code)
    : null;
  const known: readonly ApiErrorCode[] = [
    "INVALID_PROFILE", "INVALID_REQUEST", "SOURCE_UNAVAILABLE", "CITATION_STALE",
    "REQUEST_TOO_LARGE", "RATE_LIMITED", "INDEX_NOT_READY", "ACCESS_STATE_CHANGED",
    "LIVE_MODEL_UNAVAILABLE", "RETRIEVAL_UNAVAILABLE", "MODEL_TIMEOUT",
    "MODEL_OUTPUT_REJECTED", "INTERNAL_ERROR",
  ];
  if (typeof rawCode === "string" && known.includes(rawCode as ApiErrorCode)) {
    return rawCode as ApiErrorCode;
  }
  if (status === 400) return "INVALID_REQUEST";
  if (status === 404) return "SOURCE_UNAVAILABLE";
  if (status === 409) return "CITATION_STALE";
  if (status === 413) return "REQUEST_TOO_LARGE";
  if (status === 429) return "RATE_LIMITED";
  if (status === 504) return "MODEL_TIMEOUT";
  if (status === 502) return "MODEL_OUTPUT_REJECTED";
  if (status === 503) return "INDEX_NOT_READY";
  return "INVALID_RESPONSE";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function readNullableString(value: unknown): string | null {
  return value === null || typeof value === "undefined" ? null : readString(value);
}

function readProfileId(value: unknown): ProfileId | null {
  return typeof value === "string" && PROFILE_IDS.includes(value as ProfileId)
    ? (value as ProfileId)
    : null;
}

function isAnswerStatus(value: unknown): value is AnswerResponse["status"] {
  return value === "answer" || value === "insufficient_evidence" || value === "conflict";
}

function isAnswerMode(value: unknown): value is AnswerResponse["mode"] {
  return value === "prepared_demo" || value === "live_model" || value === "retrieval_only" || value === "retrieved_excerpt";
}

function isDataMode(value: unknown): value is AnswerCapabilities["dataMode"] {
  return value === "unavailable" || value === "development_fixtures" || value === "postgresql";
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}
