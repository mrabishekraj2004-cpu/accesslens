import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ThemeToggle, type ThemeMode } from "./saas-pages";
import {
  WorkspaceApiClient,
  WorkspaceApiError,
} from "./api/workspaceClient";
import type {
  AuthSession,
  IdentityConfig,
  WorkspaceAnswer,
  WorkspaceCitation,
  WorkspaceDocument,
  WorkspaceDocumentView,
  WorkspaceGrant,
  WorkspaceIndexStatus,
  WorkspaceMember,
  WorkspaceMembership,
} from "./api/workspaceClient";
import "./workspace-auth.css";

type Section = "questions" | "documents" | "people" | "activity" | "index" | "settings";
type LoadState = "loading" | "ready" | "error";
type Settled<T> = { value: T; error: null } | { value: null; error: unknown };

function settle<T>(promise: Promise<T>): Promise<Settled<T>> {
  return promise.then(
    (value) => ({ value, error: null }),
    (error: unknown) => ({ value: null, error }),
  );
}

const client = new WorkspaceApiClient();

interface WorkspaceData {
  documents: WorkspaceDocument[];
  members: WorkspaceMember[];
  grants: WorkspaceGrant[];
  indexStatus: WorkspaceIndexStatus | null;
  events: Array<{
    event_id: string;
    actor_email: string | null;
    event_type: string;
    target_id: string | null;
    details: Record<string, unknown>;
    occurred_at: string;
  }>;
}

