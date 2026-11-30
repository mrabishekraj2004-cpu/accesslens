import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { isAbortError } from "./api/errors";
import { SAFE_MESSAGES, toSafeErrorState } from "./copy";
import type { AccessLensClient, AccessibleDocument, AppErrorState, DemoProfile, DocumentView } from "./types";

export type AppRoute =
  | "home"
  | "login"
  | "register"
  | "dashboard"
  | "profile"
  | "workspace"
  | "documents"
  | "evaluations"
  | "team"
  | "activity"
  | "settings"
  | "methodology";

export type ProductRoute = Exclude<AppRoute, "home" | "login" | "register">;
export type ThemeMode = "light" | "dark";
export type ThemePreference = ThemeMode | "system";

function AccessLensWordmark() {
  return (
    <span className="brand-wordmark" aria-hidden="true">
      <span className="brand-wordmark__access">access</span><span className="brand-wordmark__lens">lens</span>
    </span>
  );
}

function NavigationIcon({ name }: { name: string }) {
  const common = { viewBox: "0 0 24 24", width: 17, height: 17, fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true as const };
  switch (name) {
    case "overview": return <svg {...common}><rect x="3.5" y="3.5" width="7" height="7" rx="1" /><rect x="13.5" y="3.5" width="7" height="7" rx="1" /><rect x="3.5" y="13.5" width="7" height="7" rx="1" /><rect x="13.5" y="13.5" width="7" height="7" rx="1" /></svg>;
    case "question": return <svg {...common}><circle cx="10.8" cy="10.8" r="6.5" /><path d="m16 16 4.5 4.5M9.3 9.1a1.8 1.8 0 1 1 3.2 1.1c-.9 1.1-1.7 1.2-1.7 2.5M10.8 15.2h.01" /></svg>;
    case "documents": return <svg {...common}><path d="M7 3.5h7l4 4v13H7zM14 3.5v4h4M9.5 12h6M9.5 15.5h6" /></svg>;
    case "evaluation": return <svg {...common}><path d="M4 19.5h16M6.5 16V11M12 16V5M17.5 16v-7" /></svg>;
    case "activity": return <svg {...common}><path d="M3.5 12h4l2.2-5.5 4.5 11 2.2-5.5h4.1" /></svg>;
    case "people": return <svg {...common}><circle cx="9" cy="8" r="3" /><path d="M3.5 19c.4-3 2.4-4.5 5.5-4.5s5.1 1.5 5.5 4.5M16 5.5a3 3 0 0 1 0 5.9m1.5 3.4c1.8.6 2.8 2 3 4.2" /></svg>;
    case "settings": return <svg {...common}><circle cx="12" cy="12" r="3" /><path d="m19.4 13.5 1.1.8-1.3 2.2-1.3-.5a7.7 7.7 0 0 1-1.5.9l-.2 1.4h-2.6l-.3-1.4a7.7 7.7 0 0 1-1.5-.9l-1.3.5-1.3-2.2 1.1-.8a6.8 6.8 0 0 1 0-1.8l-1.1-.8 1.3-2.2 1.3.5a7.7 7.7 0 0 1 1.5-.9l.3-1.4h2.6l.2 1.4a7.7 7.7 0 0 1 1.5.9l1.3-.5 1.3 2.2-1.1.8a6.8 6.8 0 0 1 0 1.8Z" transform="translate(-1.5 -1.5) scale(1.12)" /></svg>;
    default: return <svg {...common}><circle cx="12" cy="12" r="8" /><path d="M12 8v8M8 12h8" /></svg>;
  }
}

const FIXED_AS_OF = "2027-02-01";

function ThemeGlyph({ mode }: { mode: ThemeMode }) {
  return mode === "dark" ? (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" aria-hidden="true">
      <path d="M20.2 15.2A8.3 8.3 0 0 1 8.8 3.8 8.8 8.8 0 1 0 20.2 15.2Z" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ) : (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="none" aria-hidden="true">
      <circle cx="12" cy="12" r="3.7" stroke="currentColor" strokeWidth="1.7" />
      <path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2.5 12h2m15 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
    </svg>
  );
}

