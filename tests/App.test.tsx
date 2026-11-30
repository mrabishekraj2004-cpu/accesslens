import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiClientError } from "../src/api/errors";
import { App } from "../src/App";
import type {
  AccessLensClient,
  AnswerResponse,
  Citation,
  DemoProfile,
  EvidencePreview,
  EvidencePreviewRequest,
  PreparedSample,
  ProfileId,
  ProfileListResponse,
} from "../src/types";

const profiles: readonly DemoProfile[] = [
  { id: "LENA", name: "Lena Park", role: "Sales representative", summary: "Sales demo profile." },
  { id: "THEO", name: "Theo Kim", role: "Field deployment lead", summary: "Field demo profile." },
  { id: "AMINA", name: "Amina Cole", role: "People Operations partner", summary: "People demo profile." },
];

const samples: Record<ProfileId, readonly PreparedSample[]> = {
  LENA: [
    { id: "J1-LENA", prompt: "What response time should I promise for a priority support request?" },
    { id: "J2-LENA", prompt: "What is the 2027 travel meal allowance?" },
    { id: "J3-LENA", prompt: "On what date will bonuses be paid?" },
  ],
  THEO: [{ id: "J2-THEO", prompt: "What is the 2027 travel meal allowance?" }],
  AMINA: [{ id: "J3-AMINA", prompt: "On what date will bonuses be paid?" }],
};

const salesCitation: Citation = {
  citationId: "cite-sales-32",
  versionId: "sales-32",
  passageId: "sales-32-p1",
  startOffset: 0,
  endOffset: 88,
  contentHash: "synthetic-hash-sales-32",
  queryDateMode: "current",
  asOf: "2027-02-01",
  title: "Sales Playbook",
  versionLabel: "v3.2",
  effectiveStart: "2026-06-01",
  effectiveEnd: null,
  passageExcerpt: "For a priority support request, provide an initial response within four business hours.",
};

const travelCitation: Citation = {
  citationId: "cite-travel-13",
  versionId: "travel-13",
  passageId: "travel-13-p1",
  startOffset: 0,
  endOffset: 69,
  contentHash: "synthetic-hash-travel-13",
  queryDateMode: "current",
  asOf: "2027-02-01",
  title: "General Travel Policy",
  versionLabel: "v1.3",
  effectiveStart: "2027-01-01",
  effectiveEnd: null,
  passageExcerpt: "For travel during 2027, the general meal allowance is $60 per day.",
};

const fieldCitation: Citation = {
  citationId: "cite-field-21",
  versionId: "field-21",
  passageId: "field-21-p1",
  startOffset: 0,
  endOffset: 106,
  contentHash: "synthetic-hash-field-21",
  queryDateMode: "current",
  asOf: "2027-02-01",
  title: "Field Deployment Supplement",
  versionLabel: "v2.1",
  effectiveStart: "2027-01-01",
  effectiveEnd: null,
  passageExcerpt: "For fictional Field Deployment beta-rollout travel, the meal allowance is $95 per day.",
};

const bonusCitation: Citation = {
  citationId: "cite-bonus-10",
  versionId: "bonus-10",
  passageId: "bonus-10-p1",
  startOffset: 0,
  endOffset: 57,
  contentHash: "synthetic-hash-bonus-10",
  queryDateMode: "current",
  asOf: "2027-02-01",
  title: "Bonus Schedule",
  versionLabel: "v1.0",
  effectiveStart: "2027-01-01",
  effectiveEnd: null,
  passageExcerpt: "The fictional annual bonus payment date is 2027-03-15.",
};

function answer(
  response: Partial<AnswerResponse> & Pick<AnswerResponse, "status" | "answerText" | "citations">,
): AnswerResponse {
  return {
    requestId: "fixture-test-request",
    status: response.status,
    mode: response.mode ?? "prepared_demo",
    asOf: "2027-02-01",
    corpusGeneration: "northstar-corpus-v1.0-fixture",
    answerText: response.answerText,
    claims: response.claims ?? (response.status === "answer"
      ? [{ text: response.answerText, citationIds: response.citations.map((item) => item.citationId) }]
      : []),
    citations: response.citations,
    provenance: response.provenance ?? { preparedSampleId: "fixture-test", fixtureRevision: "test-v1" },
  };
}

function preview(citation: Citation): EvidencePreview {
  return {
    title: citation.title,
    versionLabel: citation.versionLabel,
    effectiveStart: citation.effectiveStart,
    effectiveEnd: citation.effectiveEnd,
    asOf: citation.asOf,
    historical: citation.queryDateMode === "historical",
    excerpt: citation.passageExcerpt,
  };
}

