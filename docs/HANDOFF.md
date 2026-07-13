# Developer handoff — read this first

This repo is a **POC**: OAuth-connect to PostHog and **store the credentials** you will need later. It does **not** fetch product analytics data (insights/queries) from PostHog.

## Reading order

| Order | Doc | Why |
| --- | --- | --- |
| 1 | **This file** | Scope, gaps, do-not-copy list |
| 2 | [README.md](../README.md) | Install / run (uv + tunnel) |
| 3 | [CONNECT_FLOW.md](CONNECT_FLOW.md) | CIMD, APIs, local vs prod, secrets |

Official: [OAuth integration](https://posthog.com/docs/api/oauth)

## POC scope (in / out)

| In scope | Out of scope |
| --- | --- |
| OAuth authorize + callback (CIMD + PKCE) | Calling PostHog to fetch insights/events/dashboards |
| Store `pha_` (API access) | Building product analytics UI |
| Store `phr_` (refresh) | Showing live PostHog data in this app |
| Store `phc_` (instrumentation) per project | Multi-tenant auth (demo tenant only) |
| Reveal masked/full keys for handoff testing | Production hardening (see gaps below) |

**Why store API tokens if we don’t fetch data here?**  
So the production app can later: instrument with `phc_`, call REST with `pha_`, renew with `phr_` — without inventing a second connect flow.

## What this POC proves

1. User clicks **Connect PostHog** → OAuth consent.  
2. Callback stores encrypted **`pha_` + `phr_`**.  
3. App syncs projects → stores encrypted **`phc_`**.  
4. UI shows connection + can reveal instrumentation key.  
5. Code includes `get_valid_access_token()` (refresh-as-needed) for **future** API clients — unused by a “fetch data” UI in this POC.

## Repo map

```
app/
  main.py                 FastAPI entry
  config.py               Settings (.env); Fernet key validated at boot
  db.py                   SQLite schema + init
  crypto.py               Encrypt/decrypt at rest
  oauth_pkce.py           PKCE helpers
  routers/oauth.py        CIMD + start + callback
  routers/connection.py   Status / reveal key / disconnect
  services/posthog_oauth.py   OAuth + project HTTP
  services/connections.py     Orchestration + persistence + refresh helper
static/index.html         Minimal UI
docs/                     Handoff + deep guide
```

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

Secrets design: [CONNECT_FLOW.md — secrets](CONNECT_FLOW.md#handling--storing-secrets-in-production).

## Local run

```bash
uv sync
cp .env.example .env
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# → TOKEN_ENCRYPTION_KEY

uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
cloudflared tunnel --url http://127.0.0.1:8000
```

1. `APP_BASE_URL=https://….trycloudflare.com`  
2. Restart uvicorn after `.env` edits  
3. Open **tunnel** URL → Connect PostHog  
4. `curl -sS "$APP_BASE_URL/oauth-client" | uv run python -m json.tool`

`ALLOW_LOCALHOST_REDIRECTS=true` only for local DX. **false in prod.**

## Smoke test after connect

| Check | Expect |
| --- | --- |
| `GET /api/connection` | `connected: true`, projects with masked `api_token` |
| Reveal instrumentation | Full `phc_…` + sdk snippet |
| DB / summary | Access + refresh credentials present (not returned in plaintext on status) |

## Environment variables

Copy `.env.example` → `.env`. **Nothing here comes from a PostHog dashboard** except scopes you choose to request. There is no PostHog `client_secret` to paste.

| Variable | Required? | Where it comes from | Example / default |
| --- | --- | --- | --- |
| `APP_BASE_URL` | **Yes** | **You.** Public HTTPS origin of this app. Local: Cloudflare/ngrok tunnel URL. Prod: your real domain. No trailing slash. | `https://abc.trycloudflare.com` |
| `TOKEN_ENCRYPTION_KEY` | **Yes** | **You generate** (not from PostHog). Fernet key for encrypting stored tokens. | see command below |
| `OAUTH_ISSUER` | No | Fixed PostHog OAuth host (region-agnostic). Keep default unless PostHog docs change. | `https://oauth.posthog.com` |
| `OAUTH_SCOPES` | No | **You choose** from [PostHog scopes](https://oauth.posthog.com/.well-known/oauth-authorization-server) (`scopes_supported`). Must include enough for project sync (`project:read`) + future API needs. | see `.env.example` |
| `OAUTH_REQUIRED_ACCESS_LEVEL` | No | **You choose:** `organization`, `project`, or omit. Forces consent UI access level. | `organization` |
| `OAUTH_CLIENT_ID` | No | **Only if** CIMD is hosted off this app. Else omit → `{APP_BASE_URL}/oauth-client`. | unset |
| `ALLOW_LOCALHOST_REDIRECTS` | No | **You.** `true` only for local DX when tunnel + localhost callbacks both needed. **`false` in prod.** | `false` |
| `DATABASE_PATH` | No | **You.** SQLite file path (POC). | `./data/poc.db` |
| `DEFAULT_TENANT_ID` | No | **You invent** for POC single-tenant. Replace with real auth in prod. | `tenant_demo` |
| `DEFAULT_TENANT_NAME` | No | Label for that demo tenant. | `Demo Tenant` |

### Generate `TOKEN_ENCRYPTION_KEY`

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Paste the output into `.env` once per environment. Losing it → cannot decrypt existing DB rows.

### Get `APP_BASE_URL` locally

```bash
cloudflared tunnel --url http://127.0.0.1:8000
# copy the https://….trycloudflare.com URL → APP_BASE_URL
```

Restart uvicorn after any `.env` change.

Full local/prod notes: [CONNECT_FLOW.md](CONNECT_FLOW.md#quick-reference--env-vars).

## Credentials cheat sheet

| Key | Prefix | Store | Later use |
| --- | --- | --- | --- |
| Access | `pha_` | `oauth_credentials.access_token_enc` | Fetch data via PostHog REST |
| Refresh | `phr_` | `oauth_credentials.refresh_token_enc` | Renew access |
| Project API | `phc_` | `posthog_projects.api_token_enc` | SDK instrumentation |

There is **no** PostHog `client_secret` in this design (public CIMD client + PKCE).  
**Fernet key** = your encryption key for those blobs — not from PostHog.

## Porting “done” checklist

- [ ] Auth on every credential endpoint  
- [ ] Stable HTTPS CIMD; `ALLOW_LOCALHOST_REDIRECTS=false`  
- [ ] Secrets manager / KMS for encryption master key  
- [ ] Tenant isolation  
- [ ] When adding data-fetch features: use `get_valid_access_token()` (or equivalent) with `pha_`/`phr_`  
- [ ] Instrument customer apps with stored `phc_`  
- [ ] Refresh serialization + re-auth UX  
- [ ] Audit when `phc_` is revealed  
