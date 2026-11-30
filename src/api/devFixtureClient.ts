/**
 * Development-only, synthetic UI fixtures. This module is dynamically loaded only
 * by `vite --mode fixtures`; production builds use the API client and omit this chunk.
 * The profile examples are public demo scenarios, not confidential material and not
 * an authorization mechanism. Client-side filtering here is never security policy.
 */
import { ApiClientError } from "./errors";
import type {
  AccessLensClient,
  AnswerResponse,
  AnswerCapabilities,
  AccessibleDocument,
  Citation,
  DemoProfile,
  DocumentListResponse,
  DocumentVersionRequest,
  DocumentView,
  EvidencePreviewRequest,
  PreparedSample,
  ProfileId,
  ProfileListResponse,
} from "../types";

const AS_OF = "2027-02-01";
const profiles: readonly DemoProfile[] = [
  {
    id: "LENA",
    name: "Lena Park",
    role: "Sales representative",
    summary: "Explores customer commitments and shared travel guidance.",
  },
  {
    id: "THEO",
    name: "Theo Kim",
    role: "Field deployment lead",
    summary: "Explores field deployment guidance and scoped travel exceptions.",
  },
  {
    id: "AMINA",
    name: "Amina Cole",
    role: "People Operations partner",
    summary: "Explores People Operations material and shared company guidance.",
  },
];

const samples: Record<ProfileId, readonly PreparedSample[]> = {
  LENA: [
    { id: "J1-LENA", prompt: "What response time should I promise for a priority support request?" },
    { id: "J2-LENA", prompt: "What is the 2027 travel meal allowance?" },
    { id: "J3-LENA", prompt: "On what date will bonuses be paid?" },
  ],
  THEO: [{ id: "J2-THEO", prompt: "What is the 2027 travel meal allowance?" }],
  AMINA: [
    { id: "J2-AMINA", prompt: "What is the 2027 travel meal allowance?" },
    { id: "J3-AMINA", prompt: "On what date will bonuses be paid?" },
  ],
};

const citationFixtures: Record<string, Citation> = {
  sales: {
    citationId: "dev-citation-sales-v3-2",
    versionId: "dev-sales-v3-2",
    passageId: "dev-sales-v3-2-p1",
    startOffset: 0,
    endOffset: 119,
    contentHash: "synthetic-sha256-sales-v3-2",
    queryDateMode: "current",
    asOf: AS_OF,
    title: "Sales Playbook",
    versionLabel: "v3.2",
    effectiveStart: "2026-06-01",
    effectiveEnd: null,
    passageExcerpt:
      "For a priority support request, provide an initial response within four business hours.",
  },
  travel: {
    citationId: "dev-citation-travel-v1-3",
    versionId: "dev-travel-v1-3",
    passageId: "dev-travel-v1-3-p1",
    startOffset: 0,
    endOffset: 113,
    contentHash: "synthetic-sha256-travel-v1-3",
    queryDateMode: "current",
    asOf: AS_OF,
    title: "General Travel Policy",
    versionLabel: "v1.3",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    passageExcerpt: "For travel during 2027, the general meal allowance is $60 per day.",
  },
  field: {
    citationId: "dev-citation-field-v2-1",
    versionId: "dev-field-v2-1",
    passageId: "dev-field-v2-1-p1",
    startOffset: 0,
    endOffset: 148,
    contentHash: "synthetic-sha256-field-v2-1",
    queryDateMode: "current",
    asOf: AS_OF,
    title: "Field Deployment Supplement",
    versionLabel: "v2.1",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    passageExcerpt:
      "For fictional Field Deployment beta-rollout travel, the meal allowance is $95 per day under a scoped exception.",
  },
  bonus: {
    citationId: "dev-citation-people-v1-0",
    versionId: "dev-people-v1-0",
    passageId: "dev-people-v1-0-p1",
    startOffset: 0,
    endOffset: 93,
    contentHash: "synthetic-sha256-people-v1-0",
    queryDateMode: "current",
    asOf: AS_OF,
    title: "Bonus Schedule",
    versionLabel: "v1.0",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    passageExcerpt: "The fictional annual bonus payment date is 2027-03-15.",
  },
};

