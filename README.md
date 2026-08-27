# Helix measurement lab

This repo started as a **PostHog OAuth connect** spike (CIMD + PKCE + SQLite). It is now the **Helix measurement playground**: connect a real PostHog org, then try KPI cards, playbook formulas, event probes, and chart binding **without** touching Helix production.

Helix itself lives next to this folder (`../helix`). Onboarding chat, KPI suggestion, and instrumentation PRs belong there. This app does not implement Helix conversation UX and does not paint KPI numbers in production Helix.

**Measurement contract** (not the old Drive dump):

| Source | Role |
| --- | --- |
| [docs/Helix_KPI_library_seed_curated.docx](docs/Helix_KPI_library_seed_curated.docx) | Curated KPI library seed (definitions, archetypes, anti-patterns) |
| Authoring brief (Drive / product doc) | How to write library entries; formulas stamp onto cards as playbook hits |
| [docs/backlog-priority-slack.md](docs/backlog-priority-slack.md) | Ticket order (PMF-29…35) this lab is for |

Library `required_events` are **roles** (`activation_event`, `signed_up`, `core_value_action`, …). Binding those roles to events that actually fire is the work of PMF-32 / 34 / 35.

OAuth deep dive: [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md)  
PostHog fetch reference: [docs/POSTHOG_DATA_FETCH.md](docs/POSTHOG_DATA_FETCH.md)  
PostHog: [OAuth integration](https://posthog.com/docs/api/oauth)

## What this lab is for

| In scope | Out of scope |
| --- | --- |
| OAuth authorize + callback (CIMD + PKCE) | Helix conversation UX |
| Store `pha_` / `phr_` / `phc_` | Multi-tenant auth (one demo tenant) |
| Project select + validate | Creating PostHog personal API keys |
| View / download `phc_` for SDK config | Write/delete via PostHog APIs |
| KPI dashboard: library-shaped cards + live PostHog values | Filling Helix KPI cards in production |
| Event probe + playbook-shaped HogQL | Shipping this UI as Helix |
| Chart bind / honesty probes (tickets) | Treating Drive “Phase 2 PRD” dumps as spec |

**Why store tokens?**  
`pha_` / `phr_` power REST and HogQL (KPI reads). `phc_` is for SDK instrumentation, not this dashboard.

### Helix ticket credential mapping

Helix copy may say “API key.” PostHog has **three different** secrets:

| Ticket / Helix intent | Correct PostHog credential | This lab |
| --- | --- | --- |
| Authenticate PM without paste | OAuth (`pha_` / `phr_`) | Yes |
| Instrument customer codebase / config with PR | Project `api_token` (`phc_…`) | Yes — `posthog_projects.api_token_enc` |
| Helix server reads PostHog for KPIs | OAuth Bearer (`pha_`, refresh via `phr_`) | Yes — prefer over personal keys |
| “Personal API key” in PostHog settings | User private key — **not** for SDK init | **Not** created |

Do **not** put a personal API key in the downloadable instrumentation config. Use **`phc_` + API host**.

| Stored | Used for |
| --- | --- |
| `pha_` access | PostHog REST / query |
| `phr_` refresh | Renew `pha_` without asking again |
| `phc_` project API key | SDK capture / instrumentation config |

## What the connect path still proves

1. **Connect PostHog** → OAuth consent.  
2. Callback stores encrypted **`pha_` + `phr_`**.  
3. App syncs projects → stores encrypted **`phc_`**.  
4. User picks a project (dropdown).  
5. **View** or **Download .env** for that project's `phc_`.  
6. **Dashboard** (`/dashboard`) binds Helix-shaped KPI cards to PostHog via stored `pha_`.  
7. **Validate** re-checks OAuth + selected project.  
8. `get_valid_access_token()` is the shared helper for those reads.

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
              │  status = pending_project
              ▼
         POST .../projects/{id}/select  → status = active
         GET  /api/connection/instrumentation (+ /download)
         POST /api/connection/validate
         GET  /dashboard  +  /api/explore/*  (measurement lab)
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
  routers/explore.py      KPI dashboard, probe, HogQL, lists
  services/posthog_oauth.py   OAuth + project HTTP
  services/connections.py     Orchestration + persistence + refresh
  services/explore.py         Whitelisted PostHog GETs / query / probe
  services/kpi_dashboard.py   Helix-shaped cards + live values
  services/chart_binder.py    Bind PostHog charts to KPI cards
  services/dashboard_insights.py  Briefing / trust / census
static/index.html         Connect UI
static/dashboard.html     KPI / explore playground
docs/tickets/             Helix measurement tickets (PMF-29+)
docs/CONNECT_FLOW.md      OAuth / CIMD / secrets (how connect works)
docs/POSTHOG_DATA_FETCH.md  What PostHog APIs can return
```

### Tables (SQLite)

| Table | Role |
| --- | --- |
| `tenants` | App tenancy (lab: one demo tenant) |
| `oauth_states` | One-time CSRF `state` + PKCE `code_verifier` |
| `posthog_connections` | Org/region/host/status + selected project + validation timestamps |
| `oauth_credentials` | Encrypted `pha_` + `phr_` |
| `posthog_projects` | Project rows + encrypted `phc_` |

## Lab limitations (do not ship as Helix)

| # | Limitation | If this lands in Helix |
| --- | --- | --- |
| 1 | **No AuthN/AuthZ** on connection / instrumentation APIs | Real session; tenant scope; audit reveals |
| 2 | Tunnel URL is public | Don’t leave connected overnight on a shared tunnel |
| 3 | Single `DEFAULT_TENANT_ID` | Real tenant/workspace from Helix auth |
| 4 | Disconnect = local delete only | Revoke at PostHog if available |
| 5 | No refresh lock / `needs_reauth` | Serialize refresh; handle `invalid_grant` |
| 6 | Fernet key in `.env` | Secrets manager → KMS |
| 7 | SQLite | Postgres |
| 8 | Run from repo root | Package `static/` if installed as a wheel |

Connection APIs have **no login**. A public tunnel can expose project API keys.

Secrets design: [docs/CONNECT_FLOW.md — secrets](docs/CONNECT_FLOW.md#handling--storing-secrets-in-production).

## Setup / local run

From the repo root:

```powershell
uv sync
.\start.ps1
```

Or: `uv run python scripts/start.py`

That starts uvicorn **without** `--reload` (the reloader leaves orphaned workers on Windows) and skips the tunnel. Open `http://127.0.0.1:8000`.

For **Connect PostHog** (OAuth / CIMD), `cloudflared` must be on PATH and you pass `--tunnel`:

```powershell
.\start.ps1 --tunnel
```

`--tunnel` kills leftover `cloudflared`, opens a new quick tunnel, writes `APP_BASE_URL` into `.env` (and a Fernet key if missing). Open the printed `https://….trycloudflare.com` URL (not localhost). Ctrl+C stops the app and, if used, the tunnel.

Manual equivalent:

```bash
uv sync
cp .env.example .env
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste into TOKEN_ENCRYPTION_KEY

uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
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
| `ALLOW_DEBUG_REVEAL_KEYS` | No | **You.** `true` only to debug-reveal `phc_`. **`false` for Helix-like UX.** | `false` |
| `DATABASE_PATH` | No | **You.** SQLite file path. | `./data/poc.db` |
| `DEFAULT_TENANT_ID` | No | **You invent** for this single-tenant lab. Replace with real auth in Helix. | `tenant_demo` |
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
| GET | `/oauth/callback` | Code exchange + persist keys (`pending_project`) |
| GET | `/api/connection` | Status — **no auth in this lab**; no full keys |
| POST | `/api/connection/projects/{id}/select` | Select project → `ready` |
| DELETE | `/api/connection/selection` | Clear selection |
| POST | `/api/connection/validate` | Re-validate OAuth + selected project |
| GET | `/api/connection/instrumentation` | View selected `phc_` + hosts + `.env` body |
| GET | `/api/connection/instrumentation/download` | Download `posthog-{id}.env` |
| GET | `/api/connection/projects/{id}/instrumentation` | Same for one project (selected, or debug) |
| DELETE | `/api/connection` | Wipe local connection — **no auth in this lab** |
| GET | `/dashboard` | Helix-shaped KPI cards with PostHog-computed values |
| GET | `/api/explore/kpis` | KPI cards + briefing, trust checks, per-surface census |
| GET | `/api/explore/catalog` | Resource ids the playground can fetch |
| GET | `/api/explore/workspace` | Live events + insights + HogQL recipes |
| POST | `/api/explore/probe` | Check KPI event names vs definitions + volume/rate |
| GET | `/api/explore/{resource}` | One resource list/object |
| POST | `/api/explore/query` | HogQL via PostHog query API |

## Smoke test after connect

| Check | Expect |
| --- | --- |
| `GET /api/connection` | `authenticated: true`, `ready: false`, `status: pending_project` |
| Dropdown / `POST .../select` | `ready: true`, `selected_project_name` set |
| `GET /api/connection/instrumentation` | JSON with `api_token`, `env_file` |
| `GET .../instrumentation/download` | `.env` file download |
| `POST /api/connection/validate` | `valid: true` when still accessible |
| `GET /dashboard` | KPI cards (empty / probing until events exist) |

## Porting into Helix

Full OAuth/secrets reference: [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md).

- [ ] Auth on every credential endpoint  
- [ ] Stable HTTPS CIMD; `ALLOW_LOCALHOST_REDIRECTS=false`  
- [ ] Secrets manager / KMS for encryption master key  
- [ ] Tenant isolation  
- [ ] Many PostHog projects per Helix project (PMF-29) — this lab still selects one  
- [ ] KPI reads: keep using `get_valid_access_token()` with `pha_` / `phr_`  
- [ ] Instrument customer apps with stored `phc_` via downloadable config (and/or PR)  
- [ ] Audit when `phc_` is viewed or downloaded  
- [ ] Postgres; tighten `OAUTH_SCOPES` in `app/config.py`  
- [ ] Bind playbook roles to real events before painting numbers (PMF-32 / 35)  
