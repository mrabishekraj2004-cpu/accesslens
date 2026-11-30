import { useState } from "react";
import type { FormEvent } from "react";
import "./workspace-walkthrough.css";

type Role = "admin" | "member";
type Version = "v1" | "v2";
type Result = Version | "insufficient" | "index_not_ready" | null;
type EventItem = { action: string; actor: string; time: string };
type IndexReadiness = "ready" | "stale" | "failed";

const EVALUATION_DATE = "2027-02-01";
const REVISION_DATE = "2027-02-01";
const RECOVERY_RUN = "https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46062968619";
const RECOVERY_CASE_STUDY = "https://github.com/mrabishekraj2004-cpu/accesslens/blob/6d72808cfbadaeec65d00d6ffc29a031782da500/docs/architecture-case-study.md";

const seedEvents: EventItem[] = [
  { action: "Travel Policy v1 published · effective 2027-01-01", actor: "Amina Cole", time: "2027-01-15 · 09:18 UTC" },
];

export function WorkspaceWalkthrough({ onExit }: { onExit: () => void }) {
  const [role, setRole] = useState<Role>("admin");
  const [memberJoined, setMemberJoined] = useState(false);
  const [inviteIssued, setInviteIssued] = useState(false);
  const [draftOpen, setDraftOpen] = useState(false);
  const [draftAmount, setDraftAmount] = useState("80");
  const [effectiveDate, setEffectiveDate] = useState(REVISION_DATE);
  const [publishedV2, setPublishedV2] = useState(false);
  const [memberV1Grant, setMemberV1Grant] = useState(true);
  const [memberV2Grant, setMemberV2Grant] = useState(false);
  const [grantV2ToMember, setGrantV2ToMember] = useState(true);
  const [asOf, setAsOf] = useState(EVALUATION_DATE);
  const [answer, setAnswer] = useState<Result>(null);
  const [preview, setPreview] = useState<Version | "unavailable" | null>(null);
  const [savedCitation, setSavedCitation] = useState<Version | null>(null);
  const [notice, setNotice] = useState("");
  const [events, setEvents] = useState<EventItem[]>(seedEvents);
  const [indexReadiness, setIndexReadiness] = useState<IndexReadiness>("ready");
  const [activeGeneration, setActiveGeneration] = useState(7);
  const [requiredGeneration, setRequiredGeneration] = useState(7);

  const isAdmin = role === "admin";
  const currentVersion: Version = publishedV2 && asOf >= effectiveDate ? "v2" : "v1";
  const canSeeV1 = isAdmin || (memberJoined && memberV1Grant);
  const canSeeV2 = isAdmin || (memberJoined && publishedV2 && memberV2Grant);
  const versionLabel = (version: Version) => version === "v1" ? "Version 1.0" : "Version 2.0";
  const versionEffective = (version: Version) => version === "v1" ? "2027-01-01" : effectiveDate;
  const mealAmount = (version: Version) => version === "v1" ? "55" : draftAmount;

  function markIndexStale() {
    setRequiredGeneration((generation) => generation + 1);
    setIndexReadiness("stale");
  }

  function switchRole(next: Role) {
    if (next === role) return;
    let joinedNow = false;
    if (next === "member" && !memberJoined) {
      setNotice(inviteIssued
        ? "Sam joined with the sample invite. This is a local walkthrough state, not a real account."
        : "Amina must issue a workspace invite before Sam can join.");
      if (!inviteIssued) return;
      setMemberJoined(true);
      joinedNow = true;
    }
    setRole(next);
    setAnswer(null);
    setPreview(null);
    setNotice(joinedNow
      ? "Sam joined with the sample invite. This is a local walkthrough state, not a real account."
      : next === "admin"
        ? "Admin view selected. The previous member answer and preview were cleared."
        : "Member view selected. The previous admin answer and preview were cleared.");
  }

  function issueInvite() {
    setInviteIssued(true);
    setEvents((items) => [...items, {
      action: "One-use member invite created",
      actor: "Amina Cole",
      time: "2027-02-01 · 09:24 UTC",
    }]);
    setNotice("Sample invite NORTHSTAR-DEMO is ready. It is fictional and is not sent anywhere.");
  }

  function joinMember() {
    if (!inviteIssued) return;
    setMemberJoined(true);
    setRole("member");
    setAnswer(null);
    setPreview(null);
    setNotice("Sam joined the sample workspace as a member. The role switch is simulated locally.");
  }

  function publishRevision(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPublishedV2(true);
    setMemberV2Grant(grantV2ToMember);
    setDraftOpen(false);
    setAnswer(null);
    setPreview(null);
    setEvents((items) => [...items, {
      action: `Travel Policy v2 published · effective ${effectiveDate}${grantV2ToMember ? " · access granted to Sam" : ""}`,
      actor: "Amina Cole",
      time: "2027-02-01 · 09:31 UTC",
    }]);
    markIndexStale();
    setNotice("Version 2 is published in this simulation. Current questions now use it when the selected date is on or after its effective date.");
  }

  function revokeOldGrant() {
    setMemberV1Grant(false);
    setEvents((items) => [...items, {
      action: "Sam’s grant to Travel Policy v1 revoked",
      actor: "Amina Cole",
      time: "2027-02-01 · 09:42 UTC",
    }]);
    setAnswer(null);
    setPreview(null);
    markIndexStale();
    setNotice("The v1 grant is revoked in this simulation. The next member request will be checked again.");
  }

  function askPolicy() {
    setPreview(null);
    if (indexReadiness !== "ready") {
      setAnswer("index_not_ready");
      return;
    }
    const selectedVersion = currentVersion;
    if (!isAdmin && (selectedVersion === "v1" ? !memberV1Grant : !memberV2Grant)) {
      setAnswer("insufficient");
      return;
    }
    setAnswer(selectedVersion);
    setSavedCitation(selectedVersion);
    setNotice("");
  }

  function openCitation(version: Version) {
    if (!isAdmin && (version === "v1" ? !memberV1Grant : !memberV2Grant)) {
      setAnswer(null);
      setPreview("unavailable");
      setNotice("Access changed. The citation is no longer available to this member, so the previous answer was cleared from view.");
      return;
    }
    setPreview(version);
    setNotice("");
  }

  function simulateRefreshFailure() {
    setIndexReadiness("failed");
    setAnswer(null);
    setPreview(null);
    setEvents((items) => [...items, {
      action: "Search index refresh failed · simulated drill",
      actor: "AccessLens recovery drill",
      time: "2027-02-01 · 09:43 UTC",
    }]);
    setNotice("The refresh failed in this browser-only simulation. Answers remain paused; the permission change is not rolled back.");
  }

  function retrySafeRebuild() {
    setActiveGeneration(requiredGeneration);
    setIndexReadiness("ready");
    setAnswer(null);
    setPreview(null);
    setEvents((items) => [...items, {
      action: `Search generation ${requiredGeneration} rebuilt and activated`,
      actor: "Amina Cole",
      time: "2027-02-01 · 09:44 UTC",
    }]);
    setNotice("The required generation is ready in this simulation. The next question still rechecks current grants.");
  }

  function changeDate(value: string) {
    setAsOf(value);
    setAnswer(null);
    setPreview(null);
    setNotice("");
  }

  function reset() {
    setRole("admin");
    setMemberJoined(false);
    setInviteIssued(false);
    setDraftOpen(false);
    setDraftAmount("80");
    setEffectiveDate(REVISION_DATE);
    setPublishedV2(false);
    setMemberV1Grant(true);
    setMemberV2Grant(false);
    setGrantV2ToMember(true);
    setAsOf(EVALUATION_DATE);
    setAnswer(null);
    setPreview(null);
    setSavedCitation(null);
    setEvents(seedEvents);
    setIndexReadiness("ready");
    setActiveGeneration(7);
    setRequiredGeneration(7);
    setNotice("Walkthrough reset to its fictional starting state.");
  }

  return (
    <section className="workspace-tour page" aria-labelledby="workspace-tour-title">
      <div className="workspace-tour__topline">
        <button className="workspace-tour__back" type="button" onClick={onExit}>Back to AccessLens</button>
        <span className="workspace-tour__badge">SIMULATED WORKSPACE · NO SERVICE CONNECTED</span>
      </div>

      <header className="workspace-tour__intro">
        <p className="eyebrow">Northstar Robotics · test workspace preview</p>
        <h1 id="workspace-tour-title">A policy changes. Access changes with it.</h1>
        <p>Walk through joining a workspace, publishing a dated policy, asking about an earlier version, and revoking an old grant. Every action here stays in this browser session.</p>
      </header>

      <div className="workspace-tour__disclaimer" role="note">
        <strong>Preview only.</strong> This walkthrough uses fictional users and local state. It does not create accounts, call the AccessLens API, write to PostgreSQL, contact an identity provider, or call a model.
      </div>

      <div className="workspace-tour__role-row">
        <div>
          <span className="workspace-tour__label">Scenario identity</span>
          <div className="workspace-tour__role-switch" role="group" aria-label="Choose a simulated workspace role">
            <button type="button" aria-pressed={isAdmin} onClick={() => switchRole("admin")}>Amina Cole <span>Admin</span></button>
            <button type="button" aria-pressed={!isAdmin} onClick={() => switchRole("member")}>Sam Rivera <span>Member</span></button>
          </div>
        </div>
        <div className="workspace-tour__role-note">
          <strong>{isAdmin ? "Admin permissions" : "Member permissions"}</strong>
          <span>{isAdmin ? "Draft and publish policies, issue invites, and change grants." : "Ask questions and open versions while the grant is active."}</span>
        </div>
      </div>

      {notice && <p className="workspace-tour__notice" role="status" aria-live="polite">{notice}</p>}

      <div className="workspace-tour__layout">
        <div className="workspace-tour__main">
          <section className="workspace-tour__card" aria-labelledby="policy-heading">
            <div className="workspace-tour__card-head">
              <div><p className="eyebrow">Policy history</p><h2 id="policy-heading">Travel Policy</h2></div>
              <span className="workspace-tour__simulation-tag">LOCAL WALKTHROUGH</span>
            </div>
            {(canSeeV1 || canSeeV2) ? <div className="workspace-tour__versions">
              {canSeeV1 && <article className="workspace-tour__version">
                <div><strong>Version 1.0</strong><span className="workspace-tour__version-status">Published</span></div>
                <p>Meal allowance: $55 per day</p>
                <small>Effective 2027-01-01 · {memberJoined && memberV1Grant ? "Sam has access" : memberJoined ? "Sam’s access revoked" : "Member invite not accepted"}</small>
              </article>}
              {canSeeV2 && <article className={`workspace-tour__version${publishedV2 ? " is-published" : ""}`}>
                <div><strong>Version 2.0</strong><span className="workspace-tour__version-status">{publishedV2 ? "Published" : "Not published"}</span></div>
                <p>Meal allowance: ${draftAmount} per day</p>
                <small>Effective {effectiveDate}{publishedV2 ? " · current for the evaluation date" : " · draft not visible to members"}</small>
              </article>}
            </div> : <p className="workspace-tour__no-evidence">No policy versions are currently available to this member.</p>}

            {isAdmin && (
              <div className="workspace-tour__admin-actions">
                {!inviteIssued ? (
                  <div className="workspace-tour__action-row">
                    <div><strong>Invite a member</strong><span>Creates a fictional one-use invite for this walkthrough.</span></div>
                    <button className="button button--secondary button--small" type="button" onClick={issueInvite}>Create sample invite</button>
                  </div>
                ) : !memberJoined ? (
                  <div className="workspace-tour__action-row">
                    <div><strong>Invite ready · NORTHSTAR-DEMO</strong><span>Switch to Sam to simulate joining with this invite.</span></div>
                    <button className="button button--secondary button--small" type="button" onClick={joinMember}>Join as Sam</button>
                  </div>
                ) : null}

                {!publishedV2 && !draftOpen && (
                  <div className="workspace-tour__action-row">
                    <div><strong>Revise the policy</strong><span>Create a draft before it becomes visible to members.</span></div>
                    <button className="button button--secondary button--small" type="button" onClick={() => setDraftOpen(true)}>Draft version 2</button>
                  </div>
                )}
                {draftOpen && (
                  <form className="workspace-tour__draft" onSubmit={publishRevision}>
                    <div className="workspace-tour__draft-title"><strong>Draft version 2.0</strong><span>Changes remain a draft until you publish.</span></div>
                    <label>Meal allowance per day
                      <span className="workspace-tour__money-input"><span aria-hidden="true">$</span><input inputMode="numeric" pattern="[0-9]*" minLength={1} maxLength={4} value={draftAmount} onChange={(event) => setDraftAmount(event.target.value.replace(/\D/g, "").slice(0, 4))} required aria-label="Meal allowance per day in dollars" /></span>
                    </label>
                    <label>Effective date<input type="date" value={effectiveDate} onChange={(event) => setEffectiveDate(event.target.value)} required /></label>
                    <label className="workspace-tour__grant-choice"><input type="checkbox" checked={grantV2ToMember} onChange={(event) => setGrantV2ToMember(event.target.checked)} /><span>Grant Sam access to version 2</span></label>
                    <div className="workspace-tour__draft-actions"><button className="button button--secondary button--small" type="button" onClick={() => setDraftOpen(false)}>Discard draft</button><button className="button button--small" type="submit" disabled={!draftAmount || !effectiveDate}>Publish version 2</button></div>
                  </form>
                )}

                {memberJoined && memberV1Grant && (
                  <div className="workspace-tour__action-row workspace-tour__action-row--revoke">
                    <div><strong>Sam’s v1 grant is active</strong><span>Revocation will block new reads of v1 on the next request.</span></div>
                    <button className="button button--danger button--small" type="button" onClick={revokeOldGrant}>Revoke v1 access</button>
                  </div>
                )}
                {memberJoined && !memberV1Grant && <p className="workspace-tour__revoked-note">Sam’s grant to Version 1.0 is revoked. Version 2 access remains separate.</p>}
              </div>
            )}
          </section>

          <section className="workspace-tour__card" aria-labelledby="question-heading">
            <div className="workspace-tour__card-head">
              <div><p className="eyebrow">Ask the policy</p><h2 id="question-heading">Which meal allowance applies?</h2></div>
              <span className="workspace-tour__prepared-tag">PREPARED RESULT</span>
            </div>
            <p className="workspace-tour__card-copy">The selected date determines the applicable published version. Permission is checked again when a citation opens.</p>
            <div className="workspace-tour__ask-row">
              <label>Answer as of
                <input type="date" value={asOf} onChange={(event) => changeDate(event.target.value)} />
              </label>
              <button className="button" type="button" onClick={askPolicy}>Ask as {isAdmin ? "Amina" : "Sam"}</button>
            </div>

            {(answer === "v1" || answer === "v2") && (
              <div className="workspace-tour__answer" aria-live="polite">
                <div className="workspace-tour__answer-meta"><span>Prepared walkthrough answer · no model call</span><span>{versionLabel(answer)} · effective {versionEffective(answer)}</span></div>
                <p>The meal allowance is <strong>${mealAmount(answer)} per day</strong>.</p>
                <button className="workspace-tour__citation" type="button" onClick={() => openCitation(answer)}>
                  <span><strong>Travel Policy · {versionLabel(answer)}</strong><small>Exact version · effective {versionEffective(answer)}</small></span>
                  <span aria-hidden="true">Open passage</span>
                </button>
              </div>
            )}
            {answer === "insufficient" && (
              <div className="workspace-tour__blocked" role="status"><strong>Not enough accessible evidence</strong><span>No permitted version is available for that date. The response includes no restricted document details.</span></div>
            )}
            {answer === "index_not_ready" && (
              <div className="workspace-tour__blocked workspace-tour__blocked--index" role="status"><strong>Answers paused while the search index is stale</strong><span>No answer or document text was returned. Check index readiness and retry after a safe rebuild.</span></div>
            )}
            {savedCitation && (
              <div className="workspace-tour__saved-link">
                <span>Saved citation handle from an earlier question</span>
                <button type="button" onClick={() => openCitation(savedCitation)}>Recheck earlier citation</button>
              </div>
            )}
            {preview === "unavailable" && (
              <div className="workspace-tour__blocked" role="alert"><strong>Source no longer available</strong><span>Access changed. The previous answer was cleared after the citation check. No document title or passage is shown.</span></div>
            )}
            {preview && preview !== "unavailable" && (
              <div className="workspace-tour__passage" role="region" aria-label="Exact-version passage">
                <div className="workspace-tour__passage-head"><div><span className="eyebrow">Read-only source preview</span><strong>Travel Policy · {versionLabel(preview)}</strong></div><button type="button" aria-label="Close passage preview" onClick={() => setPreview(null)}>Close</button></div>
                <p>For fictional Northstar Robotics business travel, the meal allowance is <strong>${mealAmount(preview)} per day</strong>.</p>
                <small>Effective {versionEffective(preview)} · this passage is fictional walkthrough content.</small>
              </div>
            )}
          </section>
        </div>

        <aside className="workspace-tour__aside">
          <section className="workspace-tour__card workspace-tour__provider">
            <p className="eyebrow">Live answers</p><h2>Not connected</h2>
            <p>This preview makes no model calls. The repository’s provider path remains disabled until configured and verified.</p>
            <span className="workspace-tour__status-pill">Provider status · unavailable here</span>
          </section>
          <section className="workspace-tour__card">
            <div className="workspace-tour__card-head"><div><p className="eyebrow">Audit trail</p><h2>Who changed what</h2></div></div>
            <ol className="workspace-tour__events">
              {events.slice().reverse().map((item, index) => <li key={`${item.action}-${index}`}><strong>{item.action}</strong><span>{item.actor} · {item.time}</span></li>)}
            </ol>
          </section>
          <section className="workspace-tour__card workspace-tour__eval">
            <p className="eyebrow">Evaluation</p><h2>Live results not run</h2>
            <p>Four fictional cases are defined for support, conflict, unsupported claims, and inaccessible evidence.</p>
            <dl><div><dt>Citation accuracy</dt><dd>Not measured</dd></div><div><dt>Abstention accuracy</dt><dd>Not measured</dd></div><div><dt>Latency</dt><dd>Not measured</dd></div></dl>
          </section>
          <section className="workspace-tour__card workspace-tour__index" aria-labelledby="index-readiness-title">
            <div className="workspace-tour__card-head">
              <div><p className="eyebrow">Recovery drill</p><h2 id="index-readiness-title">Search index</h2></div>
              <span className={`workspace-tour__index-state is-${indexReadiness}`}>{indexReadiness}</span>
            </div>
            <p className="workspace-tour__index-copy">
              {indexReadiness === "ready"
                ? `Generation ${activeGeneration} is active. Permission and version changes still require current checks.`
                : indexReadiness === "stale"
                  ? `Generation ${activeGeneration} is behind required generation ${requiredGeneration}. Answers pause until refresh succeeds.`
                  : `Refresh failed. Generation ${activeGeneration} stays inactive; answers remain paused until retry succeeds.`}
            </p>
            {indexReadiness === "stale" && <button className="button button--secondary button--small workspace-tour__index-action" type="button" onClick={simulateRefreshFailure}>Simulate refresh failure</button>}
            {indexReadiness === "failed" && <button className="button button--small workspace-tour__index-action" type="button" onClick={retrySafeRebuild}>Retry safe rebuild</button>}
            <div className="workspace-tour__index-evidence">
              <span>Hosted drill: 33.721 ms test-driver interval · not production downtime</span>
              <a href={RECOVERY_RUN} target="_blank" rel="noreferrer">Passing PostgreSQL run</a>
              <a href={RECOVERY_CASE_STUDY} target="_blank" rel="noreferrer">Architecture decision</a>
            </div>
            <p className="workspace-tour__index-note">Local simulation only. No database index is changed by these controls.</p>
          </section>
        </aside>
      </div>

      <footer className="workspace-tour__footer">
        <p>Fictional walkthrough · Fixed synthetic evaluation date {EVALUATION_DATE}</p>
        <button type="button" onClick={reset}>Reset walkthrough</button>
      </footer>
    </section>
  );
}
