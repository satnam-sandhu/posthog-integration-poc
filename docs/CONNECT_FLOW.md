# PostHog Connect — flow, APIs, CIMD, local & prod

> **Start at the repo [README.md](../README.md)** (this app is the Helix measurement lab). This file is only the **OAuth / CIMD / secrets** deep reference.

This app connects a demo tenant to PostHog with **OAuth 2.0 Authorization Code + PKCE**. There is no PostHog “app registration form” for the recommended path: identity comes from a **CIMD** document you host. After connect, `/dashboard` and `/api/explore/*` read live data with stored `pha_` / `phr_`.

Official reference: [OAuth integration](https://posthog.com/docs/api/oauth)

## Contents

1. [What is CIMD?](#what-is-cimd-where-do-we-set-it-up)
2. [End-to-end flow](#end-to-end-flow-happy-path)
3. [How many APIs are needed?](#how-many-apis-are-needed)
4. [Local development](#local-development--what-to-do)
5. [Production changes](#production--what-must-change)
6. [Handling & storing secrets](#handling--storing-secrets-in-production)
7. [SQLite tables](#sqlite-tables-persistence-after-oauth)
8. [Env vars](#quick-reference--env-vars)

---

## What is CIMD? Where do we set it up?

**CIMD** = **Client ID Metadata Document** (OAuth draft: Client ID Metadata Document).

| Concept | Meaning |
| --- | --- |
| `client_id` | Not a random string from a dashboard. It is a **URL** you control. |
| Document | JSON at that URL describing your app (name, redirect URIs, auth method). |
| Who fetches it | **PostHog’s servers** during `/oauth/authorize` — they HTTP GET your URL. |
| Why | No shared client secret for public apps; PKCE proves the same browser/app that started the flow finishes it. |

### Where this app sets CIMD up

| Piece | Location |
| --- | --- |
| Served by our app | `GET /oauth-client` → `app/routers/oauth.py` |
| Value of `client_id` | `{APP_BASE_URL}/oauth-client` (or override `OAUTH_CLIENT_ID`) |
| Listed redirect | `{APP_BASE_URL}/oauth/callback` (+ localhost only if loopback base or `ALLOW_LOCALHOST_REDIRECTS=true`) |

Example body we serve:

```json
{
  "client_id": "https://your-domain.example/oauth-client",
  "client_name": "Helix measurement lab",
  "redirect_uris": [
    "https://your-domain.example/oauth/callback"
  ],
  "token_endpoint_auth_method": "none",
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"]
}
```

Rules that matter:

1. `client_id` in the JSON **must exactly equal** the URL where the document is hosted.
2. That URL must be **HTTPS** and reachable from the public internet (PostHog cannot fetch `http://127.0.0.1`).
3. `redirect_uris` must include the exact callback URL used in the authorize request (scheme/host/port/path).
4. `token_endpoint_auth_method: "none"` → public client; use PKCE, no client secret.

Optional later (prod polish): org verification token under `com.posthog` in the same JSON — see PostHog docs. Not required to go live.

---

## End-to-end flow (happy path)

```
User clicks Connect PostHog
        │
        ▼
[1] Our API  GET /api/oauth/start
        │  create state + PKCE verifier (SQLite oauth_states)
        │  302 → PostHog authorize
        ▼
[2] PostHog GET /oauth/authorize/   (browser)
        │  PostHog also GET {client_id}  ← CIMD fetch
        │  user logs in + consents
        │  302 → our callback?code&state
        ▼
[3] Our API  GET /oauth/callback
        │
        ├─[4] PostHog POST /oauth/token/          code → access + refresh
        ├─[5] PostHog GET  /oauth/userinfo/       optional profile
        ├─[6] PostHog GET  /api/projects/         list (+ api_token)
        │     (fallback / hydrate per project if needed)
        │
        │  encrypt tokens + project api_tokens → SQLite
        ▼
UI shows connected + instrumentation keys
```

Connect **ends** at stored tokens + project select. Product reads (insights, HogQL, KPI probe) live on `/api/explore/*` using stored `pha_` / `phr_`. Instrumentation config uses stored `phc_`.

---

## How many APIs are needed?

Count two groups: **ours** (product) and **PostHog’s** (external).

### A. Our app endpoints (this repo)

| # | Method | Path | Required for connect? | Role |
| --- | --- | --- | --- | --- |
| 1 | `GET` | `/oauth-client` | **Yes** | CIMD — PostHog fetches this |
| 2 | `GET` | `/api/oauth/start` | **Yes** | Start OAuth (state + PKCE + redirect) |
| 3 | `GET` | `/oauth/callback` | **Yes** | Receive `code`, exchange, persist |
| 4 | `GET` | `/api/connection` | Nice-to-have | UI status (masked secrets) |
| 5 | `GET` | `/api/connection/instrumentation` (+ `/download`) | For SDK key | View / download selected `phc_…` |
| 6 | `DELETE` | `/api/connection` | Ops | Disconnect / wipe tenant link |
| — | `GET` | `/`, `/healthz` | Infra | UI + health |

**Minimum to complete connect:** **3** of ours (`/oauth-client`, `/api/oauth/start`, `/oauth/callback`).

KPI / HogQL / list reads are on `/api/explore/*` (see README). Keep scopes like `query:read` / `insight:read` on the OAuth grant so those calls stay authorized.

### B. PostHog endpoints used by this flow

| # | Method | Endpoint | When | Required? |
| --- | --- | --- | --- | --- |
| 1 | `GET` | `https://oauth.posthog.com/oauth/authorize/` | Browser redirect | **Yes** |
| 2 | `GET` | `{your client_id URL}` (our CIMD) | PostHog → you during authorize | **Yes** |
| 3 | `POST` | `https://oauth.posthog.com/oauth/token/` | Callback: `grant_type=authorization_code` | **Yes** |
| 4 | `GET` | `https://oauth.posthog.com/oauth/userinfo/` | After tokens | Optional (profile/email) |
| 5 | `GET` | `{api_host}/api/projects/` | After tokens | **Yes** for project `api_token` |
| 5b | `GET` | `{api_host}/api/projects/@current/` | Fallback if list fails | Conditional |
| 5c | `GET` | `{api_host}/api/projects/{id}/` | Hydrate if list omits `api_token` | Conditional |
| 6 | `POST` | `https://oauth.posthog.com/oauth/token/` | Later (in your product): `grant_type=refresh_token` | **Yes** to keep API access alive |

**Minimum PostHog calls to finish first connect + store keys:**

1. Authorize (browser)  
2. CIMD fetch (PostHog → you)  
3. Token exchange  
4. Projects list (or `@current` / per-id hydrate)

→ **4 required** interactions.  
Userinfo optional. Refresh + product API calls use `get_valid_access_token()` in `app/services/connections.py` (dashboard / explore).

### Tokens you end up with

| Token | Prefix | Stored where | Used for |
| --- | --- | --- | --- |
| Access token | `pha_…` | `oauth_credentials` (encrypted) | **Future** PostHog REST (`Authorization: Bearer`) |
| Refresh token | `phr_…` | `oauth_credentials` (encrypted) | Mint new access tokens |
| Project API key | `phc_…` | `posthog_projects` (encrypted) | SDK / event capture instrumentation |

Not one key for everything — see [README credentials cheat sheet](../README.md#credentials-cheat-sheet).

---

## Local development — what to do

Plain `http://127.0.0.1` **will fail** authorize with `Invalid client_id parameter value` because PostHog cannot fetch your CIMD.

### Checklist

1. **Deps**
   ```bash
   uv sync
   cp .env.example .env
   uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   # put output in TOKEN_ENCRYPTION_KEY
   ```

2. **Start the app** — local only by default; add `--tunnel` for OAuth (kills leftover `cloudflared`, writes `APP_BASE_URL`)

   ```powershell
   .\start.ps1              # http://127.0.0.1:8000
   .\start.ps1 --tunnel     # required for Connect PostHog
   ```

   Or: `uv run python scripts/start.py` / `uv run python scripts/start.py --tunnel`

   Manual equivalent: run uvicorn, then `cloudflared tunnel --url http://127.0.0.1:8000`, copy the `https://….trycloudflare.com` URL into `APP_BASE_URL`, and restart uvicorn (`get_settings` is cached).

3. **Verify CIMD from the public internet**
   ```bash
   curl -sS "$APP_BASE_URL/oauth-client" | uv run python -m json.tool
   ```
   Confirm `client_id` is the **same HTTPS URL** you just curled.

4. **Open the tunnel URL in the browser** (not only localhost) → **Connect PostHog**.

5. With `--tunnel`, keep **both** processes alive (the start script does this). New tunnel hostname → re-run with `--tunnel` so `APP_BASE_URL` updates.

### Local pitfalls

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Invalid client_id parameter value` | `client_id` is `http://127.0.0.1…` | Tunnel + HTTPS `APP_BASE_URL` |
| CIMD still shows old host after `.env` change | Settings cached | Restart uvicorn |
| Callback mismatch | `redirect_uri` ≠ entry in CIMD `redirect_uris` | Same `APP_BASE_URL` for start + callback |
| Tunnel URL changed | Quick tunnels are ephemeral | Update `.env`, retry |

---

## Production — what must change

| Area | This lab | Helix / production |
| --- | --- | --- |
| `APP_BASE_URL` | Temporary tunnel | Stable HTTPS domain, e.g. `https://app.yourcompany.com` |
| CIMD URL | `{APP_BASE_URL}/oauth-client` | Same path on that domain, or CDN/static host; set `OAUTH_CLIENT_ID` if served elsewhere |
| Redirect URI | Tunnel or localhost | Only prod callback(s) in CIMD; keep `ALLOW_LOCALHOST_REDIRECTS=false` (code gated) |
| TLS | Tunnel terminates TLS | Your load balancer / platform TLS |
| Secrets | `.env` Fernet key | See **[Handling & storing secrets in production](#handling--storing-secrets-in-production)** |
| DB | SQLite file | Postgres (same table shapes); backups; migrations |
| Tenancy | `DEFAULT_TENANT_ID` | Real auth; every row scoped to authenticated tenant/workspace |
| Token access | Open `/instrumentation` on POC | AuthZ + audit log; never log raw tokens |
| Scopes / access level | Hardcoded in `app/config.py` | Edit `OAUTH_SCOPES` / `OAUTH_REQUIRED_ACCESS_LEVEL` in code |
| Refresh | On-demand before API call | Same pattern; handle revoked refresh → re-connect UX |
| CIMD cache | `Cache-Control: max-age=300` | Keep short enough that redirect URI changes propagate |
| Verification | Unverified app banner OK | Optional: email PostHog for verified integration; optional org CIMD verification token |
| Observability | Minimal | Metrics on OAuth failures, token refresh errors, PostHog 4xx/5xx |
| Region | `oauth.posthog.com` (agnostic) | Keep agnostic issuer; store per-connection `api_host` (`us` / `eu`) as we already do |

### Prod deploy checklist

1. Deploy app on HTTPS with fixed hostname.  
2. Confirm `GET https://<prod>/oauth-client` returns valid CIMD (`client_id` == that URL).  
3. Set `APP_BASE_URL=https://<prod>` (no trailing slash).  
4. Set strong `TOKEN_ENCRYPTION_KEY` only from secrets.  
5. Run DB migrations / create tables.  
6. Smoke: Connect → callback → `/api/connection` → one authenticated API call → refresh path.  
7. Keep `ALLOW_LOCALHOST_REDIRECTS=false` so CIMD does not advertise localhost callbacks.

---

## Handling & storing secrets in production

### First: there is no PostHog `client_secret` in this design

This lab uses **CIMD + PKCE** as a **public OAuth client**:

| Item | Secret? | Notes |
| --- | --- | --- |
| `client_id` (CIMD URL) | **No** | Public. Safe in browser redirects and logs (still don’t invent fake ones). |
| CIMD JSON | **No** | Public document PostHog fetches. |
| `code_verifier` | **Short-lived secret** | Lives only in `oauth_states` until callback (~minutes). Never log it. |
| OAuth `client_secret` | **N/A** | Not issued. `token_endpoint_auth_method: "none"`. Do **not** invent one or store an empty field that implies confidential-client auth. |

If a future product path uses a **confidential** OAuth app (registered secret), that `client_secret` belongs only in a secrets manager — never in the DB next to user tokens, never in the frontend, never in CIMD. This repo’s porting path assumes public client + PKCE unless you deliberately change auth method.

What you **do** receive after authorization (these are the real secrets to protect):

| Secret | Prefix / shape | Lifetime | Sensitivity | Purpose |
| --- | --- | --- | --- | --- |
| Access token | `pha_…` | ~1 hour | High | Call PostHog REST APIs as the user/org |
| Refresh token | `phr_…` | Long-lived until revoked | **Critical** | Mint new access tokens without user present |
| Project API key | `phc_…` | Until rotated in PostHog | **Critical** | SDK / event capture (instrumentation) |
| App encryption key(s) | Fernet / KMS DEK | Until you rotate | **Critical** | Encrypt the above at rest |
| Optional: CIMD org verification token | `phvt_…` | Until rotated | High | Links partner app to a PostHog org (metadata only; not an API Bearer) |

**Rule of thumb:** treat `phr_` and `phc_` like passwords. Treat `pha_` like a short-lived session credential. Treat your encryption master key like a root key.

---

### What this lab does today (baseline to keep)

```
OAuth callback / refresh / project sync
        │
        ▼
plaintext token in memory only (request scope)
        │
        ▼
Fernet encrypt (TOKEN_ENCRYPTION_KEY from env)
        │
        ▼
SQLite BLOB columns:
  oauth_credentials.access_token_enc
  oauth_credentials.refresh_token_enc
  posthog_projects.api_token_enc
        │
        ▼
API responses:
  /api/connection          → masked only
  /instrumentation         → full phc_ (POC: open; prod: lock down)
```

Keep these invariants when porting:

1. **Split metadata from secrets** — `posthog_connections` holds org/region/status; secrets live in `oauth_credentials` / `posthog_projects` (or a dedicated vault table).
2. **Encrypt at rest** before `INSERT`/`UPDATE`; decrypt only inside a narrow credential service.
3. **Never return secrets on list/status endpoints** — mask by default.
4. **Never log** Authorization headers, token JSON, or decrypt results.
5. **Decrypt at use site** — e.g. immediately before `Authorization: Bearer …`, then drop references; don’t stash plaintext on the connection object.

---

### Production target architecture (security + scale + maintainability)

Aim for **envelope encryption** + a single **Credentials** module. That ports cleanly from this POC’s Fernet helper.

```
┌─────────────────────────────────────────────────────────────┐
│  Secrets Manager (AWS SM / GCP SM / Vault / Infisical)      │
│  - app DB creds, TOKEN_KEK / KMS key id, optional phvt_     │
└────────────────────────────┬────────────────────────────────┘
                             │ load at boot / via IAM
                             ▼
┌─────────────────────────────────────────────────────────────┐
│  KMS / key service                                          │
│  - Customer master key (CMK) / key encryption key (KEK)     │
└────────────────────────────┬────────────────────────────────┘
                             │ unwrap / encrypt DEK
                             ▼
┌─────────────────────────────────────────────────────────────┐
│  Your app: CredentialsService (only place that decrypts)    │
│  - encrypt(tenant_id, secret) → ciphertext + key_version    │
│  - decrypt(tenant_id, ciphertext) → plaintext (ephemeral) │
│  - get_access_token(connection_id) → refresh if needed      │
└────────────────────────────┬────────────────────────────────┘
                             │ ciphertext only
                             ▼
┌─────────────────────────────────────────────────────────────┐
│  Primary DB (Postgres)                                      │
│  - connections metadata (non-secret)                        │
│  - credential rows: ciphertext, key_id, alg, updated_at     │
└─────────────────────────────────────────────────────────────┘
```

#### Why envelope encryption (not “one Fernet key in env forever”)

| Concern | Single env Fernet (POC) | Envelope + KMS (prod) |
| --- | --- | --- |
| Key rotation | Re-encrypt whole DB or downtime | Rotate CMK/DEK; rewrap or dual-read by `key_version` |
| Blast radius | One leak decrypts all tenants | Per-tenant or per-connection DEK limits damage |
| Multi-region / multi-instance | Copying `.env` is fragile | IAM + KMS works across replicas |
| Audit | Weak | KMS decrypt events are auditable |
| Compliance | Often insufficient | Matches common SOC2 / ISO patterns |

**Practical porting path (recommended stages):**

1. **Stage A (lift):** Keep Fernet, but load `TOKEN_ENCRYPTION_KEY` from a secrets manager (not a committed `.env`). Same schema as POC.  
2. **Stage B (harden):** Store `key_version` next to ciphertext; support dual decrypt during rotation.  
3. **Stage C (scale):** Per-tenant or per-connection DEK wrapped by KMS; CredentialsService becomes the only decryptor.

---

### Recommended DB shape for secrets (prod)

Keep the POC split; add key metadata columns when you move off pure Fernet:

```text
oauth_credentials
  connection_id PK
  access_token_enc      bytea NOT NULL
  refresh_token_enc     bytea NOT NULL
  access_token_expires_at timestamptz NOT NULL
  enc_alg               text NOT NULL DEFAULT 'fernet'   -- later: aes-gcm-256
  key_version           text NOT NULL                    -- e.g. 'v1', KMS key id
  updated_at

posthog_projects
  ...
  api_token_enc         bytea NOT NULL
  enc_alg / key_version same as above
```

Optional later: move all secret blobs to `credential_secrets(id, owner_type, owner_id, purpose, ciphertext, …)` if many secret types appear — keeps product tables clean.

**Do not store:**

- Plaintext tokens in JSON/JSONB “for convenience”
- Tokens in Redis without encryption + TTL + ACL (if you cache `pha_`, encrypt + short TTL ≤ remaining expiry)
- Secrets in application logs, OpenTelemetry attributes, or error payloads sent to Sentry (redact)

---

### Runtime rules (every environment)

| Rule | Detail |
| --- | --- |
| Memory | Hold plaintext only for the duration of one outbound PostHog call (or one authorized “reveal key” response). |
| API surface | Status APIs return `api_token_masked` only. Full `phc_` only behind authZ + audit. |
| AuthZ | `connection.tenant_id == current_user.tenant_id` (or org RBAC) on every credential read. |
| Refresh | Refresh in one serialized path per connection (row lock / `SELECT … FOR UPDATE`) to avoid refresh-token races. |
| Revocation | On disconnect: delete credential rows (or crypto-shred by destroying DEK). Prefer delete over “soft delete with ciphertext retained”. |
| Re-auth | If refresh fails with `invalid_grant`, mark connection `status=needs_reauth`, clear tokens, prompt Connect again. |
| Workers | Background jobs that call PostHog must go through CredentialsService — no direct SQL decrypt in random tasks. |
| Admin tools | Break-glass decrypt requires 2FA / just-in-time role; still audit. |

---

### Scalability notes

| Scale pressure | Approach |
| --- | --- |
| Many tenants / connections | Index by `tenant_id`; partition credentials table if huge; never scan decrypt. |
| High API QPS to PostHog | Cache **decrypted `pha_` in-process or Redis** for remaining TTL only; always re-check expiry; never cache `phr_` longer than needed for one refresh. |
| Horizontal pods | Stateless app: ciphertext in DB; KMS/IAM per pod; no local key files on disk. |
| Multi-region DB | Ciphertext is portable; KMS keys may be regional — store `key_version`/`key_arn` so the home region can decrypt, or use multi-region keys. |
| Read replicas | Writes for token refresh go to primary; don’t refresh on a replica. |

---

### Maintainability — port this as a module boundary

When lifting into the production codebase, keep a hard boundary matching this POC:

| Module | Owns | Must not |
| --- | --- | --- |
| `CredentialsService` / `app/crypto.py` evolution | Encrypt, decrypt, refresh-access-token | Know HTTP handlers’ UI concerns |
| `PostHogOAuthClient` | Token endpoint, API GETs | Persist secrets or know Fernet/KMS |
| Connection repository | SQL for metadata + ciphertext blobs | Log or return plaintext |
| HTTP routes | AuthN/AuthZ, mask for clients | Call `decrypt` except via service methods like `reveal_project_token` |

Suggested interface to implement behind when replacing Fernet:

```text
encrypt(plaintext: str, *, purpose: Literal["access","refresh","project_api"]) -> EncryptedBlob
decrypt(blob: EncryptedBlob) -> str
get_valid_access_token(connection_id) -> str   # refresh-as-needed
reveal_project_api_token(connection_id, project_id, *, actor) -> str  # audited
destroy_connection_secrets(connection_id) -> None
```

That lets you swap Stage A → C without rewriting OAuth or UI.

---

### What goes in secrets manager vs database

| Value | Secrets manager | Database (encrypted) | Config / env (non-secret) |
| --- | --- | --- | --- |
| KMS CMK id / Fernet master key | ✅ | ❌ | ❌ plaintext in git |
| DB password | ✅ | ❌ | ❌ |
| `phr_` / `pha_` / `phc_` per tenant | ❌ (too many, too dynamic) | ✅ ciphertext | ❌ |
| `APP_BASE_URL`, scopes, issuer | ❌ | ❌ | ✅ |
| CIMD URL (`client_id`) | ❌ | optional cache | ✅ |
| `phvt_` verification token | ✅ (if used) | ❌ | only reference in CIMD at publish time |

Dynamic per-user OAuth material → **encrypted DB**.  
Static infrastructure keys → **secrets manager / KMS**.

---

### Rotation & incident playbooks (write these into the prod runbook)

**Rotate app encryption key (Stage B+)**

1. Deploy dual-read (`key_version` v1 + v2).  
2. Mint new key as primary for new writes.  
3. Background job re-encrypts rows.  
4. Drop v1 after 100% migration.

**Rotate / revoke a single tenant’s PostHog access**

1. `DELETE` credential + project token rows (or destroy DEK).  
2. Set connection `needs_reauth`.  
3. User completes Connect again.

**Suspected leak of `TOKEN_ENCRYPTION_KEY` or CMK**

1. Rotate KMS/Fernet immediately.  
2. Re-encrypt all blobs.  
3. Force re-OAuth for high-risk tenants if ciphertext may have been exfiltrated **and** key was exposed (ciphertext alone is not enough without the key — but assume worst if DB dump + key both leaked).  
4. Ask affected users to rotate project API keys in PostHog if `phc_` may have been plaintext-exposed.

**Suspected leak of one `phc_` or `phr_`**

1. Disconnect that connection in your app.  
2. User revokes the OAuth grant / rotates project key in PostHog.  
3. Re-connect.

---

### Porting checklist — secrets specifically

- [ ] Confirm still **public client** (no `client_secret`) or deliberately switch to confidential client and store that secret **only** in secrets manager.  
- [ ] Move `TOKEN_ENCRYPTION_KEY` (or KMS id) out of developer `.env` into secrets manager / IAM.  
- [ ] Keep ciphertext columns; add `enc_alg` + `key_version`.  
- [ ] Centralize decrypt in one service; ban ad-hoc decrypt in routes/workers.  
- [ ] Gate “reveal instrumentation key” with authZ + audit log (who, when, which project).  
- [ ] Redact tokens in logging/APM/exception reporters.  
- [ ] Serialize refresh per connection; handle `invalid_grant` → re-auth UX.  
- [ ] On disconnect: hard-delete secrets (crypto-shred).  
- [ ] Document key rotation + incident steps in the prod runbook.  
- [ ] Backup/restore: backups contain ciphertext — protect backup encryption and who can load the KEK.  
- [ ] Never commit `.env`, DB dumps, or tunnel URLs with live tokens into git.

---

### Mapping POC files → production ownership

| POC | Production ownership |
| --- | --- |
| `app/crypto.py` | Credentials / crypto module + KMS adapter |
| `oauth_credentials` / `api_token_enc` columns | Same logical tables in Postgres |
| `get_valid_access_token()` | CredentialsService (refresh + decrypt) |
| `get_project_instrumentation()` | Audited “reveal secret” use case |
| `.env` `TOKEN_ENCRYPTION_KEY` | Secrets manager → injected at runtime |

---

## SQLite tables (persistence after OAuth)

| Table | Purpose |
| --- | --- |
| `tenants` | App tenant (POC: one demo row) |
| `oauth_states` | One-time `state` + PKCE `code_verifier` |
| `posthog_connections` | Org/region/`api_host`/status |
| `oauth_credentials` | Encrypted `pha_` / `phr_` |
| `posthog_projects` | Project ids + encrypted `phc_` |

---

## Quick reference — env vars

See also [README — Environment variables](../README.md#environment-variables) for “where to get each value.”

| Var | Required | Source | Local | Prod |
| --- | --- | --- | --- | --- |
| `APP_BASE_URL` | Yes | You (public HTTPS origin of this app) | Tunnel URL from cloudflared/ngrok | Stable product HTTPS origin |
| `TOKEN_ENCRYPTION_KEY` | Yes | **Generate** with Fernet (not PostHog) | Laptop `.env` | Secrets manager |
| `ALLOW_LOCALHOST_REDIRECTS` | No | You | `true` only if needed for DX | **`false`** |
| `ALLOW_DEBUG_REVEAL_KEYS` | No | You | `true` only for local key debug | **`false`** |
| `OAUTH_CLIENT_ID` | No | You, only if CIMD hosted elsewhere | Usually unset (derived from `APP_BASE_URL`) | Set only if CIMD off-app |
| `OAUTH_ISSUER` | No | PostHog fixed URL | `https://oauth.posthog.com` | Same |
| `DATABASE_PATH` | No | You | `./data/poc.db` | N/A if Postgres |
| `DEFAULT_TENANT_ID` / `DEFAULT_TENANT_NAME` | No | You invent for POC | Demo values | Replace with real identity |

**Hardcoded in `app/config.py` (not env):** `OAUTH_SCOPES`, `OAUTH_REQUIRED_ACCESS_LEVEL`. Edit there to tighten scopes for production.

```bash
# TOKEN_ENCRYPTION_KEY
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

No PostHog personal API key or `client_secret` is required for this CIMD + PKCE flow.

---

## Further reading

- [PostHog OAuth](https://posthog.com/docs/api/oauth)  
- [OAuth Authorization Server Metadata](https://oauth.posthog.com/.well-known/oauth-authorization-server)  
- Project API keys vs personal/OAuth tokens: OAuth Bearer for **API reads/writes**; `phc_…` for **SDK capture**