export function ThemeToggle({ mode, onToggle }: { mode: ThemeMode; onToggle: () => void }) {
  const nextMode = mode === "dark" ? "light" : "dark";
  return (
    <button className="theme-toggle" type="button" onClick={onToggle} aria-label={`Switch to ${nextMode} theme`} aria-pressed={mode === "dark"} title={`Switch to ${nextMode} theme`}>
      <ThemeGlyph mode={mode} /><span>{mode === "dark" ? "Dark" : "Light"}</span>
    </button>
  );
}

export function PublicHeader({
  theme,
  onToggleTheme,
  onHome,
  onMethodology,
  onSignIn,
  onRegister,
}: {
  theme: ThemeMode;
  onToggleTheme: () => void;
  onHome: () => void;
  onMethodology: () => void;
  onSignIn: () => void;
  onRegister: () => void;
}) {
  return (
    <header className="public-header">
      <div className="public-header__inner">
        <button className="brand" type="button" onClick={onHome} aria-label="AccessLens home">
          <AccessLensWordmark />
        </button>
        <nav className="public-nav" aria-label="Public navigation">
          <button className="public-nav__link" type="button" onClick={onMethodology}>How it works</button>
          <ThemeToggle mode={theme} onToggle={onToggleTheme} />
          <button className="public-nav__link public-nav__signin" type="button" onClick={onSignIn}>Sign in</button>
          <button className="button public-nav__cta" type="button" onClick={onRegister}>Get started</button>
        </nav>
      </div>
    </header>
  );
}

export function PublicFooter({ onMethodology, onSignIn }: { onMethodology: () => void; onSignIn: () => void }) {
  return (
    <footer className="public-footer">
      <span>AccessLens · Northstar Robotics demo</span>
      <div><button type="button" onClick={onMethodology}>How it works</button><button type="button" onClick={onSignIn}>Sign in</button></div>
    </footer>
  );
}

export function AuthPage({
  mode,
  onOpenPreview,
  onOpenWorkspaceWalkthrough = () => {},
  onSwitchMode,
}: {
  mode: "login" | "register";
  onOpenPreview: () => void;
  onOpenWorkspaceWalkthrough?: () => void;
  onSwitchMode: (mode: "login" | "register") => void;
}) {
  const [notice, setNotice] = useState("");
  const register = mode === "register";
  const [identityAvailable, setIdentityAvailable] = useState<boolean | null>(null);

  useEffect(() => {
    let active = true;
    const baseUrl = import.meta.env.VITE_API_BASE_URL ?? "";
    void fetch(`${baseUrl}/api/v1/auth/config`, { cache: "no-store" })
      .then((response) => response.ok ? response.json() : null)
      .then((payload: unknown) => {
        if (active) setIdentityAvailable(
          typeof payload === "object" && payload !== null &&
          "identity_available" in payload && payload.identity_available === true,
        );
      })
      .catch(() => { if (active) setIdentityAvailable(false); });
    const callbackError = new URLSearchParams(window.location.search).get("workspaceAuth");
    if (callbackError === "sign-in") setNotice("Sign-in did not complete. Please try again.");
    return () => { active = false; };
  }, [mode]);

  const signInUrl = `${import.meta.env.VITE_API_BASE_URL ?? ""}/api/v1/auth/login`;

  return (
    <main className="auth-page" id="main">
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-card__intro">
          <p className="eyebrow">AccessLens · account screens</p>
          <h1 id="auth-title">{register ? "Join a workspace" : "Sign in"}</h1>
          <p>{register
            ? "Use your organization account, then join with an invite from a workspace admin. Your AccessLens identity is created at first sign-in."
            : "Sign in through your configured organization identity provider. Your workspace role comes from the server-side membership record."}</p>
        </div>
        <div className="notice auth-preview-notice" role="note">
          <span className="notice-icon" aria-hidden="true">i</span>
          <p><strong>Separate from the public demo.</strong> This sign-in uses a server-configured organization provider. The fictional profile selector remains public and is not an account.</p>
        </div>
        <div className="auth-form">
          <p className="workspace-auth__small">No AccessLens password is collected here. Authentication happens at the configured identity provider.</p>
          {identityAvailable === null ? <p role="status">Checking sign-in availability…</p> : identityAvailable
            ? <a className="button auth-submit" href={signInUrl}>{register ? "Continue to organization sign-in" : "Continue with organization sign-in"}</a>
            : <div className="inline-error" role="status"><strong>Sign-in is unavailable</strong><span>The API has no configured OIDC provider or workspace database. Set the server-side OIDC and PostgreSQL configuration to enable this separate workspace.</span></div>}
        </div>
        {notice && <p className="auth-notice" role="status" aria-live="polite">{notice}</p>}
        <div className="auth-divider"><span>or</span></div>
        <button className="button button--secondary auth-preview-button" type="button" onClick={onOpenPreview}>Explore the public demo</button>
        <button className="auth-tour-button" type="button" onClick={onOpenWorkspaceWalkthrough}>Preview policy publishing and revocation <span>Simulation only</span></button>
        <p className="auth-switch">{register ? "Already have an account?" : "New to AccessLens?"} <button type="button" onClick={() => onSwitchMode(register ? "login" : "register")}>{register ? "Sign in" : "Create a workspace"}</button></p>
      </section>
      <aside className="auth-side" aria-label="AccessLens product overview">
        <div className="auth-side__mark" aria-hidden="true"><span>AL</span><i /><i /><i /></div>
        <p className="eyebrow">Northstar Robotics · sample workspace</p>
        <h2>Check the policy behind each answer.</h2>
        <p>Try the same policy question as different fictional colleagues. Compare the answers and open the cited version.</p>
        <div className="auth-side__meta"><span>Fictional Northstar Robotics data</span><span>Evaluation date · {FIXED_AS_OF}</span></div>
      </aside>
    </main>
  );
}