const documentFixtures: readonly (AccessibleDocument & {
  readonly allowedProfiles: readonly ProfileId[];
  readonly content: string;
})[] = [
  {
    documentId: "DOC-SALES",
    versionId: "dev-sales-v3-1",
    title: "Sales Playbook",
    versionLabel: "v3.1",
    effectiveStart: "2026-01-01",
    effectiveEnd: "2026-06-01",
    allowedProfiles: ["LENA"],
    content: "For a priority support request, provide an initial response within one business day.",
  },
  {
    documentId: "DOC-SALES",
    versionId: "dev-sales-v3-2",
    title: "Sales Playbook",
    versionLabel: "v3.2",
    effectiveStart: "2026-06-01",
    effectiveEnd: null,
    allowedProfiles: ["LENA"],
    content: citationFixtures.sales.passageExcerpt,
  },
  {
    documentId: "DOC-TRAVEL",
    versionId: "dev-travel-v1-2",
    title: "General Travel Policy",
    versionLabel: "v1.2",
    effectiveStart: "2026-01-01",
    effectiveEnd: "2027-01-01",
    allowedProfiles: ["LENA", "THEO", "AMINA"],
    content: "For travel during 2026, the general meal allowance is $55 per day.",
  },
  {
    documentId: "DOC-TRAVEL",
    versionId: "dev-travel-v1-3",
    title: "General Travel Policy",
    versionLabel: "v1.3",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    allowedProfiles: ["LENA", "THEO", "AMINA"],
    content: citationFixtures.travel.passageExcerpt,
  },
  {
    documentId: "DOC-FIELD",
    versionId: "dev-field-v2-1",
    title: "Field Deployment Supplement",
    versionLabel: "v2.1",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    allowedProfiles: ["THEO"],
    content: citationFixtures.field.passageExcerpt,
  },
  {
    documentId: "DOC-BONUS",
    versionId: "dev-people-v1-0",
    title: "Bonus Schedule",
    versionLabel: "v1.0",
    effectiveStart: "2027-01-01",
    effectiveEnd: null,
    allowedProfiles: ["AMINA"],
    content: citationFixtures.bonus.passageExcerpt,
  },
];

export function createDevFixtureClient(): AccessLensClient {
  return {
    adapterMode: "fixtures",
    async getProfiles(signal) {
      await delay(signal);
      const response: ProfileListResponse = {
        profiles,
        identityNotice: "Development fixtures only. These selectable profiles are not authentication.",
      };
      return response;
    },
    async getCapabilities(signal): Promise<AnswerCapabilities> {
      await delay(signal);
      return {
        liveAnswersAvailable: false,
        identityMode: "public_demo_selector",
        dataMode: "development_fixtures",
      };
    },
    async selectProfile(profileId, signal) {
      await delay(signal);
      const profile = profiles.find((item) => item.id === profileId);
      if (!profile) throw new ApiClientError("INVALID_PROFILE", 400);
      return profile;
    },
    async getSamples(profileId, signal) {
      await delay(signal);
      return samples[profileId];
    },
    async getPreparedAnswer(profileId, sampleId, signal) {
      await delay(signal);
      if (!samples[profileId].some((sample) => sample.id === sampleId)) {
        throw new ApiClientError("INVALID_PROFILE", 400);
      }
      return makeAnswer(profileId, sampleId);
    },
    async askLiveQuestion(_profileId, _question, signal) {
      await delay(signal, 50);
      throw new ApiClientError("LIVE_MODEL_UNAVAILABLE", 503);
    },
    async previewEvidence(profileId, request, signal) {
      await delay(signal, 80);
      const citation = Object.values(citationFixtures).find(
        (item) => item.citationId === request.citationId && sameCitation(item, request),
      );
      if (!citation || !profileCanRead(profileId, citation.citationId)) {
        throw new ApiClientError("SOURCE_UNAVAILABLE", 404);
      }
      return {
        title: citation.title,
        versionLabel: citation.versionLabel,
        effectiveStart: citation.effectiveStart,
        effectiveEnd: citation.effectiveEnd,
        asOf: citation.asOf,
        historical: citation.queryDateMode === "historical",
        excerpt: citation.passageExcerpt,
      };
    },
    async listDocuments(profileId, signal): Promise<DocumentListResponse> {
      await delay(signal);
      const documents = documentFixtures
        .filter((document) =>
          document.allowedProfiles.includes(profileId) && isEffectiveOn(document, AS_OF),
        )
        .map((document) => ({
          documentId: document.documentId,
          versionId: document.versionId,
          title: document.title,
          versionLabel: document.versionLabel,
          effectiveStart: document.effectiveStart,
          effectiveEnd: document.effectiveEnd,
        }));
      return { documents, asOf: AS_OF };
    },
    async viewDocument(
      profileId,
      request: DocumentVersionRequest,
      signal,
    ): Promise<DocumentView> {
      await delay(signal);
      const document = documentFixtures.find((item) => item.versionId === request.versionId);
      if (
        !document ||
        !document.allowedProfiles.includes(profileId) ||
        !isEffectiveOn(document, request.asOf)
      ) {
        throw new ApiClientError("SOURCE_UNAVAILABLE", 404);
      }
      return {
        documentId: document.documentId,
        versionId: document.versionId,
        title: document.title,
        versionLabel: document.versionLabel,
        effectiveStart: document.effectiveStart,
        effectiveEnd: document.effectiveEnd,
        asOf: request.asOf,
        historical: request.asOf < AS_OF,
        content: document.content,
      };
    },
  };
}

