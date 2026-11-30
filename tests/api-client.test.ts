import { afterEach, describe, expect, it, vi } from "vitest";
import { HttpAccessLensClient } from "../src/api/client";

function response(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    json: async () => body,
  } as Response;
}

function createFetchMock(body: unknown, status = 200) {
  return vi.fn(
    async (_input: RequestInfo | URL, _init?: RequestInit): Promise<Response> =>
      response(body, status),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("HTTP API client document contracts", () => {
  it("maps the API source mode and labels fixture data explicitly", async () => {
    const fetchMock = createFetchMock({
      live_answers_available: false,
      identity_mode: "public_demo_selector",
      data_mode: "development_fixtures",
    });
    vi.stubGlobal("fetch", fetchMock);

    const capabilities = await new HttpAccessLensClient().getCapabilities();

    expect(capabilities).toEqual({
      liveAnswersAvailable: false,
      identityMode: "public_demo_selector",
      dataMode: "development_fixtures",
    });
  });

  it("maps permitted document summaries and sends the selected demo profile", async () => {
    const fetchMock = createFetchMock({
      as_of: "2027-02-01",
      documents: [{
        document_id: "DOC-SALES",
        version_id: "8f9148b1-8a59-40b5-9ca8-8f4a22f2e3df",
        title: "Sales Playbook",
        version_label: "v3.2",
        effective_start: "2026-06-01",
        effective_end: null,
      }],
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await new HttpAccessLensClient().listDocuments("LENA");

    expect(result.asOf).toBe("2027-02-01");
    expect(result.documents[0]).toMatchObject({
      documentId: "DOC-SALES",
      title: "Sales Playbook",
      versionLabel: "v3.2",
      effectiveEnd: null,
    });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/documents");
    expect(new Headers(init?.headers).get("X-Demo-Profile")).toBe("LENA");
    expect(init?.cache).toBe("no-store");
    expect(init?.credentials).toBe("omit");
  });

  it("requests an exact read-only document version and maps its full content", async () => {
    const fetchMock = createFetchMock({
      document_id: "DOC-SALES",
      version_id: "8f9148b1-8a59-40b5-9ca8-8f4a22f2e3df",
      title: "Sales Playbook",
      version_label: "v3.2",
      effective_start: "2026-06-01",
      effective_end: null,
      as_of: "2027-02-01",
      historical: false,
      content: "For a priority support request, provide an initial response within four business hours.",
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = await new HttpAccessLensClient().viewDocument("LENA", {
      versionId: "8f9148b1-8a59-40b5-9ca8-8f4a22f2e3df",
      asOf: "2027-02-01",
    });

    expect(view.versionLabel).toBe("v3.2");
    expect(view.historical).toBe(false);
    expect(view.content).toContain("four business hours");
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/documents/view");
    expect(JSON.parse(String(init?.body))).toEqual({
      version_id: "8f9148b1-8a59-40b5-9ca8-8f4a22f2e3df",
      as_of: "2027-02-01",
    });
    expect(new Headers(init?.headers).get("X-Demo-Profile")).toBe("LENA");
  });

  it("keeps inaccessible document errors generic and does not use fixtures", async () => {
    const fetchMock = createFetchMock({
      error: { code: "SOURCE_UNAVAILABLE" },
    }, 404);
    vi.stubGlobal("fetch", fetchMock);

    await expect(new HttpAccessLensClient().viewDocument("LENA", {
      versionId: "another-profile-version",
      asOf: "2027-02-01",
    })).rejects.toMatchObject({ code: "SOURCE_UNAVAILABLE" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
