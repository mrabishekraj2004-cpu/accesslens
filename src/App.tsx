import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode, RefObject } from "react";
import { createClientConfiguration } from "./api/clientFactory";
import { isAbortError } from "./api/errors";
import { AuthenticatedWorkspace } from "./authenticated-workspace";
import { WorkspaceWalkthrough } from "./workspace-walkthrough";
import { SAFE_MESSAGES, toSafeErrorState } from "./copy";
import type {
  AccessLensClient,
  AnswerCapabilities,
  AnswerResponse,
  AppErrorState,
  Citation,
  DemoProfile,
  EvidencePreview,
  PreparedSample,
  ProfileId,
} from "./types";
import {
  ActivityPage,
  AppShell,
  AuthPage,
  DashboardPage,
  DocumentsPage,
  EvaluationPage,
  PublicFooter,
  PublicHeader,
  SettingsPage,
  TeamPage,
} from "./saas-pages";
import type { AppRoute, ProductRoute, ThemeMode, ThemePreference } from "./saas-pages";

type AnswerState =
  | { readonly kind: "empty" }
  | { readonly kind: "loading"; readonly prompt: string }
  | { readonly kind: "answer"; readonly response: AnswerResponse }
  | { readonly kind: "insufficient"; readonly response: AnswerResponse }
  | { readonly kind: "conflict"; readonly response: AnswerResponse }
  | { readonly kind: "error"; readonly error: AppErrorState };
type PreviewState =
  | { readonly kind: "closed" }
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly content: EvidencePreview }
  | { readonly kind: "error"; readonly error: AppErrorState };

interface AccessLensAppProps {
  readonly client?: AccessLensClient;
  readonly adapterMode?: "api" | "fixtures";
}

const FIXED_AS_OF = "2027-02-01";

function readThemePreference(): ThemePreference {
  try {
    const stored = window.localStorage.getItem("accesslens-theme");
    if (stored === "light" || stored === "dark" || stored === "system") return stored;
  } catch {
    // The OS theme remains available if local storage is blocked.
  }
  return "system";
}

