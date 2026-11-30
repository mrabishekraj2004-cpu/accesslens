import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AuthenticatedWorkspace } from "../src/authenticated-workspace";

const workspaceId = "8b88b3aa-fb85-42ee-8cb8-7807087cc831";
const adminId = "7e260222-d7f6-465e-a6c6-1e5b9a3ec111";

function jsonResponse(payload: unknown, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function workspaceSession(role: "admin" | "member") {
  return {
    authenticated: true,
    user: { user_id: adminId, email: "person@example.test", display_name: "A. Person" },
    workspaces: [
      { workspace_id: workspaceId, slug: "northstar", name: "Northstar Robotics", role },
    ],
  };
}

function mockFetch(role: "admin" | "member" | null, identityAvailable = true) {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.endsWith("/auth/config")) {
      return jsonResponse({
        identity_available: identityAvailable,
        identity_label: "Organization sign-in",
      });
    }
    if (url.endsWith("/auth/session")) {
      return jsonResponse(
        role ? workspaceSession(role) : { authenticated: false, user: null, workspaces: [] },
      );
    }
    if (url.includes("/documents")) {
      return jsonResponse({ documents: [], as_of: "2026-11-27", scope_notice: "current access" });
    }
    if (url.endsWith("/members")) return jsonResponse({ members: [] });
    if (url.endsWith("/grants")) return jsonResponse({ grants: [] });
    if (url.endsWith("/audit")) return jsonResponse({ events: [] });
    if (url.endsWith("/index-status")) {
      return jsonResponse({
        state: "ready",
        required_generation: 1,
        active_generation: 1,
        failure_code: null,
        last_attempt_at: null,
        last_success_at: "2026-11-27T10:00:00Z",
        updated_at: "2026-11-27T10:00:00Z",
      });
    }
    return jsonResponse({ error: { code: "UNEXPECTED_TEST_ROUTE" } }, 500);
  });
  return spy;
}

afterEach(() => vi.restoreAllMocks());

describe("authenticated workspace UI", () => {
  it("does not show password forms when there is no authenticated session", async () => {
    mockFetch(null);
    render(
      <AuthenticatedWorkspace
        onReturnToDemo={vi.fn()}
        theme="light"
        onToggleTheme={vi.fn()}
      />,
    );

    expect(await screen.findByRole("heading", { name: "Sign in to continue" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Continue with organization sign-in" })).toHaveAttribute(
      "href",
      "/api/v1/auth/login",
    );
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
  });

  it("does not offer a sign-in link when the API reports identity unavailable", async () => {
    mockFetch(null, false);
    render(
      <AuthenticatedWorkspace
        onReturnToDemo={vi.fn()}
        theme="light"
        onToggleTheme={vi.fn()}
      />,
    );

    expect(await screen.findByText("Organization sign-in is not configured on this server yet.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Continue with organization sign-in" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Organization sign-in unavailable" })).toBeDisabled();
  });

  it("shows server roles, keeps member tools separate, and exposes theme control", async () => {
    const user = userEvent.setup();
    const fetchSpy = mockFetch("member");
    const toggleTheme = vi.fn();
    render(
      <AuthenticatedWorkspace
        onReturnToDemo={vi.fn()}
        theme="light"
        onToggleTheme={toggleTheme}
      />,
    );

    expect(await screen.findByRole("heading", { name: "Ask a policy question" })).toBeInTheDocument();
    expect(screen.getByText("MEMBER")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "People & grants" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Audit log" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(toggleTheme).toHaveBeenCalledOnce();
    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringContaining(`/workspaces/${workspaceId}/documents`),
      expect.objectContaining({ credentials: "include", cache: "no-store" }),
    );
  });

  it("shows admin controls only when the session membership says admin", async () => {
    const user = userEvent.setup();
    mockFetch("admin");
    render(
      <AuthenticatedWorkspace
        onReturnToDemo={vi.fn()}
        theme="dark"
        onToggleTheme={vi.fn()}
      />,
    );

    expect(await screen.findByText("ADMIN")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "People & grants" }));
    expect(await screen.findByRole("heading", { name: "Workspace members" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create one-use invite" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Search index" }));
    expect(await screen.findByRole("heading", { name: "Search index readiness", level: 2 })).toBeInTheDocument();
    expect(screen.getByText("Ready", { exact: true })).toBeInTheDocument();
  });

  it("shows a failed generation and lets an admin retry it", async () => {
    const user = userEvent.setup();
    let indexState: "stale" | "failed" | "ready" = "stale";
    let attempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/auth/config")) {
        return jsonResponse({ identity_available: true, identity_label: "Organization sign-in" });
      }
      if (url.endsWith("/auth/session")) return jsonResponse(workspaceSession("admin"));
      if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "x".repeat(40) });
      if (url.includes("/documents")) {
        return indexState === "ready"
          ? jsonResponse({ documents: [], as_of: "2026-11-27", scope_notice: "current access" })
          : jsonResponse({ error: { code: "INDEX_NOT_READY" } }, 503);
      }
      if (url.endsWith("/members")) return jsonResponse({ members: [] });
      if (url.endsWith("/grants")) return jsonResponse({ grants: [] });
      if (url.endsWith("/audit")) return jsonResponse({ events: [] });
      if (url.endsWith("/index-status")) {
        return jsonResponse({
          state: indexState,
          required_generation: 2,
          active_generation: indexState === "ready" ? 2 : 1,
          failure_code: indexState === "failed" ? "refresh_failed" : null,
          last_attempt_at: indexState === "ready" ? "2026-11-27T10:00:00Z" : null,
          last_success_at: indexState === "ready" ? "2026-11-27T10:00:00Z" : null,
          updated_at: "2026-11-27T10:00:00Z",
        });
      }
      if (url.endsWith("/index/rebuild") && init?.method === "POST") {
        attempts += 1;
        if (attempts === 1) {
          indexState = "failed";
          return jsonResponse({ error: { code: "RETRIEVAL_UNAVAILABLE" } }, 503);
        }
        indexState = "ready";
        return jsonResponse({
          state: "ready",
          required_generation: 2,
          active_generation: 2,
          failure_code: null,
          last_attempt_at: "2026-11-27T10:00:00Z",
          last_success_at: "2026-11-27T10:00:00Z",
          updated_at: "2026-11-27T10:00:00Z",
        });
      }
      return jsonResponse({ error: { code: "UNEXPECTED_TEST_ROUTE" } }, 500);
    });
    render(
      <AuthenticatedWorkspace
        onReturnToDemo={vi.fn()}
        theme="light"
        onToggleTheme={vi.fn()}
      />,
    );

    expect(await screen.findByRole("heading", { name: "Ask a policy question" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Search index" }));
    expect(await screen.findByText("Stale", { exact: true })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Rebuild search index" }));
    expect(await screen.findByText("Refresh failed", { exact: true })).toBeInTheDocument();
    expect(screen.getByText("The last refresh did not complete. Answers remain paused; a retry is available.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Retry index rebuild" }));
    expect(await screen.findByText("Ready", { exact: true })).toBeInTheDocument();
    expect(attempts).toBe(2);
  });
});
