# Authenticated workspace and live evaluation

AccessLens keeps the fictional profile switcher public. The separate authenticated workspace uses an OIDC session and PostgreSQL membership. The browser holds an opaque, HTTP-only session token; PostgreSQL stores only its hash. The API derives the user from that server-side session and loads the role from workspace membership on each protected request; `X-Demo-Profile` is ignored on these routes.

## Sign-in and workspace setup

The API uses the OIDC authorization-code flow with PKCE, signed state, and verified UserInfo claims. AccessLens does not accept or store a local password. A first verified sign-in creates an AccessLens user keyed by the provider issuer and stable subject. A person joins with an invite issued by an admin; the invite chooses `admin` or `member` on the server.

Required API settings are listed in [.env.example](../.env.example). Use the restricted `accesslens_runtime` DSN for `ACCESSLENS_DATABASE_URL`; use `accesslens_migrator` only for migrations and the one-time bootstrap command. `ACCESSLENS_COOKIE_SECURE=true` is required behind HTTPS. For local HTTP development, `false` is appropriate only on a loopback environment.

PostgreSQL mode also requires a random `ACCESSLENS_RATE_LIMIT_SECRET` with at least 32 bytes. Keep the same secret across API replicas so the shared rate limit works across workers. The database stores only an HMAC digest of the client address and prunes inactive buckets after 24 hours. The app limits questions to 5 per 10 seconds and 20 per minute per address. Behind a reverse proxy, configure the ASGI server to trust forwarded client addresses only from that proxy. Keep the frontend and API on the same site for the current `SameSite=Lax` session cookies, and keep `Secure` enabled on HTTPS.

After running the PostgreSQL bootstrap and migrations, create a workspace and one-use admin invite:

```bash
ACCESSLENS_MIGRATION_DSN='postgresql://accesslens_migrator:…@localhost/accesslens' \
  uv run --project backend python -m accesslens.maintainer bootstrap-workspace \
  --name 'Northstar Robotics' --slug northstar-robotics
```

Copy the printed invite code to the intended first admin. It is stored only as a hash. After joining, an admin can create one-use member or admin invites, draft a policy version, publish it with an effective date and version-specific grants, and revoke a grant. Audit events record the actor and server timestamp.

## Version and revocation walkthrough

1. Sign in through the configured OIDC provider and join the workspace with the admin invite.
2. Invite a member and have them join with their own signed-in account.
3. As admin, draft and publish a policy (for example, `v1`, effective `2026-01-01`), granting the member access.
4. As the member, ask a question and open its exact-version citation.
5. Publish `v2` with a later effective date and a changed fictional rule. Current questions use `v2` by default.
6. Set an earlier policy date on the question or document screen. Access is still checked against the member's current grant before `v1` can be returned.
7. Revoke the member's `v1` grant. The next list, question, full-version view, and citation-preview request is rechecked and denied. The UI clears a cached answer after a denied citation check.
8. Review the audit log for `version_published` and `grant_revoked` with actor and time.

## Index failure and recovery walkthrough

Policy publication and grant changes invalidate the workspace's lexical search generation in the same transaction as the authoritative policy change. The existing generation is no longer eligible. Members receive a generic `INDEX_NOT_READY` response until an admin builds and activates the required generation. Admins can inspect required/active generation and the safe failure code under **Search index readiness**. The rebuild is transactional: partial index writes roll back, failure status is recorded separately without indexing error text, and retry only marks ready after count validation and activation.