function readSystemTheme(): ThemeMode {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function App({ client: injectedClient, adapterMode: injectedMode }: AccessLensAppProps) {
  const [client, setClient] = useState<AccessLensClient | null>(injectedClient ?? null);
  const [bootstrapState, setBootstrapState] = useState<"loading" | "ready" | "error">("loading");
  const [bootstrapRetry, setBootstrapRetry] = useState(0);
  const [adapterMode, setAdapterMode] = useState<"api" | "fixtures">(injectedMode ?? injectedClient?.adapterMode ?? "api");
  const [profiles, setProfiles] = useState<readonly DemoProfile[]>([]);
  const [capabilities, setCapabilities] = useState<AnswerCapabilities>({
    liveAnswersAvailable: false,
    identityMode: "public_demo_selector",
    dataMode: "unavailable",
  });
  const [screen, setScreen] = useState<AppRoute>("home");
  const [authenticatedWorkspace, setAuthenticatedWorkspace] = useState(false);
  const [workspaceWalkthrough, setWorkspaceWalkthrough] = useState(false);
  const [previewSession, setPreviewSession] = useState(false);
  const [themePreference, setThemePreference] = useState<ThemePreference>(readThemePreference);
  const [systemTheme, setSystemTheme] = useState<ThemeMode>(readSystemTheme);
  const theme: ThemeMode = themePreference === "system" ? systemTheme : themePreference;
  const [selectedProfile, setSelectedProfile] = useState<DemoProfile | null>(null);
  const [samples, setSamples] = useState<readonly PreparedSample[]>([]);
  const [sampleState, setSampleState] = useState<"empty" | "loading" | "ready" | "error">("empty");
  const [answerState, setAnswerState] = useState<AnswerState>({ kind: "empty" });
  const [previewState, setPreviewState] = useState<PreviewState>({ kind: "closed" });
  const [profileStatus, setProfileStatus] = useState("");
  const [selectionError, setSelectionError] = useState<AppErrorState | null>(null);
  const [selectionBusy, setSelectionBusy] = useState(false);
  const selectedProfileRef = useRef<DemoProfile | null>(null);
  const sequenceRef = useRef(0);
  const pendingControllersRef = useRef(new Set<AbortController>());
  const previewControllerRef = useRef<AbortController | null>(null);
  const previewOpenerRef = useRef<HTMLElement | null>(null);
  const previewDialogRef = useRef<HTMLDialogElement | null>(null);
  const previewCloseButtonRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
    try {
      window.localStorage.setItem("accesslens-theme", themePreference);
    } catch {
      // Theme still works for the current page session.
    }
  }, [theme, themePreference]);

  useEffect(() => {
    const result = new URLSearchParams(window.location.search).get("workspaceAuth");
    if (result === "signed-in") setAuthenticatedWorkspace(true);
    else if (result === "sign-in") setScreen("login");
  }, []);

  useEffect(() => {
    const media = window.matchMedia?.("(prefers-color-scheme: dark)");
    if (!media) return;
    const updateSystemTheme = (event: MediaQueryListEvent) => setSystemTheme(event.matches ? "dark" : "light");
    setSystemTheme(media.matches ? "dark" : "light");
    media.addEventListener?.("change", updateSystemTheme);
    return () => media.removeEventListener?.("change", updateSystemTheme);
  }, []);

  function toggleTheme() {
    setThemePreference(theme === "dark" ? "light" : "dark");
  }

  const abortPendingRequests = useCallback(() => {
    sequenceRef.current += 1;
    pendingControllersRef.current.forEach((controller) => controller.abort());
    pendingControllersRef.current.clear();
    previewControllerRef.current = null;
  }, []);

  const trackController = useCallback(() => {
    const controller = new AbortController();
    pendingControllersRef.current.add(controller);
    return controller;
  }, []);

  const isCurrentRequest = useCallback((sequence: number, profileId: ProfileId) => {
    return sequenceRef.current === sequence && selectedProfileRef.current?.id === profileId;
  }, []);

  useEffect(() => {
    if (injectedClient) {
      setClient(injectedClient);
    }
    const controller = new AbortController();
    let active = true;
    setBootstrapState("loading");

    void (async () => {
      try {
        const configuration = injectedClient
          ? { client: injectedClient, adapterMode: injectedMode ?? injectedClient.adapterMode }
          : await createClientConfiguration();
        if (!active) return;
        setClient(configuration.client);
        setAdapterMode(configuration.adapterMode);
        const response = await configuration.client.getProfiles(controller.signal);
        if (!active) return;
        const capabilityResponse = await configuration.client.getCapabilities(controller.signal);
        if (!active) return;
        setProfiles(response.profiles);
        setCapabilities(capabilityResponse);
        setBootstrapState("ready");
      } catch (error) {
        if (!active || isAbortError(error)) return;
        setBootstrapState("error");
      }
    })();

    return () => {
      active = false;
      controller.abort();
    };
  }, [injectedClient, injectedMode, bootstrapRetry]);

  useEffect(() => {
    return () => {
      pendingControllersRef.current.forEach((controller) => controller.abort());
      pendingControllersRef.current.clear();
    };
  }, []);

  useEffect(() => {
    const dialog = previewDialogRef.current;
    if (!dialog) return;
    if (previewState.kind !== "closed") {
      if (!dialog.open) dialog.showModal();
      previewCloseButtonRef.current?.focus();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [previewState.kind]);

  function navigate(next: AppRoute) {
    if (next === "workspace" && !selectedProfile) {
      setScreen("profile");
      return;
    }
    setScreen(next);
  }

  function openPreviewWorkspace() {
    setWorkspaceWalkthrough(false);
    setPreviewSession(true);
    setScreen("dashboard");
  }

  function openWorkspaceWalkthrough() {
    setPreviewSession(false);
    setWorkspaceWalkthrough(true);
  }

  function exitPreviewWorkspace() {
    abortPendingRequests();
    selectedProfileRef.current = null;
    setSelectedProfile(null);
    clearProfileContent();
    setPreviewSession(false);
    setScreen("home");
  }

  function returnToPublicDemo() {
    abortPendingRequests();
    selectedProfileRef.current = null;
    setSelectedProfile(null);
    clearProfileContent();
    setPreviewSession(false);
    setAuthenticatedWorkspace(false);
    setWorkspaceWalkthrough(false);
    setScreen("home");
  }

  function clearProfileContent() {
    setSamples([]);
    setSampleState("empty");
    setAnswerState({ kind: "empty" });
    setPreviewState({ kind: "closed" });
    setProfileStatus("");
    setSelectionError(null);
    setSelectionBusy(false);
  }

  function chooseProfile(profile: DemoProfile) {
    const previous = selectedProfileRef.current;
    if (previous?.id === profile.id) return;
    abortPendingRequests();
    selectedProfileRef.current = profile;
    setSelectedProfile(profile);
    clearProfileContent();
    if (previous) {
      setProfileStatus("Profile changed. The previous answer and preview were cleared.");
    }
  }

  async function continueWithProfile() {
    if (!client || !selectedProfile || selectionBusy) return;
    const profile = selectedProfile;
    abortPendingRequests();
    const sequence = sequenceRef.current;
    const controller = trackController();
    setSelectionBusy(true);
    setSelectionError(null);
    setSampleState("loading");
    try {
      const confirmed = await client.selectProfile(profile.id, controller.signal);
      if (!isCurrentRequest(sequence, profile.id)) return;
      const availableSamples = await client.getSamples(confirmed.id, controller.signal);
      if (!isCurrentRequest(sequence, profile.id)) return;
      selectedProfileRef.current = confirmed;
      setSelectedProfile(confirmed);
      setSamples(availableSamples);
      setSampleState("ready");
      setScreen("workspace");
    } catch (error) {
      if (!isCurrentRequest(sequence, profile.id)) return;
      const safeError = toSafeErrorState(error);
      if (safeError) setSelectionError(safeError);
      setSampleState("error");
    } finally {
      pendingControllersRef.current.delete(controller);
      if (isCurrentRequest(sequence, profile.id)) setSelectionBusy(false);
    }
  }

  async function submitPreparedSample(sample: PreparedSample) {
    const profile = selectedProfileRef.current;
    if (!client || !profile) {
      setAnswerState({ kind: "error", error: "invalidProfile" });
      return;
    }
    abortPendingRequests();
    const sequence = sequenceRef.current;
    const controller = trackController();
    setPreviewState({ kind: "closed" });
    setAnswerState({ kind: "loading", prompt: sample.prompt });
    try {
      const response = await client.getPreparedAnswer(profile.id, sample.id, controller.signal);
      if (!isCurrentRequest(sequence, profile.id)) return;
      if (response.mode !== "prepared_demo") {
        setAnswerState({ kind: "error", error: "invalidResult" });
      } else if (response.status === "answer") {
        setAnswerState({ kind: "answer", response });
      } else if (response.status === "conflict") {
        setAnswerState({ kind: "conflict", response });
      } else {
        setAnswerState({ kind: "insufficient", response });
      }
    } catch (error) {
      if (!isCurrentRequest(sequence, profile.id)) return;
      const safeError = toSafeErrorState(error);
      if (safeError) setAnswerState({ kind: "error", error: safeError });
    } finally {
      pendingControllersRef.current.delete(controller);
    }
  }

  async function openCitationPreview(citation: Citation, opener: HTMLElement) {
    const profile = selectedProfileRef.current;
    if (!client || !profile) return;
    abortPendingRequests();
    const sequence = sequenceRef.current;
    const controller = trackController();
    previewControllerRef.current = controller;
    previewOpenerRef.current = opener;
    setPreviewState({ kind: "loading" });
    try {
      const content = await client.previewEvidence(profile.id, {
        citationId: citation.citationId,
        versionId: citation.versionId,
        passageId: citation.passageId,
        startOffset: citation.startOffset,
        endOffset: citation.endOffset,
        contentHash: citation.contentHash,
        queryDateMode: citation.queryDateMode,
        asOf: citation.asOf,
      }, controller.signal);
      if (!isCurrentRequest(sequence, profile.id)) return;
      setPreviewState({ kind: "ready", content });
    } catch (error) {
      if (!isCurrentRequest(sequence, profile.id)) return;
      const safeError = toSafeErrorState(error) ?? "sourceUnavailable";
      setAnswerState({ kind: "error", error: safeError });
      setPreviewState({ kind: "error", error: safeError });
    } finally {
      pendingControllersRef.current.delete(controller);
      if (previewControllerRef.current === controller) previewControllerRef.current = null;
    }
  }

  function closePreview() {
    const controller = previewControllerRef.current;
    previewControllerRef.current = null;
    if (controller) {
      sequenceRef.current += 1;
      pendingControllersRef.current.delete(controller);
      controller.abort();
    }
    setPreviewState({ kind: "closed" });
    window.requestAnimationFrame(() => previewOpenerRef.current?.focus());
  }

  function retryBootstrap() {
    setBootstrapRetry((value) => value + 1);
  }

  if (bootstrapState === "loading" || !client) {
    return <main className="app-loading" aria-live="polite">Loading AccessLens…</main>;
  }

  if (bootstrapState === "error") {
    return (
      <main className="app-loading">
        <section className="state-card state-card--error" role="alert">
          <p className="eyebrow">AccessLens</p>
          <h1>Demo profiles could not be loaded</h1>
          <p>No development data was substituted for the API response. Check the configured service and retry.</p>
          <button className="button" type="button" onClick={retryBootstrap}>Retry connection</button>
        </section>
      </main>
    );
  }

  const profilePicker = (
    <ProfilePicker
      profiles={profiles}
      selectedId={selectedProfile?.id ?? null}
      busy={selectionBusy}
      error={selectionError}
      statusMessage={profileStatus}
      onSelect={chooseProfile}
      onContinue={continueWithProfile}
      onBack={() => navigate(previewSession ? "dashboard" : "home")}
    />
  );

  const questionWorkspace = selectedProfile ? (
    <section className="page page--workspace" aria-labelledby="workspace-title">
      <div className="workspace-heading">
        <div>
          <p className="eyebrow">Northstar Robotics · demo workspace</p>
          <h1 id="workspace-title">Ask a question</h1>
          <p className="small-copy">Prepared examples use the fixed date {FIXED_AS_OF}.</p>
        </div>
        <div className="active-profile">
          <span className="avatar" aria-hidden="true">{initials(selectedProfile.name)}</span>
          <span><strong>{selectedProfile.name}</strong><small>{selectedProfile.role}</small></span>
          <button className="button button--quiet button--small" type="button" onClick={() => navigate("profile")}>Switch profile</button>
        </div>
      </div>
      {profileStatus && <p className="status-notice" role="status" aria-live="polite">{profileStatus}</p>}
      <div className="workspace-layout">
        <div className="workspace-main">
          <section className="panel question-panel" aria-labelledby="question-heading">
            <div className="panel-heading-row">
              <div><p className="eyebrow">Try a sample</p><h2 id="question-heading">Choose a question</h2></div>
              <span className="prepared-label">PREPARED · NO MODEL CALL</span>
            </div>
            <p className="helper-copy">The answer may change with the profile. Every example uses Northstar Robotics documents.</p>
            {sampleState === "loading" && <p className="inline-status" role="status">Loading this profile’s questions…</p>}
            {sampleState === "error" && (
              <div className="inline-error" role="alert">
                <strong>{SAFE_MESSAGES[selectionError ?? "networkUnavailable"].title}</strong>
                <span>{SAFE_MESSAGES[selectionError ?? "networkUnavailable"].body}</span>
                <button className="button button--quiet button--small" type="button" onClick={() => void continueWithProfile()}>Retry</button>
              </div>
            )}
            {sampleState === "ready" && samples.length === 0 && <p className="empty-note">There are no sample questions for this profile.</p>}
            {sampleState === "ready" && samples.length > 0 && (
              <div className="sample-list" aria-label="Prepared sample questions">
                {samples.map((sample) => (
                  <button className="sample-button" type="button" key={sample.id} disabled={answerState.kind === "loading"} onClick={() => void submitPreparedSample(sample)}>
                    <span>{sample.prompt}</span><span className="sample-arrow" aria-hidden="true">Use question</span>
                  </button>
                ))}
              </div>
            )}
            <div className="live-unavailable" aria-labelledby="live-unavailable-heading">
              <span className="live-label">OPTIONAL LIVE MODE</span>
              <h3 id="live-unavailable-heading">{capabilities.liveAnswersAvailable ? "Live answers are not connected here" : "Live answers are off"}</h3>
              <p>{capabilities.liveAnswersAvailable
                ? "The service reports a live capability, but this interface cannot submit live questions yet."
                : "The service has not confirmed a live model. Prepared examples remain clearly labelled."}</p>
              <button className="button button--disabled" type="button" disabled aria-disabled="true">{capabilities.liveAnswersAvailable ? "Live form not integrated" : "Live mode unavailable"}</button>
            </div>
            <p className="small-print">These are fictional profiles. Choosing one does not sign you in or protect real documents.</p>
          </section>
          <div className="answer-region" aria-live="polite" aria-atomic="false">
            <AnswerContent state={answerState} onOpenCitation={openCitationPreview} onAskAnother={() => setAnswerState({ kind: "empty" })} />
          </div>
        </div>
        <aside className="workspace-aside" aria-label="About this demo">
          <section className="aside-card">
            <h2>What can this profile see?</h2>
            <p>The selected profile is a demo scenario, not a signed-in user.</p>
            <div className="aside-rule"><h3>Check a source</h3><p>Open a citation to read the exact version and passage.</p></div>
          </section>
          <section className="aside-card aside-card--muted">
            <h2>Sample material only</h2>
            <p>Northstar Robotics, its staff, and its policies are invented. Live answers are unavailable in this preview.</p>
            <button className="text-link" type="button" onClick={() => navigate("methodology")}>How this demo works</button>
          </section>
        </aside>
      </div>
    </section>
  ) : null;

  const productContent: ReactNode = (() => {
    switch (screen) {
      case "dashboard": return <DashboardPage profiles={profiles} selectedProfile={selectedProfile} onNavigate={navigate} />;
      case "profile": return profilePicker;
      case "workspace": return questionWorkspace;
      case "documents": return <DocumentsPage client={client} profile={selectedProfile} onChooseProfile={() => navigate("profile")} />;
      case "evaluations": return <EvaluationPage onNavigate={navigate} />;
      case "team": return <TeamPage profiles={profiles} selectedProfile={selectedProfile} onSelect={(profile) => { chooseProfile(profile); navigate("profile"); }} />;
      case "activity": return <ActivityPage />;
      case "settings": return <SettingsPage themePreference={themePreference} onThemePreferenceChange={setThemePreference} />;
      case "methodology": return <MethodologyPage capabilities={capabilities} onBack={() => navigate(selectedProfile ? "workspace" : "dashboard")} />;
      default: return null;
    }
  })();

  const productRoute: ProductRoute = screen === "home" || screen === "login" || screen === "register" ? "dashboard" : screen;

  if (authenticatedWorkspace) {
    return (
      <AuthenticatedWorkspace
        onReturnToDemo={returnToPublicDemo}
        theme={theme}
        onToggleTheme={toggleTheme}
      />
    );
  }

  return (
    <>
      <a className="skip-link" href="#main">Skip to main content</a>
      {previewSession ? (
        <AppShell route={productRoute} selectedProfile={selectedProfile} adapterMode={adapterMode} dataMode={capabilities.dataMode} theme={theme} onToggleTheme={toggleTheme} onNavigate={navigate} onEndPreview={exitPreviewWorkspace}>
          {productContent}
        </AppShell>
      ) : (
        <>
          <PublicHeader theme={theme} onToggleTheme={toggleTheme} onHome={() => { setWorkspaceWalkthrough(false); navigate("home"); }} onMethodology={() => { setWorkspaceWalkthrough(false); navigate("methodology"); }} onSignIn={() => { setWorkspaceWalkthrough(false); navigate("login"); }} onRegister={() => { setWorkspaceWalkthrough(false); navigate("register"); }} />
          <main className="public-main" id="main">
            {workspaceWalkthrough
              ? <WorkspaceWalkthrough onExit={() => setWorkspaceWalkthrough(false)} />
              : <>
                {screen === "home" && <LandingPage profiles={profiles} onStart={openPreviewWorkspace} onMethodology={() => navigate("methodology")} onWorkspaceWalkthrough={openWorkspaceWalkthrough} />}
                {(screen === "login" || screen === "register") && <AuthPage mode={screen} onOpenPreview={openPreviewWorkspace} onOpenWorkspaceWalkthrough={openWorkspaceWalkthrough} onSwitchMode={setScreen} />}
                {screen === "profile" && profilePicker}
                {screen === "workspace" && questionWorkspace}
                {screen === "methodology" && <MethodologyPage capabilities={capabilities} onBack={() => navigate("home")} />}
              </>}
          </main>
          <PublicFooter onMethodology={() => navigate("methodology")} onSignIn={() => navigate("login")} />
        </>
      )}
      <EvidencePreviewDialog dialogRef={previewDialogRef} closeButtonRef={previewCloseButtonRef} state={previewState} onClose={closePreview} />
    </>
  );
}

function LandingPage({
  profiles,
  onStart,
  onMethodology,
  onWorkspaceWalkthrough,
}: {
  readonly profiles: readonly DemoProfile[];
  readonly onStart: () => void;
  readonly onMethodology: () => void;
  readonly onWorkspaceWalkthrough: () => void;
}) {
  return (
    <section className="page page--home" aria-labelledby="home-title">
      <div className="hero-grid">
        <div className="hero-copy">
          <p className="eyebrow">Northstar Robotics · product preview</p>
          <h1 id="home-title">The same question can have <em>different answers.</em></h1>
          <p className="hero-lead">Ask a policy question as two colleagues. Each sees only the sample documents assigned to them, and every prepared answer links to its source and effective date.</p>
          <div className="hero-actions">
            <button className="button" type="button" onClick={onStart}>Try the demo</button>
            <button className="landing-text-link" type="button" onClick={onMethodology}>See how sources are checked</button>
          </div>
          <button className="landing-text-link workspace-tour-link" type="button" onClick={onWorkspaceWalkthrough}>Try a policy change walkthrough</button>
          <div className="hero-access-note"><span aria-hidden="true">i</span><p>This is a front-end demo with invented company and policy data. Profiles are examples, not sign-ins.</p></div>
        </div>
        <article className="hero-evidence-sheet" aria-label="Prepared example answer and its source">
          <header className="evidence-sheet__masthead">
            <div><span className="evidence-sheet__monogram" aria-hidden="true">N</span><span><strong>Northstar Robotics</strong><small>Sample workspace · 1 February 2027</small></span></div>
            <span className="evidence-sheet__status"><i aria-hidden="true" />Sample citation</span>
          </header>
          <div className="evidence-sheet__question"><span>QUESTION</span><p>What is the meal allowance for 2027 travel?</p></div>
          <div className="evidence-sheet__answer">
            <span>ANSWER SHOWN TO LENA PARK</span>
            <p>$60 <small>per day</small></p>
            <span>For travel beginning 1 January 2027.</span>
          </div>
          <div className="evidence-sheet__source">
            <span className="evidence-sheet__source-label">SOURCE</span>
            <div><strong>General Travel Policy</strong><span>Version 1.3 · effective 1 January 2027</span></div>
            <span className="evidence-sheet__passage">Passage 04</span>
          </div>
          <footer className="evidence-sheet__footer"><span>Prepared example · not generated live</span><span>{profiles.length} fictional profiles</span></footer>
        </article>
      </div>
      <div className="boundary-grid" aria-label="About this demo">
        <BoundaryCard title="Fictional company">Northstar Robotics and every policy are invented for this demo.</BoundaryCard>
        <BoundaryCard title="Three example profiles">Switch colleagues to see how the visible document set changes.</BoundaryCard>
        <BoundaryCard title="Prepared answers">Examples are saved in the demo. No AI model is called.</BoundaryCard>
      </div>
    </section>
  );
}

function ProfilePicker({
  profiles,
  selectedId,
  busy,
  error,
  statusMessage,
  onSelect,
  onContinue,
  onBack,
}: {
  readonly profiles: readonly DemoProfile[];
  readonly selectedId: ProfileId | null;
  readonly busy: boolean;
  readonly error: AppErrorState | null;
  readonly statusMessage: string;
  readonly onSelect: (profile: DemoProfile) => void;
  readonly onContinue: () => void;
  readonly onBack: () => void;
}) {
  return (
    <section className="page page--profile" aria-labelledby="profile-title">
      <div className="page-heading">
        <div><p className="eyebrow">Northstar Robotics · sample workspace</p><h1 id="profile-title">Choose who to try</h1><p className="page-intro">Each fictional colleague can read a different set of company documents. Ask the same question as two people and compare the results.</p></div>
        <span className="identity-badge">DEMO PROFILE · NOT A SIGN-IN</span>
      </div>
      <fieldset className="profile-grid">
        <legend className="sr-only">Choose a fictional demo profile</legend>
        {profiles.map((profile) => (
          <button
            type="button"
            className={selectedId === profile.id ? "profile-card is-selected" : "profile-card"}
            aria-pressed={selectedId === profile.id}
            key={profile.id}
            onClick={() => onSelect(profile)}
          >
            {selectedId === profile.id && <span className="selected-flag">Selected</span>}
            <span className={`avatar avatar--${profile.id.toLowerCase()}`} aria-hidden="true">{initials(profile.name)}</span>
            <strong>{profile.name}</strong><span className="profile-role">{profile.role}</span><span className="profile-summary">{profile.summary}</span>
          </button>
        ))}
      </fieldset>
      <div className="notice"><span className="notice-icon" aria-hidden="true">i</span><p><strong>This only changes the demo view.</strong><br />It does not create an account or protect real documents.</p></div>
      {statusMessage && <p className="status-notice" role="status" aria-live="polite">{statusMessage}</p>}
      {error && <div className="inline-error" role="alert"><strong>{SAFE_MESSAGES[error].title}</strong><span>{SAFE_MESSAGES[error].body}</span></div>}
      <div className="profile-actions"><button className="button button--secondary" type="button" onClick={onBack}>Back</button><button className="button" type="button" onClick={onContinue} disabled={!selectedId || busy}>{busy ? "Loading documents…" : selectedId ? `Continue as ${profiles.find((profile) => profile.id === selectedId)?.name ?? "this profile"}` : "Choose a profile"}</button></div>
    </section>
  );
}

function AnswerContent({
  state,
  onOpenCitation,
  onAskAnother,
}: {
  readonly state: AnswerState;
  readonly onOpenCitation: (citation: Citation, opener: HTMLElement) => void;
  readonly onAskAnother: () => void;
}) {
  if (state.kind === "empty") {
    return <div className="empty-card"><span className="empty-mark" aria-hidden="true">?</span><div><h2>Choose a prepared question</h2><p>Select one of the samples above to see an answer tied to this profile’s fictional evidence.</p></div></div>;
  }
  if (state.kind === "loading") {
    return <div className="state-card" role="status" aria-busy="true"><span className="spinner" aria-hidden="true" /><div><h2>Checking permitted sources…</h2><p>No answer or citation appears until the response is ready.</p></div></div>;
  }
  if (state.kind === "error") {
    const message = SAFE_MESSAGES[state.error];
    return <div className="state-card state-card--error" role="alert"><span className="state-icon" aria-hidden="true">!</span><div><h2>{message.title}</h2><p>{message.body}</p><button className="button button--quiet button--small" type="button" onClick={onAskAnother}>Choose another question</button></div></div>;
  }
  if (state.kind === "insufficient") {
    return <div className="state-card state-card--warning" role="status"><span className="state-icon" aria-hidden="true">i</span><div>{state.response.mode === "retrieval_only" && <ProvenanceBadge mode={state.response.mode} />}<h2>Not enough evidence</h2><p>{state.response.answerText || "I can’t determine that from sources available to this demo profile."}</p><button className="button button--quiet button--small" type="button" onClick={onAskAnother}>Choose another question</button></div></div>;
  }
  if (state.kind === "conflict") {
    return (
      <section className="answer-card answer-card--conflict" aria-labelledby="conflict-title">
        <div className="answer-top"><span className="state-label state-label--warning">ACCESSIBLE SOURCES DISAGREE</span><ProvenanceBadge mode={state.response.mode} /></div>
        <h2 id="conflict-title">The sources disagree</h2>
        <p>{state.response.answerText || "The accessible sources disagree, so I can’t choose a supported answer."}</p>
        <CitationList citations={state.response.citations} claims={state.response.claims} onOpenCitation={onOpenCitation} />
      </section>
    );
  }
  return <AnswerView response={state.response} onOpenCitation={onOpenCitation} />;
}

function AnswerView({ response, onOpenCitation }: { readonly response: AnswerResponse; readonly onOpenCitation: (citation: Citation, opener: HTMLElement) => void }) {
  return (
    <section className="answer-card" aria-labelledby="answer-title">
      <div className="answer-top"><ProvenanceBadge mode={response.mode} /><span className="ready-label">Answer ready · {response.asOf}</span></div>
      <div className="answer-body">
        <p className="answer-kicker">Grounded answer</p>
        <h2 id="answer-title">Here’s what the accessible source says</h2>
        {response.claims.map((claim, index) => (
          <div className="answer-claim" key={`${claim.text}-${index}`}>
            <p>{claim.text}</p>
            <div className="inline-citations" aria-label="Sources for this claim">
              <span>Source{claim.citationIds.length === 1 ? "" : "s"}:</span>
              {claim.citationIds.map((id) => {
                const citation = response.citations.find((item) => item.citationId === id);
                if (!citation) return null;
                return <CitationLink key={id} citation={citation} onOpenCitation={onOpenCitation} />;
              })}
            </div>
          </div>
        ))}
      </div>
      <CitationList citations={response.citations} claims={response.claims} onOpenCitation={onOpenCitation} />
      <p className="answer-footnote">{response.mode === "prepared_demo"
        ? "Curated development sample; no model call was made."
        : response.mode === "retrieval_only"
          ? "The answer is a retrieval-stage abstention; no model call was made."
          : response.mode === "retrieved_excerpt"
            ? "A permitted source excerpt is shown verbatim; no model call was made."
            : "Live model answer returned and validated by the API."}</p>
    </section>
  );
}

function ProvenanceBadge({ mode }: { readonly mode: AnswerResponse["mode"] }) {
  if (mode === "prepared_demo") return <span className="prepared-label">PREPARED DEMO ANSWER · NOT GENERATED LIVE</span>;
  if (mode === "retrieval_only") return <span className="prepared-label">LIVE RETRIEVAL · MODEL NOT CALLED</span>;
  if (mode === "retrieved_excerpt") return <span className="prepared-label">RETRIEVED SOURCE EXCERPT · NO MODEL CALL</span>;
  return <span className="live-label live-label--answer">LIVE MODEL ANSWER · API VERIFIED</span>;
}

function CitationList({
  citations,
  claims,
  onOpenCitation,
}: {
  readonly citations: readonly Citation[];
  readonly claims: AnswerResponse["claims"];
  readonly onOpenCitation: (citation: Citation, opener: HTMLElement) => void;
}) {
  if (citations.length === 0) return null;
  const citedIds = new Set(claims.flatMap((claim) => claim.citationIds));
  return (
    <section className="citation-section" aria-labelledby="citations-title">
      <div className="citation-section-heading"><div><p className="eyebrow">Exact-version evidence</p><h3 id="citations-title">Citations</h3></div><span className="current-date-label">As of 2027-02-01</span></div>
      <div className="citation-grid">
        {citations.map((citation) => (
          <article className="citation-card" key={citation.citationId}>
            <p className="citation-kicker">{citedIds.has(citation.citationId) ? "Supports this answer" : "Accessible source"}</p>
            <h4>{citation.title}</h4>
            <p className="citation-meta"><strong>{citation.versionLabel}</strong> · Effective {citation.effectiveStart}<br />{citation.queryDateMode === "historical" ? `Historical for ${citation.asOf}` : `Current for ${FIXED_AS_OF}`}</p>
            <blockquote>{citation.passageExcerpt}</blockquote>
            <button className="button button--quiet button--small" type="button" onClick={(event) => onOpenCitation(citation, event.currentTarget)}>
              Open exact passage
            </button>
          </article>
        ))}
      </div>
    </section>
  );
}

function CitationLink({ citation, onOpenCitation }: { readonly citation: Citation; readonly onOpenCitation: (citation: Citation, opener: HTMLElement) => void }) {
  return <button className="citation-link" type="button" onClick={(event) => onOpenCitation(citation, event.currentTarget)}>{citation.title} {citation.versionLabel}</button>;
}

function EvidencePreviewDialog({
  dialogRef,
  closeButtonRef,
  state,
  onClose,
}: {
  readonly dialogRef: RefObject<HTMLDialogElement | null>;
  readonly closeButtonRef: RefObject<HTMLButtonElement | null>;
  readonly state: PreviewState;
  readonly onClose: () => void;
}) {
  let heading = "Checking source availability";
  let content: ReactNode = <p className="preview-loading" role="status">Rechecking access to this passage…</p>;
  if (state.kind === "ready") {
    heading = state.content.title;
    content = (
      <>
        <p className="preview-meta"><strong>{state.content.versionLabel}</strong> · Effective {state.content.effectiveStart}<br />{state.content.historical ? `Historical for ${state.content.asOf}` : `Current for ${FIXED_AS_OF}`}</p>
        <p className="preview-kicker">Cited passage</p>
        <blockquote className="preview-excerpt">{state.content.excerpt}</blockquote>
        <p className="preview-note">This exact-version preview is read-only. The server rechecks the selected demo profile and source status on every open.</p>
      </>
    );
  } else if (state.kind === "error") {
    const message = SAFE_MESSAGES[state.error];
    heading = message.title;
    content = <div className="preview-error" role="alert"><p>{message.body}</p><p>No source title, identifier, or excerpt is available.</p></div>;
  }
  return (
    <dialog
      ref={dialogRef}
      className="preview-dialog"
      aria-labelledby="preview-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        }
      }}
      onClose={() => onClose()}
    >
      <div className="preview-header">
        <div><p className="eyebrow">Exact-version preview</p><h2 id="preview-title">{heading}</h2></div>
        <button ref={closeButtonRef} className="icon-button" type="button" onClick={onClose} aria-label="Close passage preview">×</button>
      </div>
      <div className="preview-content">{content}</div>
    </dialog>
  );
}