function makeClient(overrides: Partial<AccessLensClient> = {}): AccessLensClient {
  const defaults: AccessLensClient = {
    adapterMode: "fixtures",
    getProfiles: vi.fn(async (): Promise<ProfileListResponse> => ({
      profiles,
      identityNotice: "Fictional selectable demo profiles.",
    })),
    getCapabilities: vi.fn(async () => ({
      liveAnswersAvailable: false,
      identityMode: "public_demo_selector" as const,
      dataMode: "development_fixtures" as const,
    })),
    selectProfile: vi.fn(async (profileId: ProfileId) => profiles.find((profile) => profile.id === profileId)!),
    getSamples: vi.fn(async (profileId: ProfileId) => samples[profileId]),
    getPreparedAnswer: vi.fn(async (_profileId: ProfileId, sampleId: string) => {
      if (sampleId === "J1-LENA") return answer({ status: "answer", answerText: "Four business hours.", citations: [salesCitation] });
      if (sampleId.startsWith("J2-") && sampleId.endsWith("THEO")) {
        return answer({ status: "answer", answerText: "$95 per day for Field Deployment beta-rollout travel.", citations: [fieldCitation, travelCitation] });
      }
      if (sampleId.startsWith("J2-")) return answer({ status: "answer", answerText: "$60 per day for 2027 travel.", citations: [travelCitation] });
      if (sampleId === "J3-LENA") {
        return answer({ status: "insufficient_evidence", answerText: "I can’t determine that from sources available to this demo profile.", citations: [] });
      }
      if (sampleId === "J3-AMINA") return answer({ status: "answer", answerText: "2027-03-15.", citations: [bonusCitation] });
      throw new ApiClientError("INVALID_PROFILE", 400);
    }),
    askLiveQuestion: vi.fn(async () => { throw new ApiClientError("LIVE_MODEL_UNAVAILABLE", 503); }),
    previewEvidence: vi.fn(async (_profileId: ProfileId, request: EvidencePreviewRequest) => {
      const citation = [salesCitation, travelCitation, fieldCitation, bonusCitation].find((item) => item.citationId === request.citationId);
      if (!citation) throw new ApiClientError("SOURCE_UNAVAILABLE", 404);
      return preview(citation);
    }),
    listDocuments: vi.fn(async () => ({ asOf: "2027-02-01", documents: [] })),
    viewDocument: vi.fn(async (_profileId, request) => ({
      documentId: "DOC-SALES",
      versionId: request.versionId,
      title: "Sales Playbook",
      versionLabel: "v3.2",
      effectiveStart: "2026-06-01",
      effectiveEnd: null,
      asOf: request.asOf,
      historical: false,
      content: "Fictional document content.",
    })),
  };
  return { ...defaults, ...overrides };
}

async function enterWorkspace(user: ReturnType<typeof userEvent.setup>, profileName = "Lena Park") {
  await screen.findByRole("button", { name: /Try the demo/ });
  await user.click(screen.getByRole("button", { name: /Try the demo/ }));
  await user.click(screen.getByRole("button", { name: /Choose a demo identity/ }));
  await user.click(screen.getByRole("button", { name: new RegExp(profileName) }));
  await user.click(screen.getByRole("button", { name: /Continue as/ }));
  await screen.findByRole("heading", { name: "Ask a question" });
}