The CI recovery drill uses a test-only PostgreSQL trigger to make the generation insert fail immediately after a member grant is revoked. It checks that answers stay paused, status becomes `failed`, the audit records `index_refresh_failed`, and a safe retry succeeds after the injected trigger is removed. It then confirms that neither search nor the exact old citation returns the revoked content. The report records the CI test-driver interval from the first stale-state check through successful retry. This interval includes the injected failure and recovery attempt; it is not production downtime or an SLO. See the [passing workflow](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46062968619) and [recovery report](https://github.com/mrabishekraj2004-cpu/accesslens/actions/runs/46062968619/artifacts/15229069941): the measured interval was 33.721 ms.

Revocation cannot make a person forget text they already viewed or erase a browser screenshot. It does prevent new authorized API reads and removes the previous citation path on the next request.

## Live answers

With no verified provider, an authenticated question can return one passage from the caller's authorized retrieval results verbatim as `mode: retrieved_excerpt`. This is a source excerpt, not a generated or paraphrased answer. If retrieval finds no accessible passage, the API returns `mode: retrieval_only` with an abstention and no citation. Both paths recheck current access before returning.

When configured, the OpenAI Responses API adapter sends only passages returned by authorized retrieval. It uses structured output, does not store provider responses (`store: false`), validates cited IDs against the retrieved allowlist, applies timeouts, and performs a final access recheck. Live answering is off unless an API key and model are configured and `ACCESSLENS_LIVE_MODEL_VERIFIED=true`. Public-demo live answering has its separate opt-in `ACCESSLENS_PUBLIC_DEMO_LIVE_ENABLED=true`. Do not set either flag until provider output, usage, privacy, and access-change checks have passed. No key is included in the repository.

The PostgreSQL/browser CI lifecycle test uses only the no-key excerpt path. It authenticates three session records in the test database, has an admin publish an effective-dated v1 and v2 with different member grants, checks the members' historical/current answers, and reopens the v1 citation after its grant is revoked. It does not claim genuine model quality or external OIDC-provider verification.

## Repeatable synthetic evaluation

Dataset: [live-cases-v1.json](../backend/data/evaluation/live-cases-v1.json). It includes a supported answer, conflicting accessible policies, an unsupported payment-date question, and an inaccessible-only question. Inaccessible evidence is labeled for the runner but is excluded from model context. The dataset uses fictional text and the fixed evaluation date `2027-02-01`.

Record a dataset/commit manifest without a model request:

```bash
uv run --project backend python -m accesslens.evaluate_live \
  --manifest-only --commit <full-commit-sha> \
  --output artifacts/accesslens-evaluation.json
```

When a provider key and model are authorized, omit `--manifest-only` and run the same command. Optional per-million-token rate settings produce a cost estimate; otherwise cost is `null`. The JSON reports the dataset SHA-256, commit SHA, case-level expected/predicted status and citation IDs, exact citation-set accuracy, abstention accuracy, p50/p95 latency, and optional cost. It does not include answer text or evidence excerpts.

The normal GitHub workflow stores a no-provider manifest per commit. A live evaluation requires manually dispatching the workflow with `run_live_evaluation=true` and configuring its repository secret and model variable. CI uploads the resulting JSON as `accesslens-evaluation-<commit-sha>`. This synthetic set is a prompt and citation-contract check; it is not a statistically adequate quality evaluation, semantic faithfulness adjudication, or retrieval-recall test. `answer_term_match_rate` is a simple phrase check and must not be described as a faithfulness score.

The PostgreSQL workflow also runs `backend/accesslens/evaluate_retrieval.py`. It loads labels as `accesslens_eval_runner`, runs the real hybrid retrieval query as `accesslens_runtime`, applies the same evidence threshold, rechecks citations, and reports gold-citation recall@5, retrieval abstention accuracy, forbidden-version candidates, and retrieval latency. This B0 run makes no model calls; it does not measure generated-answer support. Its JSON artifact is tied to the commit and a canonical dataset hash.

## What remains configuration-dependent

No OIDC issuer, client credentials, database credential, or model key is committed. The repository contains implementation and tests, but real sign-in and live answering remain unavailable until an operator supplies those settings. PostgreSQL integration tests and browser CI are the evidence for the database boundary; local fake-backed tests alone do not prove RLS.
