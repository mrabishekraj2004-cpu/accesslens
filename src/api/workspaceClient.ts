export interface IdentityConfig {
  identity_available: boolean;
  identity_label: string;
}

export interface WorkspaceMembership {
  workspace_id: string;
  slug: string;
  name: string;
  role: "admin" | "member";
}

export interface WorkspaceUser {
  user_id: string;
  email: string;
  display_name: string;
}

export interface AuthSession {
  authenticated: boolean;
  user: WorkspaceUser | null;
  workspaces: WorkspaceMembership[];
}

export interface WorkspaceDocument {
  document_id: string;
  policy_key: string;
  title: string;
  version_id: string;
  version_label: string;
  status: "draft" | "published" | "deleted";
  effective_start: string;
  effective_end: string | null;
  created_by: string;
  created_at: string;
  published_by: string | null;
  published_at: string | null;
}

export interface WorkspaceDocumentView {
  document_id: string;
  version_id: string;
  title: string;
  version_label: string;
  effective_start: string;
  effective_end: string | null;
  as_of: string;
  historical: boolean;
  content: string;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  display_name: string;
  role: "admin" | "member";
  joined_at: string;
}

export interface WorkspaceGrant {
  grant_id: string;
  version_id: string;
  user_id: string;
  email: string;
  version_label: string;
  title: string;
  created_by: string;
  created_at: string;
  revoked_by: string | null;
  revoked_at: string | null;
}

export interface WorkspaceAuditEvent {
  event_id: string;
  actor_email: string | null;
  event_type: string;
  target_id: string | null;
  details: Record<string, unknown>;
  occurred_at: string;
}

export interface WorkspaceIndexStatus {
  state: "ready" | "stale" | "failed";
  required_generation: number;
  active_generation: number;
  failure_code: "refresh_failed" | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  updated_at: string;
}

export interface WorkspaceCitation {
  citation_id: string;
  version_id: string;
  passage_id: string;
  start_offset: number;
  end_offset: number;
  content_hash: string;
  query_date_mode: "current" | "historical";
  as_of: string;
  title: string;
  version_label: string;
  effective_start: string;
  effective_end: string | null;
  excerpt: string;
}

export interface WorkspaceAnswer {
  request_id: string;
  status: "answer" | "insufficient_evidence" | "conflict";
  mode: "live_model" | "retrieval_only" | "retrieved_excerpt";
  as_of: string;
  corpus_generation: string;
  answer_text: string;
  claims: Array<{ text: string; citation_ids: string[] }>;
  citations: WorkspaceCitation[];
  provenance: {
    provider: string | null;
    model_id: string | null;
    prompt_revision: string | null;
    input_tokens: number | null;
    output_tokens: number | null;
  };
}

export interface WorkspaceCitationPreview {
  citation: WorkspaceCitation;
  access_checked_at: string;
}

export class WorkspaceApiError extends Error {
  constructor(readonly code: string, readonly status: number) {
    super(code);
    this.name = "WorkspaceApiError";
  }
}

export class WorkspaceApiClient {
  private csrfToken: string | null = null;

  constructor(private readonly baseUrl = import.meta.env.VITE_API_BASE_URL ?? "") {}

  identityConfig(): Promise<IdentityConfig> {
    return this.request("/auth/config");
  }

  session(): Promise<AuthSession> {
    return this.request("/auth/session");
  }

  signInUrl(): string {
    return `${this.baseUrl}/api/v1/auth/login`;
  }

  async signOut(): Promise<void> {
    await this.request("/auth/logout", { method: "POST", body: {} });
    this.csrfToken = null;
  }

  async joinWorkspace(inviteCode: string): Promise<{ workspace_id: string; message: string }> {
    return this.request("/workspaces/join", {
      method: "POST",
      body: { invite_code: inviteCode },
    });
  }

  documents(workspaceId: string, asOf?: string, signal?: AbortSignal): Promise<{ documents: WorkspaceDocument[]; as_of: string }> {
    const query = asOf ? `?as_of=${encodeURIComponent(asOf)}` : "";
    return this.request(`/workspaces/${workspaceId}/documents${query}`, signal ? { signal } : {});
  }

  viewDocument(workspaceId: string, versionId: string, asOf?: string, signal?: AbortSignal): Promise<WorkspaceDocumentView> {
    const query = asOf ? `?as_of=${encodeURIComponent(asOf)}` : "";
    return this.request(
      `/workspaces/${workspaceId}/documents/${versionId}/view${query}`,
      signal ? { signal } : {},
    );
  }

  members(workspaceId: string): Promise<{ members: WorkspaceMember[] }> {
    return this.request(`/workspaces/${workspaceId}/members`);
  }

