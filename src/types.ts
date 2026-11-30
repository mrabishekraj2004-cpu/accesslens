export const PROFILE_IDS = ["LENA", "THEO", "AMINA"] as const;

export type ProfileId = (typeof PROFILE_IDS)[number];
export type AnswerStatus = "answer" | "insufficient_evidence" | "conflict";
export type AnswerMode = "prepared_demo" | "live_model" | "retrieval_only" | "retrieved_excerpt";
export type QueryDateMode = "current" | "historical";

export interface DemoProfile {
  readonly id: ProfileId;
  readonly name: string;
  readonly role: string;
  readonly summary: string;
}

export interface PreparedSample {
  readonly id: string;
  readonly prompt: string;
}

export interface Citation {
  readonly citationId: string;
  readonly versionId: string;
  readonly passageId: string;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly contentHash: string;
  readonly queryDateMode: QueryDateMode;
  readonly asOf: string;
  readonly title: string;
  readonly versionLabel: string;
  readonly effectiveStart: string;
  readonly effectiveEnd: string | null;
  readonly passageExcerpt: string;
}

export interface AnswerClaim {
  readonly text: string;
  readonly citationIds: readonly string[];
}

export interface AnswerProvenance {
  readonly preparedSampleId?: string;
  readonly fixtureRevision?: string;
  readonly provider?: string;
  readonly modelId?: string;
  readonly embeddingModelId?: string;
  readonly promptRevision?: string;
  readonly inputTokens?: number;
  readonly outputTokens?: number;
}

export interface AnswerResponse {
  readonly requestId: string;
  readonly status: AnswerStatus;
  readonly mode: AnswerMode;
  readonly asOf: string;
  readonly corpusGeneration: string;
  readonly answerText: string;
  readonly claims: readonly AnswerClaim[];
  readonly citations: readonly Citation[];
  readonly provenance: AnswerProvenance;
}

export interface EvidencePreviewRequest {
  readonly citationId: string;
  readonly versionId: string;
  readonly passageId: string;
  readonly startOffset: number;
  readonly endOffset: number;
  readonly contentHash: string;
  readonly queryDateMode: QueryDateMode;
  readonly asOf: string;
}

export interface EvidencePreview {
  readonly title: string;
  readonly versionLabel: string;
  readonly effectiveStart: string;
  readonly effectiveEnd: string | null;
  readonly asOf: string;
  readonly historical: boolean;
  readonly excerpt: string;
}

export interface AccessibleDocument {
  readonly documentId: string;
  readonly versionId: string;
  readonly title: string;
  readonly versionLabel: string;
  readonly effectiveStart: string;
  readonly effectiveEnd: string | null;
}

export interface DocumentListResponse {
  readonly documents: readonly AccessibleDocument[];
  readonly asOf: string;
}

export interface DocumentVersionRequest {
  readonly versionId: string;
  readonly asOf: string;
}

export interface DocumentView {
  readonly documentId: string;
  readonly versionId: string;
  readonly title: string;
  readonly versionLabel: string;
  readonly effectiveStart: string;
  readonly effectiveEnd: string | null;
  readonly asOf: string;
  readonly historical: boolean;
  readonly content: string;
}

export type ApiErrorCode =
  | "INVALID_PROFILE"
  | "INVALID_REQUEST"
  | "SOURCE_UNAVAILABLE"
  | "CITATION_STALE"
  | "REQUEST_TOO_LARGE"
  | "RATE_LIMITED"
  | "INDEX_NOT_READY"
  | "ACCESS_STATE_CHANGED"
  | "LIVE_MODEL_UNAVAILABLE"
  | "RETRIEVAL_UNAVAILABLE"
  | "MODEL_TIMEOUT"
  | "MODEL_OUTPUT_REJECTED"
  | "INTERNAL_ERROR"
  | "INVALID_RESPONSE"
  | "NETWORK_ERROR";

export type AppErrorState =
  | "invalidProfile"
  | "invalidRequest"
  | "requestTooLarge"
  | "rateLimited"
  | "sourceUnavailable"
  | "citationStale"
  | "sourcesUpdating"
  | "retrievalUnavailable"
  | "liveUnavailable"
  | "modelTimeout"
  | "modelRefusal"
  | "invalidResult"
  | "serviceError"
  | "networkUnavailable";

export interface ProfileListResponse {
  readonly profiles: readonly DemoProfile[];
  readonly identityNotice: string;
}

export interface AnswerCapabilities {
  readonly liveAnswersAvailable: boolean;
  readonly identityMode: "public_demo_selector";
  readonly dataMode: "unavailable" | "development_fixtures" | "postgresql";
}

export interface AccessLensClient {
  readonly adapterMode: "api" | "fixtures";
  getProfiles(signal?: AbortSignal): Promise<ProfileListResponse>;
  getCapabilities(signal?: AbortSignal): Promise<AnswerCapabilities>;
  selectProfile(profileId: ProfileId, signal?: AbortSignal): Promise<DemoProfile>;
  getSamples(profileId: ProfileId, signal?: AbortSignal): Promise<readonly PreparedSample[]>;
  getPreparedAnswer(
    profileId: ProfileId,
    sampleId: string,
    signal?: AbortSignal,
  ): Promise<AnswerResponse>;
  askLiveQuestion(
    profileId: ProfileId,
    question: string,
    signal?: AbortSignal,
  ): Promise<AnswerResponse>;
  previewEvidence(
    profileId: ProfileId,
    citation: EvidencePreviewRequest,
    signal?: AbortSignal,
  ): Promise<EvidencePreview>;
  listDocuments(profileId: ProfileId, signal?: AbortSignal): Promise<DocumentListResponse>;
  viewDocument(
    profileId: ProfileId,
    request: DocumentVersionRequest,
    signal?: AbortSignal,
  ): Promise<DocumentView>;
}
