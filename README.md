# PostHog Connect POC

> **Start here for handoff:** [docs/HANDOFF.md](docs/HANDOFF.md)  
> Deep dive (CIMD, APIs, local/prod, secrets): [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md)  
> PostHog docs: [OAuth integration](https://posthog.com/docs/api/oauth)

**POC scope:** OAuth connect + securely store every credential needed later — **not** fetching product data from PostHog in this app.

| Stored | Used later for |
| --- | --- |
| `pha_` access | Call PostHog REST APIs (fetch insights/query/etc.) |
| `phr_` refresh | Renew `pha_` without asking the user again |
| `phc_` project API key | Instrument apps / capture events (SDK) |

Minimal UI + FastAPI: **OAuth 2.0 Authorization Code + PKCE** (CIMD), encrypted SQLite, project sync for `phc_`.

**POC only:** connection APIs have **no login**. A public tunnel can expose project API keys.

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

Refresh helper (`get_valid_access_token`) lives in code for porting; this POC does **not** call PostHog product APIs after connect.

### Tables (SQLite)

| Table | Role |
| --- | --- |
| `tenants` | App tenancy (POC: one demo tenant) |
| `oauth_states` | One-time CSRF `state` + PKCE `code_verifier` |
| `posthog_connections` | Org/region/host/status metadata |
| `oauth_credentials` | Encrypted `pha_` + `phr_` |
| `posthog_projects` | Project rows + encrypted `phc_` |

## Setup

```bash
uv sync
cp .env.example .env
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# paste into TOKEN_ENCRYPTION_KEY in .env
```

Every env var (required vs optional, where it comes from): [docs/HANDOFF.md — Environment variables](docs/HANDOFF.md#environment-variables). Also annotated in `.env.example`.

### Local OAuth (CIMD requires public HTTPS)

1. Terminal A: `uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000`
2. Terminal B: `cloudflared tunnel --url http://127.0.0.1:8000`
3. Set `APP_BASE_URL=https://YOUR-TUNNEL.trycloudflare.com` (no trailing slash)
4. **Restart uvicorn** after any `.env` change
5. Open the **tunnel** URL → **Connect PostHog**

```bash
curl -sS "$APP_BASE_URL/oauth-client" | uv run python -m json.tool
```

## API surface

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/oauth-client` | CIMD metadata (`client_id`) |
| GET | `/api/oauth/start` | Begin OAuth |
| GET | `/oauth/callback` | Code exchange + persist keys |
| GET | `/api/connection` | Status (masked tokens) — **no auth in POC** |
| GET | `/api/connection/projects/{id}/instrumentation` | Full `phc_` — **no auth in POC** |
| DELETE | `/api/connection` | Wipe local connection — **no auth in POC** |

## Porting to production

See [docs/HANDOFF.md](docs/HANDOFF.md) and [docs/CONNECT_FLOW.md](docs/CONNECT_FLOW.md).

- Real auth + tenant scoping  
- Stable HTTPS CIMD; `ALLOW_LOCALHOST_REDIRECTS=false`  
- Secrets manager / KMS; ciphertext in DB  
- Use stored `pha_`/`phr_` when you add “fetch PostHog data” features  
- Use stored `phc_` for SDK instrumentation  
- Audit + rate-limit key reveal  
