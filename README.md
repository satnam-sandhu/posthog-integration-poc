# PostHog Connect POC

OAuth-connect to PostHog and **store the credentials** you will need later. This app does **not** fetch product analytics data (insights/queries).

Deep dive (CIMD, APIs, local vs prod, secrets): [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md)  
PostHog: [OAuth integration](https://posthog.com/docs/api/oauth)

## POC scope (in / out)

| In scope | Out of scope |
| --- | --- |
| OAuth authorize + callback (CIMD + PKCE) | Calling PostHog to fetch insights/events/dashboards |
| Store `pha_` (API access) | Building product analytics UI |
| Store `phr_` (refresh) | Showing live PostHog data in this app |
| Store `phc_` (instrumentation) per project | Multi-tenant auth (demo tenant only) |
| Reveal masked/full keys for testing | Production hardening (see gaps below) |

**Why store API tokens if we don’t fetch data here?**  
So the production app can later: instrument with `phc_`, call REST with `pha_`, renew with `phr_` — without inventing a second connect flow.

| Stored | Used later for |
| --- | --- |
| `pha_` access | Call PostHog REST APIs |
| `phr_` refresh | Renew `pha_` without asking the user again |
| `phc_` project API key | Instrument apps / capture events (SDK) |

## What this POC proves

1. User clicks **Connect PostHog** → OAuth consent.  
2. Callback stores encrypted **`pha_` + `phr_`**.  
3. App syncs projects → stores encrypted **`phc_`**.  
4. UI shows connection + can reveal instrumentation key.  
5. Code includes `get_valid_access_token()` (refresh-as-needed) for **future** API clients — unused by a “fetch data” UI here.

## Architecture

```
Browser ──► GET /api/oauth/start
              │  create state + PKCE verifier (SQLite)
              ▼
         PostHog authorize (oauth.posthog.com)
              │  PostHog fetches CIMD at {APP_BASE_URL}/oauth-client
              │  user consents
              ▼
         GET /oauth/callback?code&state
              │  exchange code → pha_/phr_
              │  GET /api/projects/ → phc_ per project
              │  encrypt + persist
              ▼
         UI: connection status + reveal instrumentation key
```

### Repo map

```
app/
  main.py                 FastAPI entry
  config.py               Settings (.env) + hardcoded OAUTH_SCOPES
  db.py                   SQLite schema + init
  crypto.py               Encrypt/decrypt at rest
  oauth_pkce.py           PKCE helpers
  routers/oauth.py        CIMD + start + callback
  routers/connection.py   Status / reveal key / disconnect
  services/posthog_oauth.py   OAuth + project HTTP
  services/connections.py     Orchestration + persistence + refresh helper
static/index.html         Minimal UI
docs/CONNECT_FLOW.md      Deep reference (CIMD, secrets, prod)
```

### Tables (SQLite)

| Table | Role |
| --- | --- |
| `tenants` | App tenancy (POC: one demo tenant) |
| `oauth_states` | One-time CSRF `state` + PKCE `code_verifier` |
| `posthog_connections` | Org/region/host/status metadata |
| `oauth_credentials` | Encrypted `pha_` + `phr_` |
| `posthog_projects` | Project rows + encrypted `phc_` |

## Critical: POC limitations

| # | Limitation | Porting action |
| --- | --- | --- |
| 1 | **No AuthN/AuthZ** on connection / instrumentation APIs | Real session; tenant scope; audit reveals |
| 2 | Tunnel URL is public | Don’t leave connected overnight on a shared tunnel |
| 3 | Single `DEFAULT_TENANT_ID` | Real tenant/workspace from your auth |
| 4 | Disconnect = local delete only | Revoke at PostHog if available; re-auth UX |
| 5 | No refresh lock / `needs_reauth` | Serialize refresh; handle `invalid_grant` |
| 6 | Fernet key in `.env` | Secrets manager → KMS |
| 7 | SQLite | Postgres |
| 8 | Run from repo root | Package `static/` if you install as a wheel |

**POC only:** connection APIs have **no login**. A public tunnel can expose project API keys.

Secrets design: [docs/CONNECT_FLOW.md — secrets](docs/CONNECT_FLOW.md#handling--storing-secrets-in-production).

## Setup / local run

```bash
uv sync
cp .env.example .env
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste into TOKEN_ENCRYPTION_KEY

uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
cloudflared tunnel --url http://127.0.0.1:8000
```

1. Set `APP_BASE_URL=https://….trycloudflare.com` (no trailing slash)  
2. **Restart uvicorn** after `.env` edits  
3. Open the **tunnel** URL → **Connect PostHog**  
4. `curl -sS "$APP_BASE_URL/oauth-client" | uv run python -m json.tool`

`ALLOW_LOCALHOST_REDIRECTS=true` only for local DX. **`false` in prod.**

`client_id` in the CIMD JSON must equal `$APP_BASE_URL/oauth-client`.

## Environment variables

Copy `.env.example` → `.env`. **Nothing here comes from a PostHog dashboard.** There is no PostHog `client_secret` to paste.

| Variable | Required? | Where it comes from | Example / default |
| --- | --- | --- | --- |
| `APP_BASE_URL` | **Yes** | **You.** Public HTTPS origin of this app. Local: Cloudflare/ngrok tunnel URL. Prod: your real domain. No trailing slash. | `https://abc.trycloudflare.com` |
| `TOKEN_ENCRYPTION_KEY` | **Yes** | **You generate** (not from PostHog). Fernet key for encrypting stored tokens. | see command above |
| `OAUTH_ISSUER` | No | Fixed PostHog OAuth host (region-agnostic). Keep default unless PostHog docs change. | `https://oauth.posthog.com` |
| `OAUTH_CLIENT_ID` | No | **Only if** CIMD is hosted off this app. Else omit → `{APP_BASE_URL}/oauth-client`. | unset |
| `ALLOW_LOCALHOST_REDIRECTS` | No | **You.** `true` only for local DX. **`false` in prod.** | `false` |
| `DATABASE_PATH` | No | **You.** SQLite file path (POC). | `./data/poc.db` |
| `DEFAULT_TENANT_ID` | No | **You invent** for POC single-tenant. Replace with real auth in prod. | `tenant_demo` |
| `DEFAULT_TENANT_NAME` | No | Label for that demo tenant. | `Demo Tenant` |

**Not in `.env` (hardcoded in `app/config.py`):** `OAUTH_SCOPES`, `OAUTH_REQUIRED_ACCESS_LEVEL`. Change in code when product needs differ.

Losing `TOKEN_ENCRYPTION_KEY` → cannot decrypt existing DB rows. Restart uvicorn after any `.env` change.

More local/prod detail: [docs/CONNECT_FLOW.md — env vars](docs/CONNECT_FLOW.md#quick-reference--env-vars).

## Credentials cheat sheet

| Key | Prefix | Store | Later use |
| --- | --- | --- | --- |
| Access | `pha_` | `oauth_credentials.access_token_enc` | Fetch data via PostHog REST |
| Refresh | `phr_` | `oauth_credentials.refresh_token_enc` | Renew access |
| Project API | `phc_` | `posthog_projects.api_token_enc` | SDK instrumentation |

There is **no** PostHog `client_secret` in this design (public CIMD client + PKCE).  
**Fernet key** = your encryption key for those blobs — not from PostHog.

## API surface

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/oauth-client` | CIMD metadata (`client_id`) |
| GET | `/api/oauth/start` | Begin OAuth |
| GET | `/oauth/callback` | Code exchange + persist keys |
| GET | `/api/connection` | Status (masked tokens) — **no auth in POC** |
| GET | `/api/connection/projects/{id}/instrumentation` | Full `phc_` — **no auth in POC** |
| DELETE | `/api/connection` | Wipe local connection — **no auth in POC** |

## Smoke test after connect

| Check | Expect |
| --- | --- |
| `GET /api/connection` | `connected: true`, projects with masked `api_token` |
| Reveal instrumentation | Full `phc_…` + sdk snippet |
| DB / summary | Access + refresh credentials present (not returned in plaintext on status) |

## Porting to production

Full reference: [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md).

- [ ] Auth on every credential endpoint  
- [ ] Stable HTTPS CIMD; `ALLOW_LOCALHOST_REDIRECTS=false`  
- [ ] Secrets manager / KMS for encryption master key  
- [ ] Tenant isolation  
- [ ] When adding data-fetch features: use `get_valid_access_token()` with `pha_`/`phr_`  
- [ ] Instrument customer apps with stored `phc_`  
- [ ] Refresh serialization + re-auth UX  
- [ ] Audit when `phc_` is revealed  
- [ ] Postgres; tighten `OAUTH_SCOPES` in `app/config.py`  