export function AppShell({
  route,
  selectedProfile,
  adapterMode,
  dataMode,
  theme,
  onToggleTheme,
  onNavigate,
  onEndPreview,
  children,
}: {
  route: ProductRoute;
  selectedProfile: DemoProfile | null;
  adapterMode: "api" | "fixtures";
  dataMode: "unavailable" | "development_fixtures" | "postgresql";
  theme: ThemeMode;
  onToggleTheme: () => void;
  onNavigate: (route: ProductRoute) => void;
  onEndPreview: () => void;
  children: ReactNode;
}) {
  const navGroups: { label: string; items: { route: ProductRoute; label: string; icon: string }[] }[] = [
    { label: "Workspace", items: [
      { route: "dashboard", label: "Overview", icon: "overview" },
      { route: "workspace", label: "Questions", icon: "question" },
      { route: "documents", label: "Documents", icon: "documents" },
    ] },
    { label: "Review", items: [
      { route: "evaluations", label: "Evaluation", icon: "evaluation" },
      { route: "activity", label: "Activity", icon: "activity" },
      { route: "team", label: "Demo profiles", icon: "people" },
    ] },
    { label: "Account", items: [
      { route: "settings", label: "Settings", icon: "settings" },
      { route: "methodology", label: "Method & limits", icon: "method" },
    ] },
  ];
  const activeRoute: ProductRoute = route === "profile" ? "team" : route;

  return (
    <div className="saas-shell">
      <aside className="app-sidebar">
        <button className="brand app-brand" type="button" onClick={() => onNavigate("dashboard")} aria-label="AccessLens overview">
          <AccessLensWordmark />
        </button>
        <div className="workspace-switcher">
          <span className="workspace-switcher__icon" aria-hidden="true">N</span>
          <span><strong>Northstar Robotics</strong><small>Sample workspace</small></span>
          <span className="workspace-switcher__chevron" aria-hidden="true">⌄</span>
        </div>
        <nav className="app-navigation" aria-label="Workspace navigation">
          {navGroups.map((group) => (
            <div className="app-nav-group" key={group.label}>
              <p>{group.label}</p>
              {group.items.map((item) => (
                <button
                  className={activeRoute === item.route ? "app-nav-link is-active" : "app-nav-link"}
                  type="button"
                  aria-current={activeRoute === item.route ? "page" : undefined}
                  onClick={() => onNavigate(item.route)}
                  key={item.route}
                >
                  <span className="app-nav-link__icon"><NavigationIcon name={item.icon} /></span><span>{item.label}</span>
                  {item.route === "activity" && <span className="nav-preview-tag">Preview</span>}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-footer">
          <div className="sidebar-boundary"><span className="sidebar-boundary__rule" aria-hidden="true" /><span><strong>Demo mode</strong><small>Fictional data only</small></span></div>
          <button className="sidebar-exit" type="button" onClick={onEndPreview}>Exit demo</button>
        </div>
      </aside>
      <div className="app-main-column">
        <header className="app-topbar">
          <div className="topbar-context"><span className="topbar-path">Northstar Robotics</span><span aria-hidden="true">/</span><span>{routeLabel(route)}</span></div>
          <div className="topbar-actions">
            <ThemeToggle mode={theme} onToggle={onToggleTheme} />
            <span className="preview-session-pill">DEMO MODE</span>
            <button className="topbar-persona" type="button" onClick={() => onNavigate("profile")} title="Select a fictional demo identity">
              <span className="avatar">{selectedProfile ? initials(selectedProfile.name) : "?"}</span>
              <span><strong>{selectedProfile?.name ?? "Choose identity"}</strong><small>{selectedProfile?.role ?? "Fictional demo persona"}</small></span>
              <span className="topbar-caret" aria-hidden="true">⌄</span>
            </button>
          </div>
        </header>
        <div className="preview-callout" role="note"><strong>{adapterMode === "fixtures" ? "DEVELOPMENT FIXTURES · NO BACKEND" : dataMode === "development_fixtures" ? "API DEVELOPMENT FIXTURES · IN-MEMORY · NOT POSTGRESQL" : dataMode === "postgresql" ? "POSTGRESQL API · SERVER-CHECKED DEMO" : "API UNAVAILABLE"}</strong><span> Profiles are fictional examples, not sign-ins. No real company documents are here.</span></div>
        <main className="app-content" id="main">{children}</main>
      </div>
    </div>
  );
}

export function DashboardPage({
  profiles,
  selectedProfile,
  onNavigate,
}: {
  profiles: readonly DemoProfile[];
  selectedProfile: DemoProfile | null;
  onNavigate: (route: ProductRoute) => void;
}) {
  return (
    <section className="saas-page" aria-labelledby="dashboard-title">
      <div className="saas-page-heading">
        <div><p className="eyebrow">Northstar Robotics · overview</p><h1 id="dashboard-title">A different view for each colleague.</h1><p>Ask one policy question from two demo profiles, then open the version cited in each answer.</p></div>
        <button className="button" type="button" onClick={() => onNavigate(selectedProfile ? "workspace" : "profile")}>{selectedProfile ? "Ask a question" : "Choose a demo identity"}</button>
      </div>
      <div className="dashboard-stats" aria-label="Preview workspace facts">
        <article><span className="stat-label">Demo identities</span><strong>{profiles.length}</strong><small>Fictional personas</small></article>
        <article><span className="stat-label">Answer mode</span><strong className="stat-copy">Prepared</strong><small>No live model calls</small></article>
        <article><span className="stat-label">Synthetic date</span><strong className="stat-copy">{FIXED_AS_OF}</strong><small>Fixed evaluation date</small></article>
      </div>
      {selectedProfile ? (
        <div className="selected-identity-banner"><span className="avatar">{initials(selectedProfile.name)}</span><div><span className="eyebrow">Current demo identity</span><strong>{selectedProfile.name} · {selectedProfile.role}</strong><p>{selectedProfile.summary}</p></div><button className="button button--secondary" type="button" onClick={() => onNavigate("profile")}>Switch identity</button></div>
      ) : (
        <div className="notice dashboard-identity-notice"><span className="notice-icon" aria-hidden="true">i</span><p><strong>Start by choosing a fictional identity.</strong> The selection is only a demo scenario; it does not sign you in or authorize access to real documents.</p></div>
      )}
      <div className="dashboard-grid">
        <article className="dashboard-feature dashboard-feature--primary">
          <div className="feature-topline"><span className="feature-symbol">⌕</span><span className="prepared-label">NO MODEL CALL</span></div>
          <p className="eyebrow">Questions</p><h2>Start with a sample question.</h2><p>Open the answer, then read the cited version and passage.</p><button className="text-link" type="button" onClick={() => onNavigate(selectedProfile ? "workspace" : "profile")}>Go to questions</button>
        </article>
        <article className="dashboard-feature">
          <div className="feature-topline"><span className="feature-symbol feature-symbol--gold">▤</span><span className="feature-count">READ ONLY</span></div>
          <p className="eyebrow">Documents</p><h2>Read the versions in this demo.</h2><p>The list changes with the selected profile. Each document opens read-only.</p><button className="text-link" type="button" onClick={() => onNavigate("documents")}>Open documents</button>
        </article>
        <article className="dashboard-feature">
          <div className="feature-topline"><span className="feature-symbol feature-symbol--blue">◎</span><span className="feature-count">NOT MEASURED</span></div>
          <p className="eyebrow">Evaluation</p><h2>See what still needs measuring.</h2><p>The targets are proposals. This preview has no evaluation results.</p><button className="text-link" type="button" onClick={() => onNavigate("evaluations")}>View the measures</button>
        </article>
      </div>
      <div className="dashboard-lower-grid">
        <section className="dashboard-panel"><div className="section-heading"><div><p className="eyebrow">Recent activity</p><h2>No events in this preview</h2></div><button className="text-link" type="button" onClick={() => onNavigate("activity")}>View activity</button></div><p>This version does not record account history or audit events.</p></section>
        <section className="dashboard-panel dashboard-panel--tint"><p className="eyebrow">Permission boundary</p><h2>Persona selection is a simulation.</h2><p>Real access control belongs on the server and in the database. This preview uses fictional fixtures and does not protect sensitive content.</p><button className="text-link" type="button" onClick={() => onNavigate("methodology")}>Read the methodology</button></section>
      </div>
    </section>
  );
}

export function DocumentsPage({ client, profile, onChooseProfile }: { client: AccessLensClient; profile: DemoProfile | null; onChooseProfile: () => void }) {
  const [documents, setDocuments] = useState<readonly AccessibleDocument[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<AppErrorState | null>(null);
  const [activeDocument, setActiveDocument] = useState<DocumentView | null>(null);
  const [openingId, setOpeningId] = useState<string | null>(null);
  const openControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!profile) { setDocuments([]); setActiveDocument(null); return; }
    const controller = new AbortController();
    let current = true;
    setLoading(true);
    setError(null);
    setDocuments([]);
    setActiveDocument(null);
    void client.listDocuments(profile.id, controller.signal).then((response) => {
      if (current) setDocuments(response.documents);
    }).catch((reason: unknown) => {
      if (!current || isAbortError(reason)) return;
      setError(toSafeErrorState(reason) ?? "networkUnavailable");
    }).finally(() => { if (current) setLoading(false); });
    return () => {
      current = false;
      controller.abort();
      openControllerRef.current?.abort();
      openControllerRef.current = null;
    };
  }, [client, profile]);

  async function openDocument(document: AccessibleDocument) {
    if (!profile) return;
    openControllerRef.current?.abort();
    const controller = new AbortController();
    openControllerRef.current = controller;
    const targetId = document.versionId;
    setOpeningId(targetId);
    setError(null);
    setActiveDocument(null);
    try {
      const view = await client.viewDocument(profile.id, { versionId: targetId, asOf: FIXED_AS_OF }, controller.signal);
      if (openControllerRef.current !== controller) return;
      setActiveDocument(view);
    } catch (reason) {
      if (isAbortError(reason)) return;
      if (openControllerRef.current !== controller) return;
      setError(toSafeErrorState(reason) ?? "sourceUnavailable");
    } finally {
      if (openControllerRef.current === controller) {
        openControllerRef.current = null;
        setOpeningId(null);
      }
    }
  }

  return (
    <section className="saas-page" aria-labelledby="documents-title">
      <div className="saas-page-heading"><div><p className="eyebrow">Northstar Robotics · source files</p><h1 id="documents-title">Documents</h1><p>The list follows the selected demo profile. Open a version to read it in place.</p></div><span className="identity-badge">SAMPLE DOCUMENTS · {FIXED_AS_OF}</span></div>
      {!profile ? <section className="empty-state-card"><span className="empty-mark">i</span><div><h2>Choose a demo identity first</h2><p>Document lists are tied to a fictional profile. This selection does not authenticate a visitor.</p><button className="button button--secondary button--small" type="button" onClick={onChooseProfile}>Choose identity</button></div></section> : (
        <div className="library-layout">
          <section className="library-panel" aria-label="Accessible demo documents">
            <div className="library-panel__heading"><div><p className="eyebrow">Visible to {profile.name}</p><h2>Available versions</h2></div><span className="document-count">{loading ? "Loading" : documents.length}</span></div>
            {loading && <p className="inline-status" role="status">Loading documents for this demo identity…</p>}
            {error && <div className="inline-error" role="alert"><strong>{SAFE_MESSAGES[error].title}</strong><span>{SAFE_MESSAGES[error].body}</span><p className="small-print">No inaccessible document title or excerpt is shown.</p></div>}
            {!loading && !error && documents.length === 0 && <p className="empty-note">No accessible documents are available for this profile in the current preview.</p>}
            <div className="document-list">
              {documents.map((document) => (
                <article className="document-row" key={document.versionId}>
                  <span className="document-file-icon" aria-hidden="true">▤</span>
                  <div className="document-row__body"><h3>{document.title}</h3><p>{document.versionLabel} <span>·</span> Effective {document.effectiveStart}</p></div>
                  <button className="button button--secondary button--small" type="button" onClick={() => void openDocument(document)} disabled={openingId !== null}>{openingId === document.versionId ? "Opening…" : "Open version"}</button>
                </article>
              ))}
            </div>
          </section>
          <section className="document-view-panel" aria-live="polite" aria-label="Read-only version preview">
            {activeDocument ? (
              <>
                <div className="document-view-toolbar"><span className="live-label">EXACT VERSION · READ ONLY</span><button className="icon-button" type="button" aria-label="Close document preview" onClick={() => setActiveDocument(null)}>×</button></div>
                <p className="eyebrow">{activeDocument.versionLabel} · Effective {activeDocument.effectiveStart}</p>
                <h2>{activeDocument.title}</h2>
                <p className="document-view-asof">{activeDocument.historical ? `Historical view as of ${activeDocument.asOf}` : `Current on ${FIXED_AS_OF}`}</p>
                <div className="document-prose">{activeDocument.content.split(/\n\s*\n/).map((paragraph, index) => <p key={`${index}-${paragraph.slice(0, 18)}`}>{paragraph}</p>)}</div>
                <p className="small-print">This document view is read-only. Current access and version status must be rechecked by the server on every request.</p>
              </>
            ) : openingId ? <p className="inline-status" role="status">Rechecking access and opening the exact version…</p> : (
              <div className="document-placeholder"><span className="document-placeholder__icon">▤</span><h2>Select a document version</h2><p>Its read-only contents will appear here only after the selected demo profile can open it.</p></div>
            )}
          </section>
        </div>
      )}
    </section>
  );
}

export function EvaluationPage({ onNavigate }: { onNavigate: (route: ProductRoute) => void }) {
  return (
    <section className="saas-page" aria-labelledby="evaluation-title">
      <div className="saas-page-heading"><div><p className="eyebrow">Evaluation plan</p><h1 id="evaluation-title">What we need to measure</h1><p>These checks cover access, source accuracy, supported answers, abstention, speed, and cost.</p></div><span className="state-label state-label--warning">NO RESULTS YET</span></div>
      <div className="evaluation-status-card"><div className="evaluation-status-icon">—</div><div><span className="eyebrow">Current status</span><h2>No run has been recorded</h2><p>The figures below are proposed targets, not results. No quality, security, retrieval, latency, or cost measurement is available here.</p></div></div>
      <div className="evaluation-grid">
        {[
          ["Access leakage", "Count restricted passages returned, cited, rendered, or logged. Proposed target: zero."],
          ["Citation accuracy", "Compare each returned citation to the exact labeled version and passage."],
          ["Retrieval recall", "Measure allowed-evidence recall against a labeled exact-search comparison."],
          ["Answer support", "Check every answer claim against the permitted cited evidence."],
          ["Abstention", "Measure responses on unsupported and inaccessible-only cases."],
          ["Latency & cost", "Record request p95 and provider cost per successful live answer when enabled."],
        ].map(([name, detail]) => <article key={name}><span className="evaluation-check" aria-hidden="true">—</span><h3>{name}</h3><p>{detail}</p><span className="not-measured">NOT MEASURED</span></article>)}
      </div>
      <div className="notice"><span className="notice-icon" aria-hidden="true">i</span><p><strong>Evaluation runs are not available here.</strong> This preview has no administrative connection.</p></div>
      <button className="text-link" type="button" onClick={() => onNavigate("methodology")}>Read the evaluation method</button>
    </section>
  );
}

export function TeamPage({ profiles, selectedProfile, onSelect }: { profiles: readonly DemoProfile[]; selectedProfile: DemoProfile | null; onSelect: (profile: DemoProfile) => void }) {
  return (
    <section className="saas-page" aria-labelledby="team-title">
      <div className="saas-page-heading"><div><p className="eyebrow">Northstar Robotics · people</p><h1 id="team-title">Demo profiles</h1><p>These fictional colleagues can see different documents. They are examples, not accounts or signed-in users.</p></div><span className="identity-badge">SIMULATED ACCESS</span></div>
      <div className="notice"><span className="notice-icon" aria-hidden="true">i</span><p><strong>Access controls are not connected.</strong> This preview cannot invite people or change document permissions.</p></div>
      <div className="team-grid">
        {profiles.map((profile) => <article className={selectedProfile?.id === profile.id ? "team-person is-selected" : "team-person"} key={profile.id}>
          <div className="team-person__top"><span className={`avatar avatar--${profile.id.toLowerCase()}`}>{initials(profile.name)}</span>{selectedProfile?.id === profile.id && <span className="current-tag">CURRENT DEMO IDENTITY</span>}</div>
          <h2>{profile.name}</h2><span className="profile-role">{profile.role}</span><p>{profile.summary}</p>
          <button className="button button--secondary button--small" type="button" onClick={() => onSelect(profile)}>{selectedProfile?.id === profile.id ? "Selected" : "Explore as this persona"}</button>
        </article>)}
        <article className="team-invite-card"><span className="feature-symbol">＋</span><h2>Invites are disabled</h2><p>This preview does not create accounts or send invitations. Add real identity and group management only behind a verified authentication system.</p><span className="not-measured">ADMIN API NOT CONNECTED</span></article>
      </div>
    </section>
  );
}

export function ActivityPage() {
  return (
    <section className="saas-page" aria-labelledby="activity-title">
      <div className="saas-page-heading"><div><p className="eyebrow">History</p><h1 id="activity-title">Activity</h1><p>Account and document events are not connected in this preview.</p></div><span className="state-label state-label--warning">PREVIEW ONLY</span></div>
      <div className="empty-state-card empty-state-card--large"><span className="empty-mark">—</span><div><h2>No activity to show</h2><p>This preview does not create account history or an audit trail.</p><p className="small-print">In a live service, private question text and inaccessible documents must stay out of logs.</p></div></div>
    </section>
  );
}

type SettingsTab = "profile" | "workspace" | "appearance" | "notifications" | "security" | "plan";

export function SettingsPage({
  themePreference,
  onThemePreferenceChange,
}: {
  themePreference: ThemePreference;
  onThemePreferenceChange: (preference: ThemePreference) => void;
}) {
  const [tab, setTab] = useState<SettingsTab>("profile");
  const [saved, setSaved] = useState(false);
  const [digestEnabled, setDigestEnabled] = useState(true);
  const tabs: { id: SettingsTab; label: string }[] = [
    { id: "profile", label: "My profile" },
    { id: "workspace", label: "Workspace" },
    { id: "appearance", label: "Appearance" },
    { id: "notifications", label: "Notifications" },
    { id: "security", label: "Security" },
    { id: "plan", label: "Plan & billing" },
  ];

  function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaved(true);
  }

  return (
    <section className="saas-page" aria-labelledby="settings-title">
      <div className="saas-page-heading"><div><p className="eyebrow">Preferences</p><h1 id="settings-title">Settings</h1><p>Manage the preview profile and workspace presentation. Changes stay in this page session and are not saved to a service.</p></div></div>
      <div className="settings-layout">
        <nav className="settings-tabs" aria-label="Settings sections">
          {tabs.map((item) => <button key={item.id} type="button" className={tab === item.id ? "settings-tab is-active" : "settings-tab"} aria-current={tab === item.id ? "page" : undefined} onClick={() => { setTab(item.id); setSaved(false); }}>{item.label}</button>)}
        </nav>
        <div className="settings-content">
          <div className="settings-content__heading"><div><p className="eyebrow">{tabs.find((item) => item.id === tab)?.label}</p><h2>{settingsHeading(tab)}</h2></div><span className="not-measured">LOCAL PREVIEW ONLY</span></div>
          {saved && <p className="settings-saved" role="status">Preview updated for this page session. Reloading resets these values; no backend was called.</p>}
          {tab === "profile" && <form className="settings-form" onSubmit={handleSave}>
            <label>Display name<input defaultValue="Demo operator" autoComplete="off" /></label>
            <label>Email address<input type="email" defaultValue="operator@example.test" autoComplete="off" /></label>
            <label>Role<input defaultValue="Workspace owner (simulated)" readOnly /></label>
            <div className="settings-form__actions"><button className="button" type="submit">Save preview profile</button></div>
          </form>}
          {tab === "workspace" && <form className="settings-form" onSubmit={handleSave}>
            <label>Workspace name<input defaultValue="Northstar Robotics" autoComplete="off" /></label>
            <label>Dataset<input defaultValue="Fictional company documents" readOnly /></label>
            <label>Evaluation date<input defaultValue={FIXED_AS_OF} readOnly /></label>
            <div className="settings-form__actions"><button className="button" type="submit">Save preview workspace</button></div>
          </form>}
          {tab === "notifications" && <form className="settings-form" onSubmit={handleSave}>
            <label className="settings-toggle"><span><strong>Weekly workspace summary</strong><small>Show a local preview of how digest preferences would appear.</small></span><input type="checkbox" checked={digestEnabled} onChange={(event) => { setDigestEnabled(event.target.checked); setSaved(false); }} /></label>
            <label className="settings-toggle settings-toggle--disabled"><span><strong>Access change alerts</strong><small>Notifications require a connected backend and verified identity.</small></span><input type="checkbox" disabled /></label>
            <div className="settings-form__actions"><button className="button" type="submit">Save preview preferences</button></div>
          </form>}
          {tab === "security" && <div className="settings-info-list">
            <div><span className="settings-info-icon">!</span><div><strong>No authentication provider</strong><p>Sign-in, password reset, MFA, and session revocation are not implemented in this frontend preview.</p></div></div>
            <div><span className="settings-info-icon">◇</span><div><strong>Demo identity is not an account</strong><p>Changing the selected persona only switches a fictional scenario. It provides no real authorization.</p></div></div>
            <div><span className="settings-info-icon">—</span><div><strong>No active sessions to manage</strong><p>This preview does not establish or store a user session.</p></div></div>
          </div>}
          {tab === "plan" && <div className="plan-preview-card"><span className="prepared-label">PREVIEW WORKSPACE</span><h3>No billing plan is active</h3><p>Billing, subscriptions, seats, and usage metering are not connected. No prices or usage totals are shown.</p><button className="button button--secondary" type="button" disabled>Billing unavailable in preview</button></div>}
          {tab === "appearance" && <div className="appearance-settings">
            <div><h3>Color theme</h3><p>Choose a comfortable appearance for this browser. Your preference is stored locally on this device.</p></div>
            <div className="theme-options" role="group" aria-label="Color theme">
              {(["light", "dark", "system"] as const).map((preference) => (
                <button className={themePreference === preference ? "theme-option is-selected" : "theme-option"} type="button" aria-pressed={themePreference === preference} onClick={() => onThemePreferenceChange(preference)} key={preference}>
                  <span className={`theme-option__preview theme-option__preview--${preference}`} aria-hidden="true"><i /><i /><i /></span>
                  <span><strong>{preference === "system" ? "System" : preference[0].toUpperCase() + preference.slice(1)}</strong><small>{preference === "system" ? "Follow device setting" : `Use ${preference} appearance`}</small></span>
                  <span className="theme-option__check" aria-hidden="true">✓</span>
                </button>
              ))}
            </div>
            <p className="settings-hint">Theme changes apply across the public pages and workspace. This preference does not send account or document data.</p>
          </div>}
        </div>
      </div>
      <p className="small-print settings-disclaimer">Settings shown here are interface previews. They are not persisted and do not change document permissions, authentication, billing, or backend behavior.</p>
    </section>
  );
}

function settingsHeading(tab: SettingsTab): string {
  const headings: Record<SettingsTab, string> = {
    profile: "Your preview profile",
    workspace: "Workspace details",
    appearance: "Appearance",
    notifications: "Notification preferences",
    security: "Sign-in and security",
    plan: "Plan and billing",
  };
  return headings[tab];
}

function routeLabel(route: AppRoute): string {
  const labels: Record<AppRoute, string> = {
    home: "Overview", login: "Sign in", register: "Create workspace", dashboard: "Overview", profile: "People & access", workspace: "Ask documents", documents: "Document library", evaluations: "Evaluations", team: "People & access", activity: "Audit activity", settings: "Settings", methodology: "Methodology",
  };
  return labels[route];
}

function initials(name: string): string {
  return name.split(/\s+/).map((part) => part[0]).join("").slice(0, 2).toUpperCase();
}

