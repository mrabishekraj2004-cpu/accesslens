# Production deployment readiness

## Current deployment status

The public Vercel URL is a static fictional-data preview. It does not run the FastAPI service or connect to PostgreSQL, OIDC, or a model provider. The authenticated application is exercised in GitHub Actions against ephemeral PostgreSQL and browser test services. No production API or database deployment is claimed.

## Required services

1. **Frontend and API:** deploy the React build and FastAPI service under the same site origin, or under a custom domain arrangement that keeps browser session cookies same-site. The current session and CSRF cookies use `SameSite=Lax`; a cross-site browser API deployment needs an explicit cookie and CSRF design, followed by browser verification.
2. **PostgreSQL:** provision a project-specific PostgreSQL 15+ instance with pgvector 0.8+. Run `backend/sql/bootstrap_database.sql` as a database administrator, migrations as `accesslens_migrator`, and API requests as `accesslens_runtime`. Never point the application at a personal or unrelated database.
3. **OIDC:** create an OIDC client with the deployed callback URL `/api/v1/auth/callback`. Set issuer, client ID, client secret, redirect URI, and a random state secret in the API host. Keep credentials server-side. Verify login, logout, workspace join, role enforcement, and session revocation in the deployed browser.
4. **Live model provider:** add the server-side provider key and model only after selecting a cost limit. Run the retrieval-path synthetic evaluation, then the provider evaluation. Set `ACCESSLENS_LIVE_MODEL_VERIFIED=true` only after inspecting the resulting citation, abstention, latency, and usage report. Keep public-demo live answering disabled unless it is intentionally budgeted.

## API environment

Set these values in the API host's secret store:

| Variable | Production requirement |
|---|---|
| `ACCESSLENS_BACKEND_MODE` | `postgres` |
| `ACCESSLENS_DATABASE_URL` | Restricted `accesslens_runtime` connection string |
| `ACCESSLENS_MIGRATION_DSN` | `accesslens_migrator`; use only for bootstrap and migrations |
| `ACCESSLENS_FRONTEND_ORIGIN` | Exact HTTPS browser origin |
| `ACCESSLENS_RATE_LIMIT_SECRET` | Random secret with at least 32 bytes; identical across API replicas |
| `ACCESSLENS_COOKIE_SECURE` | `true` |
| `ACCESSLENS_OIDC_ISSUER` | Exact HTTPS OIDC issuer |
| `ACCESSLENS_OIDC_CLIENT_ID` | OIDC client ID |
| `ACCESSLENS_OIDC_CLIENT_SECRET` | Secret-store value, never a public build variable |
| `ACCESSLENS_OIDC_REDIRECT_URI` | Exact HTTPS callback URL registered with the provider |
| `ACCESSLENS_OIDC_STATE_SECRET` | Random signing secret, 32 bytes or more |

Generate random values locally with `python -c 'import secrets; print(secrets.token_urlsafe(32))'`. Do not commit generated values or paste them into a public issue. The shared rate limiter stores only a keyed digest of the client address and removes inactive buckets after 24 hours. Configure the ASGI server to trust forwarded client addresses only from the known proxy; AccessLens does not trust arbitrary `X-Forwarded-For` headers.

For live provider calls, configure `ACCESSLENS_OPENAI_API_KEY`, `ACCESSLENS_OPENAI_MODEL`, evaluation input/output rates, `ACCESSLENS_EVAL_MAX_COST_USD`, and the verification flag only after the provider configuration is tested. The opt-in runner requires pricing and a spending ceiling, then rejects a worst-case token estimate above that ceiling before sending a request. Keep all model credentials server-side.

## Release verification

1. Apply migrations and seed the fictional dataset twice. Confirm the second seed is a no-op.
2. Run `python -m accesslens.evaluate_retrieval` with the restricted runtime DSN and evaluation-role DSN. Review gold-citation recall, abstention classification, forbidden-version candidates, and retrieval latency. Use `--include-live-model` only after setting and reviewing the explicit provider cost ceiling; that mode uses the same PostgreSQL retrieval and permission-check path as the API.
3. Run the PostgreSQL RLS suite and Playwright against the deployed API. Confirm profile/workspace separation, exact-version citations, revocation on the next request, and stale-index recovery.
4. Complete a real OIDC browser sign-in and verify admin/member permissions.
5. If live answers are enabled, dispatch the opt-in workflow and inspect both reports: PostgreSQL retrieval followed by generation, and isolated synthetic conflict cases. Review the commit, dataset hash, citation-set agreement, abstention accuracy, p95 latency, and estimated cost. Citation-set agreement and lexical answer-term checks are not expert semantic support review.
6. Verify the public demo and authenticated workspace in desktop and mobile browsers. Preserve screenshots and recordings at a permanent portfolio URL instead of relying only on expiring Actions artifacts.

## Remaining operator inputs

This repository does not contain a Vercel deployment credential, an AccessLens-specific managed database project, an OIDC client, or a model key. The connected Supabase account currently lists a different, inactive project; it is not used by AccessLens. Deployment requires selecting the organization and host for a new project, configuring the OIDC provider, and choosing an approved model provider and spending limit. No resources or provider calls were created by this repository update.