export function AuthenticatedWorkspace({
  onReturnToDemo,
  theme,
  onToggleTheme,
}: {
  onReturnToDemo: () => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
}) {
  const requestSequence = useRef(0);
  const readControllers = useRef(new Set<AbortController>());
  const [session, setSession] = useState<AuthSession | null>(null);
  const [identityConfig, setIdentityConfig] = useState<IdentityConfig | null>(null);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [sessionError, setSessionError] = useState("");
  const [activeWorkspaceId, setActiveWorkspaceId] = useState("");
  const [activeSection, setActiveSection] = useState<Section>("questions");
  const [inviteCode, setInviteCode] = useState("");
  const [joinMessage, setJoinMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [asOf, setAsOf] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<WorkspaceAnswer | null>(null);
  const [answerState, setAnswerState] = useState<"empty" | "loading" | "ready" | "error">("empty");
  const [answerError, setAnswerError] = useState("");
  const [preview, setPreview] = useState<WorkspaceCitation | null>(null);
  const [previewState, setPreviewState] = useState<"closed" | "loading" | "ready" | "error">("closed");
  const [documentView, setDocumentView] = useState<WorkspaceDocumentView | null>(null);
  const [data, setData] = useState<WorkspaceData>({ documents: [], members: [], grants: [], events: [], indexStatus: null });
  const [dataState, setDataState] = useState<LoadState>("loading");
  const [dataError, setDataError] = useState("");
  const [draftForm, setDraftForm] = useState({
    policy_key: "",
    version_label: "",
    title: "",
    body: "",
    effective_start: new Date().toISOString().slice(0, 10),
  });
  const [draftVersionId, setDraftVersionId] = useState("");
  const [grantUsers, setGrantUsers] = useState<string[]>([]);
  const [newInvite, setNewInvite] = useState("");
  const [inviteRole, setInviteRole] = useState<"admin" | "member">("member");
  const [notice, setNotice] = useState("");

  const cancelWorkspaceReads = useCallback(() => {
    requestSequence.current += 1;
    readControllers.current.forEach((controller) => controller.abort());
    readControllers.current.clear();
  }, []);

  useEffect(() => () => cancelWorkspaceReads(), [cancelWorkspaceReads]);

  useEffect(() => {
    let active = true;
    const authResult = new URLSearchParams(window.location.search).get("workspaceAuth");
    if (authResult) {
      const url = new URL(window.location.href);
      url.searchParams.delete("workspaceAuth");
      window.history.replaceState({}, "", url.toString());
      if (authResult === "sign-in") setSessionError("Sign-in did not complete. Please try again.");
    }
    void Promise.allSettled([client.session(), client.identityConfig()]).then(([sessionResult, identityResult]) => {
      if (!active) return;
      if (sessionResult.status === "rejected") throw sessionResult.reason;
      setSession(sessionResult.value);
      setIdentityConfig(identityResult.status === "fulfilled" ? identityResult.value : null);
      setActiveWorkspaceId(sessionResult.value.workspaces[0]?.workspace_id ?? "");
      setLoadState("ready");
    }).catch((error: unknown) => {
      if (!active) return;
      setLoadState("error");
      setSessionError(messageFor(error));
    });
    return () => { active = false; };
  }, []);

  const workspace = useMemo(
    () => session?.workspaces.find((item) => item.workspace_id === activeWorkspaceId) ?? null,
    [activeWorkspaceId, session],
  );
  const isAdmin = workspace?.role === "admin";

  const refreshWorkspace = useCallback(async () => {
    const sequence = ++requestSequence.current;
    readControllers.current.forEach((controller) => controller.abort());
    readControllers.current.clear();
    if (!workspace) {
      setData({ documents: [], members: [], grants: [], events: [], indexStatus: null });
      setDataState("ready");
      return;
    }
    const controller = new AbortController();
    readControllers.current.add(controller);
    setDataState("loading");
    setDataError("");
    try {
      const [documentsResult, adminResult] = await Promise.all([
        settle(client.documents(
          workspace.workspace_id,
          asOf || undefined,
          controller.signal,
        )),
        settle(isAdmin
          ? Promise.all([
            client.members(workspace.workspace_id),
            client.grants(workspace.workspace_id),
            client.audit(workspace.workspace_id),
            client.indexStatus(workspace.workspace_id),
          ])
          : Promise.resolve(null)),
      ]);
      if (sequence !== requestSequence.current) return;
      const [members, grants, events, indexStatus] = adminResult.value ?? [
        { members: [] }, { grants: [] }, { events: [] }, null,
      ];
      setData({
        documents: documentsResult.value?.documents ?? [],
        members: members.members,
        grants: grants.grants,
        events: events.events,
        indexStatus,
      });
      const error = documentsResult.error ?? adminResult.error;
      if (error !== null) {
        setDataError(messageFor(error));
        setDataState("error");
      } else {
        setDataState("ready");
      }
    } catch (error) {
      if (sequence !== requestSequence.current || controller.signal.aborted) return;
      setDataError(messageFor(error));
      setDataState("error");
    } finally {
      readControllers.current.delete(controller);
    }
  }, [asOf, isAdmin, workspace]);

  useEffect(() => {
    void refreshWorkspace();
  }, [refreshWorkspace]);

  async function refreshSession() {
    const updated = await client.session();
    setSession(updated);
    if (!updated.workspaces.some((item) => item.workspace_id === activeWorkspaceId)) {
      setActiveWorkspaceId(updated.workspaces[0]?.workspace_id ?? "");
    }
  }

  async function submitInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setJoinMessage("");
    try {
      await client.joinWorkspace(inviteCode.trim());
      setInviteCode("");
      setJoinMessage("Workspace joined. Your membership and role come from the server session.");
      await refreshSession();
    } catch (error) {
      setJoinMessage(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    cancelWorkspaceReads();
    setBusy(true);
    try {
      await client.signOut();
    } catch {
      // The page clears local account content even if the network is unavailable.
    }
    setSession(null);
    setAnswer(null);
    setPreview(null);
    setDocumentView(null);
    setData({ documents: [], members: [], grants: [], events: [], indexStatus: null });
    onReturnToDemo();
  }

  async function submitQuestion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!workspace) return;
    setAnswer(null);
    setAnswerError("");
    setAnswerState("loading");
    setPreview(null);
    setPreviewState("closed");
    const sequence = ++requestSequence.current;
    const controller = new AbortController();
    readControllers.current.add(controller);
    try {
      const result = await client.ask(
        workspace.workspace_id,
        question.trim(),
        asOf || undefined,
        controller.signal,
      );
      if (sequence !== requestSequence.current) return;
      setAnswer(result);
      setAnswerState("ready");
    } catch (error) {
      if (sequence !== requestSequence.current || controller.signal.aborted) return;
      setAnswerError(messageFor(error));
      setAnswerState("error");
    } finally {
      readControllers.current.delete(controller);
    }
  }

  async function openCitation(citation: WorkspaceCitation) {
    if (!workspace) return;
    const sequence = ++requestSequence.current;
    readControllers.current.forEach((controller) => controller.abort());
    readControllers.current.clear();
    const controller = new AbortController();
    readControllers.current.add(controller);
    setPreview(citation);
    setPreviewState("loading");
    try {
      const result = await client.preview(workspace.workspace_id, citation, controller.signal);
      if (sequence !== requestSequence.current) return;
      setPreview(result.citation);
      setPreviewState("ready");
    } catch {
      if (sequence !== requestSequence.current || controller.signal.aborted) return;
      setAnswer(null);
      setAnswerState("error");
      setAnswerError("The citation is no longer available to this account. Run the question again.");
      setPreview(null);
      setPreviewState("error");
    } finally {
      readControllers.current.delete(controller);
    }
  }

  async function openDocument(document: WorkspaceDocument) {
    if (!workspace) return;
    const sequence = ++requestSequence.current;
    readControllers.current.forEach((controller) => controller.abort());
    readControllers.current.clear();
    const controller = new AbortController();
    readControllers.current.add(controller);
    setDocumentView(null);
    setNotice("");
    try {
      const result = await client.viewDocument(
        workspace.workspace_id,
        document.version_id,
        asOf || undefined,
        controller.signal,
      );
      if (sequence !== requestSequence.current) return;
      setDocumentView(result);
    } catch {
      if (sequence !== requestSequence.current || controller.signal.aborted) return;
      setNotice("That version is unavailable to this account or date. Its contents are hidden.");
    } finally {
      readControllers.current.delete(controller);
    }
  }

  async function saveDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!workspace) return;
    setBusy(true);
    setNotice("");
    try {
      const result = await client.createDraft(workspace.workspace_id, draftForm);
      setDraftVersionId(result.version_id);
      setNotice("Draft saved. Review its title, text, effective date, and member grants before publishing.");
      await refreshWorkspace();
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function publishDraft() {
    if (!workspace || !draftVersionId || grantUsers.length === 0) return;
    setBusy(true);
    setNotice("");
    try {
      await client.publish(workspace.workspace_id, draftVersionId, grantUsers);
      setDraftVersionId("");
      setGrantUsers([]);
      setNotice("Policy published. The effective date chooses the version; each request still checks current access.");
      await refreshWorkspace();
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function createMemberInvite(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!workspace) return;
    setBusy(true);
    setNewInvite("");
    try {
      const result = await client.createInvite(workspace.workspace_id, inviteRole, 1);
      setNewInvite(result.invite_code);
      setNotice("Invite created. Copy the code now; it is displayed once and stored only as a hash.");
      await refreshWorkspace();
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function revokeGrant(grant: WorkspaceGrant) {
    if (!workspace) return;
    setBusy(true);
    try {
      await client.revokeGrant(workspace.workspace_id, grant.grant_id);
      setNotice("Grant revoked. The member’s next answer, document view, or citation preview will be rechecked and denied.");
      await refreshWorkspace();
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function rebuildSearchIndex() {
    if (!workspace || !isAdmin) return;
    setBusy(true);
    setDataError("");
    setNotice("");
    try {
      await client.rebuildIndex(workspace.workspace_id);
      setNotice("Search index rebuilt and verified. Answers can resume on the active generation.");
    } catch (error) {
      setDataError(messageFor(error));
    } finally {
      setBusy(false);
      await refreshWorkspace();
    }
  }

  function toggleGrantUser(userId: string) {
    setGrantUsers((current) => current.includes(userId)
      ? current.filter((id) => id !== userId)
      : [...current, userId]);
  }

  if (loadState === "loading") return <main className="workspace-auth-loading" aria-busy="true">Checking your workspace session…</main>;
  if (loadState === "error") return <AuthFailure message={sessionError} signInAvailable={identityConfig?.identity_available === true} onReturnToDemo={onReturnToDemo} />;
  if (!session?.authenticated || !session.user) {
    const message = sessionError || (identityConfig?.identity_available
      ? "Use your organization account to sign in."
      : "Organization sign-in is not configured on this server yet.");
    return <AuthFailure message={message} signInAvailable={identityConfig?.identity_available === true} onReturnToDemo={onReturnToDemo} />;
  }

  return (
    <main className="workspace-auth" id="main">
      <header className="workspace-auth__topbar">
        <button className="workspace-auth__brand" type="button" onClick={onReturnToDemo} aria-label="Return to public AccessLens demo">
          <span className="workspace-auth__brand-mark" aria-hidden="true">A</span><span>AccessLens</span>
        </button>
        <div className="workspace-auth__topbar-actions">
          <ThemeToggle mode={theme} onToggle={onToggleTheme} />
          <div className="workspace-auth__identity">
            <span className="workspace-auth__avatar" aria-hidden="true">{initials(session.user.display_name)}</span>
            <span><strong>{session.user.display_name}</strong><small>{session.user.email}</small></span>
            <button className="button button--secondary button--small" type="button" onClick={() => void signOut()} disabled={busy}>Sign out</button>
          </div>
        </div>
      </header>
      {!workspace ? (
        <section className="workspace-auth__join" aria-labelledby="join-heading">
          <p className="eyebrow">Authenticated workspace</p>
          <h1 id="join-heading">Join a workspace</h1>
          <p>You’re signed in. Enter an invite code from a workspace admin to join as the role encoded in that invite.</p>
          <form className="workspace-auth__join-form" onSubmit={(event) => void submitInvite(event)}>
            <label htmlFor="workspace-invite">Workspace invite code</label>
            <input id="workspace-invite" value={inviteCode} onChange={(event) => setInviteCode(event.target.value)} autoComplete="off" maxLength={200} required />
            <button className="button" type="submit" disabled={busy}>{busy ? "Joining…" : "Join workspace"}</button>
          </form>
          {joinMessage && <p className="workspace-auth__message" role="status">{joinMessage}</p>}
          <p className="workspace-auth__small">Need an invite? Ask your workspace admin. The public demo profile selector remains available without an account.</p>
        </section>
      ) : (
        <div className="workspace-auth__layout">
          <aside className="workspace-auth__sidebar">
            <div className="workspace-auth__workspace-name"><span aria-hidden="true">W</span><label htmlFor="workspace-select">Workspace</label>
              <select id="workspace-select" value={activeWorkspaceId} onChange={(event) => {
                cancelWorkspaceReads();
                setActiveWorkspaceId(event.target.value);
                setActiveSection("questions");
                setAnswer(null); setPreview(null); setDocumentView(null);
                setQuestion(""); setAsOf(""); setAnswerState("empty"); setAnswerError("");
                setPreviewState("closed");
                setData({ documents: [], members: [], grants: [], events: [], indexStatus: null });
              }}>
                {session.workspaces.map((item: WorkspaceMembership) => <option value={item.workspace_id} key={item.workspace_id}>{item.name} · {item.role}</option>)}
              </select>
            </div>
            <nav className="workspace-auth__nav" aria-label="Authenticated workspace navigation">
              <button type="button" aria-current={activeSection === "questions" ? "page" : undefined} onClick={() => setActiveSection("questions")}>Ask policies</button>
              <button type="button" aria-current={activeSection === "documents" ? "page" : undefined} onClick={() => setActiveSection("documents")}>Documents & versions</button>
              {isAdmin && <>
                <button type="button" aria-current={activeSection === "people" ? "page" : undefined} onClick={() => setActiveSection("people")}>People & grants</button>
                <button type="button" aria-current={activeSection === "activity" ? "page" : undefined} onClick={() => setActiveSection("activity")}>Audit log</button>
                <button type="button" aria-current={activeSection === "index" ? "page" : undefined} onClick={() => setActiveSection("index")}>Search index</button>
              </>}
              <button type="button" aria-current={activeSection === "settings" ? "page" : undefined} onClick={() => setActiveSection("settings")}>Account settings</button>
            </nav>
            <div className="workspace-auth__boundary"><strong>{isAdmin ? "Workspace admin" : "Workspace member"}</strong><span>Permissions come from your signed-in session and current membership.</span></div>
            <button className="workspace-auth__public-demo" type="button" onClick={onReturnToDemo}>Open public demo</button>
          </aside>
          <section className="workspace-auth__content">
            <div className="workspace-auth__heading">
              <div><p className="eyebrow">{workspace.name} · authenticated workspace</p><h1>{sectionTitle(activeSection)}</h1><p>{sectionDescription(activeSection, isAdmin)}</p></div>
              <span className="workspace-auth__role-chip">{workspace.role.toUpperCase()}</span>
            </div>
            {notice && <p className="workspace-auth__message" role="status">{notice}</p>}
            {dataError && <div className="workspace-auth__error" role="alert">{dataError}<button type="button" onClick={() => void refreshWorkspace()}>Retry</button></div>}
            {activeSection === "questions" && (
              <div className="workspace-auth__question-grid">
                <section className="workspace-auth__panel">
                  <form className="workspace-auth__question-form" onSubmit={(event) => void submitQuestion(event)}>
                    <label htmlFor="workspace-question">Ask about a policy</label>
                    <textarea id="workspace-question" value={question} onChange={(event) => setQuestion(event.target.value)} minLength={1} maxLength={2000} rows={5} placeholder="For example, when does the revised travel policy take effect?" required />
                    <div className="workspace-auth__form-row"><label htmlFor="effective-date">Policy date <span>Leave blank to use the current version.</span></label><input id="effective-date" type="date" value={asOf} onChange={(event) => setAsOf(event.target.value)} /></div>
                    <button className="button" type="submit" disabled={answerState === "loading" || !question.trim()}>{answerState === "loading" ? "Checking sources…" : "Ask authorized sources"}</button>
                    <p className="workspace-auth__small">Only passages your account can currently access are retrieved. If live answers are configured, only those authorized excerpts are sent to the provider.</p>
                  </form>
                </section>
                <section className="workspace-auth__answer" aria-live="polite">
                  {answerState === "empty" && <div className="workspace-auth__empty"><h2>Start with a question</h2><p>Ask about a policy to see the versions your account can read. Each result names its source and exact passage.</p></div>}
                  {answerState === "loading" && <p role="status">Retrieving current permitted passages…</p>}
                  {answerState === "error" && <div className="workspace-auth__error" role="alert"><strong>Answer unavailable</strong><p>{answerError}</p><button type="button" onClick={() => setAnswerState("empty")}>Try another question</button></div>}
                  {answerState === "ready" && answer && <AnswerPanel answer={answer} onOpenCitation={(citation) => void openCitation(citation)} />}
                </section>
              </div>
            )}
            {activeSection === "documents" && <DocumentsPanel documents={data.documents} dataState={dataState} asOf={asOf} onOpen={(document) => void openDocument(document)} onRefresh={() => void refreshWorkspace()} />}
            {activeSection === "people" && isAdmin && (
              <PeoplePanel members={data.members} grants={data.grants} inviteRole={inviteRole} setInviteRole={setInviteRole} newInvite={newInvite} onInvite={(event) => void createMemberInvite(event)} onRevoke={(grant) => void revokeGrant(grant)} busy={busy} />
            )}
            {activeSection === "activity" && isAdmin && <ActivityPanel events={data.events} dataState={dataState} />}
            {activeSection === "index" && isAdmin && <IndexPanel status={data.indexStatus} dataState={dataState} busy={busy} onRebuild={() => void rebuildSearchIndex()} />}
            {activeSection === "settings" && <SettingsPanel user={session.user} workspace={workspace} onSignOut={() => void signOut()} />}
            {activeSection === "documents" && isAdmin && <DraftPanel
              draft={draftForm}
              setDraft={setDraftForm}
              members={data.members}
              grantUsers={grantUsers}
              toggleGrantUser={toggleGrantUser}
              draftVersionId={draftVersionId}
              onSave={(event) => void saveDraft(event)}
              onPublish={() => void publishDraft()}
              busy={busy}
            />}
          </section>
        </div>
      )}
      {documentView && <DocumentDialog document={documentView} onClose={() => setDocumentView(null)} />}
      {previewState !== "closed" && <CitationDialog citation={preview} state={previewState} onClose={() => { setPreview(null); setPreviewState("closed"); }} />}
    </main>
  );
}

function AuthFailure({ message, signInAvailable, onReturnToDemo }: { message: string; signInAvailable: boolean; onReturnToDemo: () => void }) {
  return <main className="workspace-auth__failure"><p className="eyebrow">Authenticated workspace</p><h1>Sign in to continue</h1><p>{message}</p>{signInAvailable ? <a className="button" href={client.signInUrl()}>Continue with organization sign-in</a> : <button className="button" type="button" disabled>Organization sign-in unavailable</button>}<button className="button button--secondary" type="button" onClick={onReturnToDemo}>Open the public demo</button></main>;
}

function AnswerPanel({ answer, onOpenCitation }: { answer: WorkspaceAnswer; onOpenCitation: (citation: WorkspaceCitation) => void }) {
  const provenance = answer.mode === "live_model"
    ? "LIVE MODEL ANSWER · AUTHORIZED CONTEXT"
    : answer.status === "insufficient_evidence"
      ? "RETRIEVAL ABSTENTION · NO MODEL CALL"
      : answer.status === "conflict"
        ? "ACCESSIBLE SOURCE CONFLICT · NO MODEL CALL"
        : "RETRIEVED SOURCE EXCERPT · NO MODEL CALL";
  return <article className="workspace-auth__answer-card">
    <div className="workspace-auth__answer-meta"><span className={answer.mode === "live_model" ? "workspace-auth__live" : "workspace-auth__prepared"}>{provenance}</span><span>As of {answer.as_of}</span></div>
    {answer.status === "insufficient_evidence" ? <><h2>Not enough evidence</h2><p>{answer.answer_text}</p></> : answer.status === "conflict" ? <><h2>Accessible policies conflict</h2><p>{answer.answer_text}</p></> : <><h2>Answer</h2>{answer.claims.map((claim, index) => <p className="workspace-auth__claim" key={`${index}-${claim.text}`}>{claim.text}</p>)}</>}
    {answer.citations.length > 0 && <section className="workspace-auth__citations" aria-label="Answer citations"><h3>Exact-version citations</h3>{answer.citations.map((citation) => <article className="workspace-auth__citation" key={citation.citation_id}><p><strong>{citation.title}</strong> · {citation.version_label}</p><p className="workspace-auth__small">Effective {citation.effective_start}{citation.effective_end ? ` through ${citation.effective_end}` : " onward"} · Asked as of {citation.as_of}</p><blockquote>{citation.excerpt}</blockquote><button className="button button--secondary button--small" type="button" onClick={() => onOpenCitation(citation)}>Open cited passage</button></article>)}</section>}
    {answer.mode === "live_model" && <p className="workspace-auth__small">Provider: {answer.provenance.provider} · Model: {answer.provenance.model_id}. Citation IDs and current access were checked by the API.</p>}
  </article>;
}

function DocumentsPanel({ documents, dataState, asOf, onOpen, onRefresh }: { documents: WorkspaceDocument[]; dataState: LoadState; asOf: string; onOpen: (document: WorkspaceDocument) => void; onRefresh: () => void }) {
  return <section className="workspace-auth__panel" aria-labelledby="policy-versions-heading">
    <div className="workspace-auth__subheading"><div><h2 id="policy-versions-heading">Available policy versions</h2><p>{asOf ? `Effective versions for ${asOf}.` : "Current effective versions are shown by default."} Access is checked again when a version opens.</p></div><button className="button button--secondary button--small" type="button" onClick={onRefresh}>Refresh</button></div>
    {dataState === "loading" && <p role="status">Loading permitted versions…</p>}
    {dataState === "ready" && documents.length === 0 && <p className="workspace-auth__small">No policy versions are available to this workspace account for the selected date.</p>}
    <div className="workspace-auth__document-list">{documents.map((document) => <article className="workspace-auth__document" key={document.version_id}><div><span className={document.status === "draft" ? "workspace-auth__prepared" : "workspace-auth__live"}>{document.status.toUpperCase()}</span><h3>{document.title}</h3><p>{document.version_label} · Effective {document.effective_start}{document.effective_end ? ` to ${document.effective_end}` : " onward"}</p>{document.published_at && <p className="workspace-auth__small">Published {formatDateTime(document.published_at)}</p>}</div>{document.status === "published" && <button className="button button--secondary button--small" type="button" onClick={() => onOpen(document)}>Open exact version</button>}</article>)}</div>
  </section>;
}

function DraftPanel({ draft, setDraft, members, grantUsers, toggleGrantUser, draftVersionId, onSave, onPublish, busy }: {
  draft: { policy_key: string; version_label: string; title: string; body: string; effective_start: string };
  setDraft: (value: { policy_key: string; version_label: string; title: string; body: string; effective_start: string }) => void;
  members: WorkspaceMember[];
  grantUsers: string[];
  toggleGrantUser: (id: string) => void;
  draftVersionId: string;
  onSave: (event: FormEvent<HTMLFormElement>) => void;
  onPublish: () => void;
  busy: boolean;
}) {
  function change(field: keyof typeof draft, value: string) { setDraft({ ...draft, [field]: value }); }
  return <section className="workspace-auth__panel workspace-auth__draft-panel"><div className="workspace-auth__subheading"><div><h2>Draft a policy update</h2><p>Published versions stay immutable. The effective date closes the previous version and selects this one by default.</p></div></div>
    <form className="workspace-auth__draft-form" onSubmit={onSave}>
      <label>Policy key<input value={draft.policy_key} onChange={(event) => change("policy_key", event.target.value)} maxLength={100} required /></label>
      <label>Version label<input value={draft.version_label} onChange={(event) => change("version_label", event.target.value)} maxLength={40} required /></label>
      <label>Policy title<input value={draft.title} onChange={(event) => change("title", event.target.value)} maxLength={240} required /></label>
      <label>Effective date<input type="date" value={draft.effective_start} onChange={(event) => change("effective_start", event.target.value)} required /></label>
      <label className="workspace-auth__draft-body">Policy text<textarea value={draft.body} onChange={(event) => change("body", event.target.value)} maxLength={100000} rows={8} required /></label>
      <button className="button" type="submit" disabled={busy}>{busy ? "Saving…" : "Save draft"}</button>
    </form>
    {draftVersionId && <div className="workspace-auth__publish-box"><h3>Publish this draft</h3><p>Choose members who may read this exact version. Admins can read workspace versions.</p><fieldset><legend>Grant access to</legend>{members.map((member) => <label key={member.user_id}><input type="checkbox" checked={grantUsers.includes(member.user_id)} onChange={() => toggleGrantUser(member.user_id)} />{member.display_name} · {member.role}</label>)}</fieldset><button className="button" type="button" disabled={busy || grantUsers.length === 0} onClick={onPublish}>{busy ? "Publishing…" : "Publish policy"}</button></div>}
  </section>;
}

function PeoplePanel({ members, grants, inviteRole, setInviteRole, newInvite, onInvite, onRevoke, busy }: { members: WorkspaceMember[]; grants: WorkspaceGrant[]; inviteRole: "admin" | "member"; setInviteRole: (role: "admin" | "member") => void; newInvite: string; onInvite: (event: FormEvent<HTMLFormElement>) => void; onRevoke: (grant: WorkspaceGrant) => void; busy: boolean }) {
  return <div className="workspace-auth__stack"><section className="workspace-auth__panel"><div className="workspace-auth__subheading"><div><h2>Workspace members</h2><p>Role is assigned from the single-use invite code and checked by the API for each request.</p></div></div><div className="workspace-auth__member-list">{members.map((member) => <article key={member.user_id}><span className="workspace-auth__avatar" aria-hidden="true">{initials(member.display_name)}</span><div><strong>{member.display_name}</strong><span>{member.email}</span></div><span className="workspace-auth__role-chip">{member.role}</span></article>)}</div><form className="workspace-auth__invite-form" onSubmit={onInvite}><label htmlFor="invite-role">Invite role</label><select id="invite-role" value={inviteRole} onChange={(event) => setInviteRole(event.target.value as "admin" | "member")}><option value="member">Member</option><option value="admin">Admin</option></select><button className="button" type="submit" disabled={busy}>{busy ? "Creating…" : "Create one-use invite"}</button></form>{newInvite && <label className="workspace-auth__copy-invite">Copy this invite code now<input readOnly value={newInvite} onFocus={(event) => event.currentTarget.select()} /></label>}</section>
    <section className="workspace-auth__panel"><div className="workspace-auth__subheading"><div><h2>Document grants</h2><p>Revocation removes access to the version and any prior citation preview on the next request.</p></div></div><div className="workspace-auth__grant-list">{grants.map((grant) => <article key={grant.grant_id}><div><strong>{grant.title} · {grant.version_label}</strong><span>{grant.email}</span><small>Granted by {grant.created_by} · {formatDateTime(grant.created_at)}</small>{grant.revoked_at && <small>Revoked by {grant.revoked_by} · {formatDateTime(grant.revoked_at)}</small>}</div>{!grant.revoked_at && <button className="button button--secondary button--small" type="button" disabled={busy} onClick={() => onRevoke(grant)}>Revoke</button>}</article>)}</div></section></div>;
}

function ActivityPanel({ events, dataState }: { events: WorkspaceData["events"]; dataState: LoadState }) {
  return <section className="workspace-auth__panel"><h2>Workspace audit events</h2><p>Published versions and grant changes include the server-recorded actor and time.</p>{dataState === "loading" && <p role="status">Loading the audit log…</p>}{events.length === 0 && dataState === "ready" && <p className="workspace-auth__small">No audit events are recorded yet.</p>}<div className="workspace-auth__audit-list">{events.map((event) => <article key={event.event_id}><span className="workspace-auth__audit-mark" aria-hidden="true">·</span><div><strong>{humanize(event.event_type)}</strong><span>{event.actor_email ?? "System bootstrap"} · {formatDateTime(event.occurred_at)}</span>{event.target_id && <small>Target {event.target_id}</small>}</div></article>)}</div></section>;
}

function IndexPanel({ status, dataState, busy, onRebuild }: { status: WorkspaceIndexStatus | null; dataState: LoadState; busy: boolean; onRebuild: () => void }) {
  const label = status?.state === "ready" ? "Ready" : status?.state === "failed" ? "Refresh failed" : "Stale";
  return <section className="workspace-auth__panel" aria-labelledby="index-status-heading">
    <div className="workspace-auth__subheading"><div><h2 id="index-status-heading">Search index readiness</h2><p>A permission or publication change pauses answers until a complete generation passes validation and activates.</p></div></div>
    {dataState === "loading" && <p role="status">Checking active generation…</p>}
    {dataState === "error" && !status && <p role="alert">Index status could not be loaded. Answer requests remain fail-closed.</p>}
    {status && <div className="workspace-auth__index-status" aria-live="polite">
      <span className={`workspace-auth__index-state workspace-auth__index-state--${status.state}`}>{label}</span>
      <p>Active generation {status.active_generation} · Required generation {status.required_generation}</p>
      {status.state === "failed" && <p role="alert">The last refresh did not complete. Answers remain paused; a retry is available.</p>}
      {status.state === "stale" && <p role="status">The policy or access state changed. Answers are paused until rebuild succeeds.</p>}
      {status.state === "ready" && <p>Authorized search is available on the active generation.</p>}
      {status.last_success_at && <p className="workspace-auth__small">Last successful rebuild {formatDateTime(status.last_success_at)}</p>}
      {status.state !== "ready" && <button className="button" type="button" disabled={busy} onClick={onRebuild}>{busy ? "Rebuilding…" : status.state === "failed" ? "Retry index rebuild" : "Rebuild search index"}</button>}
    </div>}
  </section>;
}

function SettingsPanel({ user, workspace, onSignOut }: { user: NonNullable<AuthSession["user"]>; workspace: WorkspaceMembership; onSignOut: () => void }) {
  return <section className="workspace-auth__panel"><h2>Account and workspace</h2><dl className="workspace-auth__settings"><div><dt>Signed-in account</dt><dd>{user.display_name} · {user.email}</dd></div><div><dt>Workspace</dt><dd>{workspace.name} ({workspace.slug})</dd></div><div><dt>Membership role</dt><dd>{workspace.role}</dd></div><div><dt>Access source</dt><dd>Server session and current workspace membership</dd></div></dl><p className="workspace-auth__small">The public demo selector remains a fictional scenario. It does not change this signed-in account or workspace membership.</p><button className="button button--secondary" type="button" onClick={onSignOut}>Sign out</button></section>;
}

function DocumentDialog({ document, onClose }: { document: WorkspaceDocumentView; onClose: () => void }) {
  return <div className="workspace-auth__overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><section className="workspace-auth__dialog" role="dialog" aria-modal="true" aria-labelledby="document-dialog-title"><div className="workspace-auth__dialog-header"><div><span className="workspace-auth__live">EXACT VERSION · READ ONLY</span><h2 id="document-dialog-title">{document.title}</h2><p>{document.version_label} · Effective {document.effective_start} · {document.historical ? `Historical as of ${document.as_of}` : "Current version"}</p></div><button className="button button--secondary button--small" type="button" onClick={onClose}>Close</button></div><article className="workspace-auth__document-text">{document.content.split(/\n\s*\n/).map((paragraph, index) => <p key={`${index}-${paragraph.slice(0, 18)}`}>{paragraph}</p>)}</article></section></div>;
}

function CitationDialog({ citation, state, onClose }: { citation: WorkspaceCitation | null; state: "loading" | "ready" | "error"; onClose: () => void }) {
  return <div className="workspace-auth__overlay" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><section className="workspace-auth__dialog workspace-auth__dialog--citation" role="dialog" aria-modal="true" aria-labelledby="citation-dialog-title"><div className="workspace-auth__dialog-header"><div><span className="workspace-auth__live">SERVER RECHECK · CITATION</span><h2 id="citation-dialog-title">{state === "ready" && citation ? citation.title : state === "loading" ? "Checking source access" : "Source unavailable"}</h2></div><button className="button button--secondary button--small" type="button" onClick={onClose}>Close</button></div>{state === "loading" && <p role="status">Checking your current membership and the exact version…</p>}{state === "error" && <p role="alert">This citation is no longer available to your account. No document details are shown.</p>}{state === "ready" && citation && <><p>{citation.version_label} · Effective {citation.effective_start} · As of {citation.as_of}</p><blockquote className="workspace-auth__citation-text">{citation.excerpt}</blockquote></>}</section></div>;
}

function sectionTitle(section: Section): string {
  return { questions: "Ask a policy question", documents: "Documents and versions", people: "People and grants", activity: "Audit log", index: "Search index readiness", settings: "Account settings" }[section];
}

function sectionDescription(section: Section, isAdmin: boolean): string {
  if (section === "questions") return "Answers use passages permitted to your account and include exact-version citations.";
  if (section === "documents") return isAdmin ? "Review published versions and prepare the next effective policy." : "Open current or historical versions your account may read.";
  if (section === "people") return "Manage workspace invites and revoke access to a specific policy version.";
  if (section === "activity") return "Review who changed grants or published versions, and when.";
  if (section === "index") return "Review generation state, understand an answer pause, and retry a failed rebuild.";
  return "Your account identity and workspace membership are managed by the server.";
}

function messageFor(error: unknown): string {
  if (!(error instanceof WorkspaceApiError)) return "The service could not complete this request. Please retry.";
  switch (error.code) {
    case "AUTH_NOT_CONFIGURED": return "Sign-in has not been configured on this server.";
    case "UNAUTHENTICATED": return "Your session expired. Sign in again to continue.";
    case "WORKSPACE_FORBIDDEN": return "Your current membership does not allow that action.";
    case "INVITE_UNAVAILABLE": return "That invite is unavailable, expired, or already used.";
    case "LIVE_MODEL_UNAVAILABLE": return "Live answers are unavailable. Ask the administrator to configure and verify the provider.";
    case "INDEX_NOT_READY": return "This workspace’s search index is updating. Answers are paused until an administrator rebuilds it.";
    case "MODEL_TIMEOUT": return "The answer took too long. No partial answer was returned.";
    case "RATE_LIMITED": return "The workspace question limit was reached. Try again shortly.";
    case "SOURCE_UNAVAILABLE": return "This source is unavailable to your account or selected date.";
    case "ACCESS_STATE_CHANGED": return "Access changed while the answer was being prepared. Please ask again.";
    case "RETRIEVAL_UNAVAILABLE": return "Authorized sources could not be retrieved. Try again shortly.";
    default: return "The workspace could not complete this request. Please retry.";
  }
}

function initials(name: string) { return name.split(/\s+/).map((part) => part[0]).join("").slice(0, 2).toUpperCase(); }
function formatDateTime(value: string) { return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value)); }
function humanize(value: string) { return value.replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase()); }