function MethodologyPage({ capabilities, onBack }: { readonly capabilities: AnswerCapabilities; readonly onBack: () => void }) {
  return (
    <section className="page page--methodology" aria-labelledby="methodology-title">
      <div className="page-heading"><div><p className="eyebrow">A transparent demonstration</p><h1 id="methodology-title">How AccessLens works</h1><p className="page-intro">A plan for grounded answers over a fictional, permission-labeled document set.</p></div></div>
      <div className="notice"><span className="notice-icon" aria-hidden="true">i</span><p><strong>Synthetic corpus only.</strong> Names, policies, dates, and amounts are invented. The evaluation date is fixed at {FIXED_AS_OF}.</p></div>
      <div className="method-grid">
        <article className="method-card"><span className="prepared-label">PREPARED DEMO ANSWER · NOT GENERATED LIVE</span><h2>Prepared, no-key path</h2><p>Curated fictional examples let visitors follow the three journeys without a model key. Each fixture answer has its own clear provenance label.</p><p className="small-copy">In this frontend, fixtures are an explicit development adapter and simulate profile-specific outputs. They are not server access control or live retrieval.</p></article>
        <article className="method-card"><span className="live-label">LIVE MODEL ANSWER · FUTURE BACKEND PATH</span><h2>Optional live path</h2><p>{capabilities.liveAnswersAvailable
          ? "The backend reports live capability, but live question submission is not integrated in this frontend yet."
          : "Live answers are unavailable. The backend has not verified both an authoritative permission store and a live provider."}</p><p className="small-copy">Before a real live question: “Your question and permitted fictional passages will be sent to the configured model provider. Use fictional questions only; do not enter personal, confidential, or real company information.”</p></article>
      </div>
      <h2 className="section-title">What this interface demonstrates</h2>
      <ul className="method-list">
        <li>The same question can return a different prepared answer after the selected fictional profile changes.</li>
        <li>Each answer shows its provenance, exact document version, effective date, and cited passage.</li>
        <li>Insufficient, conflicting, stale, or unavailable evidence uses safe response states.</li>
        <li>Switching profiles clears the old answer, question state, citations, previews, and pending requests.</li>
      </ul>
      <div className="metric-note"><strong>Evaluation status: baseline not measured</strong>Performance and quality targets remain proposals. This frontend reports no retrieval, citation, faithfulness, abstention, latency, cost, or security results.</div>
      <h2 className="section-title">Limits</h2>
      <p className="small-copy">The profile selector is not authentication. Development fixture filtering is not an access-control boundary. The demo does not use real company information, protect sensitive documents, provide production multi-tenant guarantees, or certify compliance. Public uploads, administration, and conversation history are out of scope.</p>
      <button className="button" type="button" onClick={onBack}>Return to the demo</button>
    </section>
  );
}

function BoundaryCard({ title, children }: { readonly title: string; readonly children: ReactNode }) {
  return <div className="boundary-card"><span className="boundary-icon" aria-hidden="true" /><p><strong>{title}</strong><span>{children}</span></p></div>;
}

function initials(name: string): string {
  return name.split(/\s+/).map((part) => part[0]).join("").slice(0, 2).toUpperCase();
}