function isEffectiveOn(
  document: Pick<AccessibleDocument, "effectiveStart" | "effectiveEnd">,
  asOf: string,
): boolean {
  return document.effectiveStart <= asOf &&
    (document.effectiveEnd === null || asOf < document.effectiveEnd);
}

function makeAnswer(profileId: ProfileId, sampleId: string): AnswerResponse {
  const prepared = (status: AnswerResponse["status"], text: string, keys: readonly string[]): AnswerResponse => {
    const citations = keys.map((key) => citationFixtures[key]);
    const claim = status === "answer" ? [{ text, citationIds: citations.map((item) => item.citationId) }] : [];
    return {
      requestId: `fixture-${sampleId.toLowerCase()}`,
      status,
      mode: "prepared_demo",
      asOf: AS_OF,
      corpusGeneration: "northstar-corpus-v1.0-fixture",
      answerText: text,
      claims: claim,
      citations,
      provenance: { preparedSampleId: sampleId, fixtureRevision: "accesslens-fixtures-v1" },
    };
  };

  if (sampleId === "J1-LENA" && profileId === "LENA") {
    return prepared("answer", "Four business hours.", ["sales"]);
  }
  if (sampleId.startsWith("J2-") && profileId === "THEO") {
    return prepared("answer", "$95 per day for Field Deployment beta-rollout travel.", ["field", "travel"]);
  }
  if (sampleId.startsWith("J2-")) {
    return prepared("answer", "$60 per day for 2027 travel.", ["travel"]);
  }
  if (sampleId === "J3-LENA" && profileId === "LENA") {
    return prepared(
      "insufficient_evidence",
      "I can’t determine that from sources available to this demo profile.",
      [],
    );
  }
  if (sampleId === "J3-AMINA" && profileId === "AMINA") {
    return prepared("answer", "2027-03-15.", ["bonus"]);
  }
  throw new ApiClientError("INVALID_PROFILE", 400);
}

function profileCanRead(profileId: ProfileId, citationId: string): boolean {
  if (citationId === citationFixtures.sales.citationId) return profileId === "LENA";
  if (citationId === citationFixtures.field.citationId) return profileId === "THEO";
  if (citationId === citationFixtures.bonus.citationId) return profileId === "AMINA";
  return citationId === citationFixtures.travel.citationId;
}

function sameCitation(citation: Citation, request: EvidencePreviewRequest): boolean {
  return citation.versionId === request.versionId &&
    citation.passageId === request.passageId &&
    citation.startOffset === request.startOffset &&
    citation.endOffset === request.endOffset &&
    citation.contentHash === request.contentHash &&
    citation.queryDateMode === request.queryDateMode &&
    citation.asOf === request.asOf;
}

function delay(signal?: AbortSignal, milliseconds = 180): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Request was cancelled", "AbortError"));
      return;
    }
    const timeout = window.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    const onAbort = () => {
      window.clearTimeout(timeout);
      signal?.removeEventListener("abort", onAbort);
      reject(new DOMException("Request was cancelled", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}