  grants(workspaceId: string): Promise<{ grants: WorkspaceGrant[] }> {
    return this.request(`/workspaces/${workspaceId}/grants`);
  }

  audit(workspaceId: string): Promise<{ events: WorkspaceAuditEvent[] }> {
    return this.request(`/workspaces/${workspaceId}/audit`);
  }

  indexStatus(workspaceId: string): Promise<WorkspaceIndexStatus> {
    return this.request(`/workspaces/${workspaceId}/index-status`);
  }

  rebuildIndex(workspaceId: string): Promise<WorkspaceIndexStatus> {
    return this.request(`/workspaces/${workspaceId}/index/rebuild`, {
      method: "POST",
      body: {},
    });
  }

  createInvite(
    workspaceId: string,
    role: "admin" | "member",
    maxUses: number,
  ): Promise<{ invite_id: string; invite_code: string; role: string; expires_at: string; warning: string }> {
    return this.request(`/workspaces/${workspaceId}/invites`, {
      method: "POST",
      body: { role, max_uses: maxUses, expires_in_days: 7 },
    });
  }

  createDraft(
    workspaceId: string,
    draft: { policy_key: string; version_label: string; title: string; body: string; effective_start: string },
  ): Promise<{ document_id: string; version_id: string; status: "draft"; message: string }> {
    return this.request(`/workspaces/${workspaceId}/documents/drafts`, {
      method: "POST",
      body: draft,
    });
  }

  publish(
    workspaceId: string,
    versionId: string,
    grantToUserIds: string[],
  ): Promise<{ version_id: string; status: "published"; grant_count: number; message: string }> {
    return this.request(`/workspaces/${workspaceId}/documents/publish`, {
      method: "POST",
      body: { version_id: versionId, grant_to_user_ids: grantToUserIds },
    });
  }

  addGrant(workspaceId: string, versionId: string, userId: string): Promise<WorkspaceGrant> {
    return this.request(`/workspaces/${workspaceId}/grants`, {
      method: "POST",
      body: { version_id: versionId, user_id: userId },
    });
  }

  async revokeGrant(workspaceId: string, grantId: string): Promise<{ revoked: boolean; message: string }> {
    return this.request(`/workspaces/${workspaceId}/grants/${grantId}`, { method: "DELETE" });
  }

  ask(
    workspaceId: string,
    question: string,
    asOf?: string,
    signal?: AbortSignal,
  ): Promise<WorkspaceAnswer> {
    return this.request(`/workspaces/${workspaceId}/questions`, {
      method: "POST",
      body: { question, ...(asOf ? { as_of: asOf } : {}) },
      ...(signal ? { signal } : {}),
    });
  }

  preview(
    workspaceId: string,
    citation: WorkspaceCitation,
    signal?: AbortSignal,
  ): Promise<WorkspaceCitationPreview> {
    return this.request(`/workspaces/${workspaceId}/citations/preview`, {
      method: "POST",
      body: {
        citation_id: citation.citation_id,
        version_id: citation.version_id,
        passage_id: citation.passage_id,
        content_hash: citation.content_hash,
        as_of: citation.as_of,
      },
      ...(signal ? { signal } : {}),
    });
  }

  private async request<T>(
    path: string,
    options: { method?: "GET" | "POST" | "DELETE"; body?: unknown; signal?: AbortSignal } = {},
  ): Promise<T> {
    const method = options.method ?? "GET";
    const headers = new Headers({ Accept: "application/json" });
    if (options.body !== undefined) headers.set("Content-Type", "application/json");
    if (method !== "GET") headers.set("X-CSRF-Token", await this.getCsrfToken());
    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}/api/v1${path}`, {
        method,
        headers,
        ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
        ...(options.signal ? { signal: options.signal } : {}),
        credentials: "include",
        cache: "no-store",
      });
    } catch {
      throw new WorkspaceApiError("NETWORK_ERROR", 0);
    }
    const payload: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const code = isRecord(payload) && isRecord(payload.error) && typeof payload.error.code === "string"
        ? payload.error.code
        : "WORKSPACE_UNAVAILABLE";
      throw new WorkspaceApiError(code, response.status);
    }
    return payload as T;
  }

  private async getCsrfToken(): Promise<string> {
    if (this.csrfToken) return this.csrfToken;
    const response = await fetch(`${this.baseUrl}/api/v1/auth/csrf`, {
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
    if (!response.ok) throw new WorkspaceApiError("CSRF_UNAVAILABLE", response.status);
    const payload: unknown = await response.json().catch(() => null);
    if (!isRecord(payload) || typeof payload.csrf_token !== "string" || payload.csrf_token.length < 32) {
      throw new WorkspaceApiError("CSRF_UNAVAILABLE", 502);
    }
    this.csrfToken = payload.csrf_token;
    return this.csrfToken;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