describe("AccessLens frontend", () => {
  it("labels fixture-backed API responses as simulated and non-PostgreSQL", async () => {
    const user = userEvent.setup();
    const client = makeClient({ adapterMode: "api" });
    render(<App client={client} adapterMode="api" />);
    await user.click(await screen.findByRole("button", { name: /Try the demo/ }));
    await user.click(screen.getByRole("button", { name: /Choose a demo identity/ }));
    expect(screen.getByText(/API DEVELOPMENT FIXTURES · IN-MEMORY · NOT POSTGRESQL/)).toBeInTheDocument();
  });

  it("shows a capability API failure instead of hiding unknown data provenance", async () => {
    const client = makeClient({
      adapterMode: "api",
      getCapabilities: vi.fn(async () => { throw new ApiClientError("NETWORK_ERROR"); }),
    });
    render(<App client={client} adapterMode="api" />);
    expect(await screen.findByRole("heading", { name: "Demo profiles could not be loaded" })).toBeInTheDocument();
    expect(screen.queryByText(/DEVELOPMENT FIXTURES/)).not.toBeInTheDocument();
    expect(screen.getByText(/No development data was substituted/)).toBeInTheDocument();
  });

  it("shows a prepared answer with exact-version citation preview and keyboard close", async () => {
    const user = userEvent.setup();
    const client = makeClient();
    render(<App client={client} adapterMode="fixtures" />);
    await enterWorkspace(user);

    await user.click(screen.getByRole("button", { name: /What response time should I promise/ }));
    expect(await screen.findByText("Four business hours.")).toBeInTheDocument();
    expect(screen.getByText("PREPARED DEMO ANSWER · NOT GENERATED LIVE")).toBeInTheDocument();
    expect(screen.getByText(/DEVELOPMENT FIXTURES · NO BACKEND/)).toBeInTheDocument();

    const citationButton = screen.getByRole("button", { name: /Open exact passage/ });
    await user.click(citationButton);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Sales Playbook" })).toBeInTheDocument();
    expect(within(dialog).getByText(/four business hours/)).toBeInTheDocument();
    expect(client.previewEvidence).toHaveBeenCalledWith("LENA", expect.objectContaining({
      citationId: salesCitation.citationId,
      versionId: salesCitation.versionId,
      queryDateMode: "current",
      asOf: "2027-02-01",
    }), expect.any(AbortSignal));

    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await waitFor(() => expect(document.activeElement).toBe(citationButton));
    expect(client.askLiveQuestion).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /Live mode unavailable/ })).toBeDisabled();
  });

  it("reports a positive backend capability without enabling an unintegrated live form", async () => {
    const user = userEvent.setup();
    const client = makeClient({
      getCapabilities: vi.fn(async () => ({
        liveAnswersAvailable: true,
        identityMode: "public_demo_selector" as const,
        dataMode: "unavailable" as const,
      })),
    });
    render(<App client={client} adapterMode="api" />);
    await enterWorkspace(user);
    expect(screen.getByRole("heading", { name: "Live answers are not connected here" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Live form not integrated" })).toBeDisabled();
    expect(client.askLiveQuestion).not.toHaveBeenCalled();
  });

  it("shows an internal service failure as distinct from a network failure", async () => {
    const user = userEvent.setup();
    const client = makeClient({
      getPreparedAnswer: vi.fn(async () => { throw new ApiClientError("INTERNAL_ERROR", 500); }),
    });
    render(<App client={client} adapterMode="api" />);
    await enterWorkspace(user);
    await user.click(screen.getByRole("button", { name: /What response time should I promise/ }));
    expect(await screen.findByRole("heading", { name: "The service could not complete this request" })).toBeInTheDocument();
    expect(screen.queryByText(/service could not be reached/i)).not.toBeInTheDocument();
  });

  it("clears profile data, aborts pending work, and ignores a stale response", async () => {
    const user = userEvent.setup();
    let resolveOldAnswer: ((value: AnswerResponse) => void) | undefined;
    let oldSignal: AbortSignal | undefined;
    const client = makeClient({
      getPreparedAnswer: vi.fn((_profileId, sampleId, signal) => {
        if (sampleId === "J2-LENA") {
          oldSignal = signal;
          return new Promise<AnswerResponse>((resolve) => { resolveOldAnswer = resolve; });
        }
        if (sampleId === "J2-THEO") {
          return Promise.resolve(answer({ status: "answer", answerText: "$95 per day for Field Deployment beta-rollout travel.", citations: [fieldCitation, travelCitation] }));
        }
        return Promise.resolve(answer({ status: "answer", answerText: "Four business hours.", citations: [salesCitation] }));
      }),
    });
    render(<App client={client} adapterMode="fixtures" />);
    await enterWorkspace(user);

    await user.click(screen.getByRole("button", { name: /What is the 2027 travel meal allowance/ }));
    expect(await screen.findByText("No answer or citation appears until the response is ready.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Switch profile" }));
    await user.click(screen.getByRole("button", { name: /Theo Kim/ }));
    expect(oldSignal?.aborted).toBe(true);
    expect(screen.queryByText("$60 per day for 2027 travel.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Continue as/ }));
    expect(await screen.findByRole("status")).toHaveTextContent("Profile changed. The previous answer and preview were cleared.");

    resolveOldAnswer?.(answer({ status: "answer", answerText: "$60 per day for 2027 travel.", citations: [travelCitation] }));
    await user.click(screen.getByRole("button", { name: /What is the 2027 travel meal allowance/ }));
    expect(await screen.findByText("$95 per day for Field Deployment beta-rollout travel.")).toBeInTheDocument();
    expect(screen.queryByText("$60 per day for 2027 travel.")).not.toBeInTheDocument();
    expect(document.querySelector(".active-profile")).toHaveTextContent("Theo Kim");
  });

  it("keeps inaccessible preview text and metadata out of the visitor response", async () => {
    const user = userEvent.setup();
    const client = makeClient({
      previewEvidence: vi.fn(async () => { throw new ApiClientError("SOURCE_UNAVAILABLE", 404); }),
    });
    render(<App client={client} adapterMode="fixtures" />);
    await enterWorkspace(user);
    await user.click(screen.getByRole("button", { name: /What response time should I promise/ }));
    expect(await screen.findByText("Four business hours.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Open exact passage/ }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "This source is unavailable" })).toBeInTheDocument();
    expect(within(dialog).getByText(/No source title, identifier, or excerpt is available/)).toBeInTheDocument();
    expect(screen.queryByText("Four business hours.")).not.toBeInTheDocument();
    expect(screen.queryByText("Sales Playbook")).not.toBeInTheDocument();
    expect(screen.queryByText("v3.2")).not.toBeInTheDocument();
  });

  it("shows an insufficient-evidence response without a citation", async () => {
    const user = userEvent.setup();
    render(<App client={makeClient()} adapterMode="fixtures" />);
    await enterWorkspace(user);
    await user.click(screen.getByRole("button", { name: /On what date will bonuses be paid/ }));
    expect(await screen.findByRole("heading", { name: "Not enough evidence" })).toBeInTheDocument();
    expect(screen.getByText("I can’t determine that from sources available to this demo profile.")).toBeInTheDocument();
    expect(screen.queryByText("Bonus Schedule")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Citations" })).not.toBeInTheDocument();
  });

  it("supports keyboard profile selection and continues without pointer input", async () => {
    const user = userEvent.setup();
    render(<App client={makeClient()} adapterMode="fixtures" />);
    await screen.findByRole("button", { name: /Try the demo/ });
    const openDemo = screen.getByRole("button", { name: /Try the demo/ });
    openDemo.focus();
    await user.keyboard("{Enter}");
    const chooseIdentity = screen.getByRole("button", { name: /Choose a demo identity/ });
    chooseIdentity.focus();
    await user.keyboard("{Enter}");
    const lenaCard = screen.getByRole("button", { name: /Lena Park/ });
    lenaCard.focus();
    await user.keyboard(" ");
    expect(lenaCard).toHaveAttribute("aria-pressed", "true");
    const continueButton = screen.getByRole("button", { name: /Continue as/ });
    continueButton.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Ask a question" })).toBeInTheDocument();
  });

  it("does not silently replace a failed API sample request with development fixtures", async () => {
    const user = userEvent.setup();
    const client = makeClient({
      adapterMode: "api",
      getSamples: vi.fn(async () => { throw new ApiClientError("NETWORK_ERROR"); }),
    });
    render(<App client={client} adapterMode="api" />);
    await screen.findByRole("button", { name: /Try the demo/ });
    await user.click(screen.getByRole("button", { name: /Try the demo/ }));
    await user.click(screen.getByRole("button", { name: /Choose a demo identity/ }));
    await user.click(screen.getByRole("button", { name: /Lena Park/ }));
    await user.click(screen.getByRole("button", { name: /Continue as/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The service could not be reached");
    expect(screen.queryByRole("button", { name: /What response time should I promise/ })).not.toBeInTheDocument();
    expect(client.getPreparedAnswer).not.toHaveBeenCalled();
  });

  it("renders an accessible-source conflict with both permitted citations", async () => {
    const user = userEvent.setup();
    const conflicting = makeClient({
      getPreparedAnswer: vi.fn(async () => answer({
        status: "conflict",
        answerText: "The accessible sources disagree, so I can’t choose a supported value.",
        citations: [travelCitation, fieldCitation],
      })),
    });
    render(<App client={conflicting} adapterMode="fixtures" />);
    await enterWorkspace(user, "Theo Kim");
    await user.click(screen.getByRole("button", { name: /What is the 2027 travel meal allowance/ }));
    expect(await screen.findByRole("heading", { name: "The sources disagree" })).toBeInTheDocument();
    expect(screen.getByText("General Travel Policy")).toBeInTheDocument();
    expect(screen.getByText("Field Deployment Supplement")).toBeInTheDocument();
    expect(screen.queryByText(/choose \$95/)).not.toBeInTheDocument();
  });
});
