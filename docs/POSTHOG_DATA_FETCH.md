# PostHog: what data you can fetch, formats, and features

Reference for pulling analytics and product data from PostHog after OAuth (or with a personal / project API key). This Connect POC stores `pha_` / `phr_` for later REST reads and `phc_` for SDK capture; it does **not** call product-data endpoints yet.

**Primary online docs**

| Topic | URL |
| --- | --- |
| API overview | https://posthog.com/docs/api |
| OAuth integration | https://posthog.com/docs/api/oauth |
| API queries (`/query`) | https://posthog.com/docs/api/queries |
| Product analytics API | https://posthog.com/docs/product-analytics/surfaces/api |
| Batch exports | https://posthog.com/docs/cdp/batch-exports |
| On-demand file download exports | https://posthog.com/docs/api/file-download-batch-exports |
| HogQL / SQL editor | https://posthog.com/docs/product-analytics/sql |
| Queryable warehouse tables | https://posthog.com/docs/data-warehouse/sources/posthog |
| OpenAPI / Swagger / Redoc | Linked from https://posthog.com/docs/api (when logged in) |
| OAuth server metadata (scopes) | https://oauth.posthog.com/.well-known/oauth-authorization-server |

**API hosts**

| Region | Private API (reads / CRUD) | Public capture / flags |
| --- | --- | --- |
| US Cloud | `https://us.posthog.com` | `https://us.i.posthog.com` |
| EU Cloud | `https://eu.posthog.com` | `https://eu.i.posthog.com` |
| Self-hosted | Your instance URL | Same host (typically) |

This POC stores the connection’s `api_host` after OAuth so you call the correct region.

---

## 1. Authentication for fetching data

There are three auth modes for **private** APIs (anything that reads insights, persons, recordings, etc.):

| Method | Token prefix | Best for | Docs |
| --- | --- | --- | --- |
| **OAuth access token** | `pha_` (+ refresh `phr_`) | Apps other users connect (this POC) | [OAuth](https://posthog.com/docs/api/oauth) |
| **Personal API key** | `phx_` | Your own scripts / automations | [API overview](https://posthog.com/docs/api) |
| **Project secret API key** | `phs_` | Server-to-server, not tied to a user (e.g. Endpoints) | [API overview](https://posthog.com/docs/api) |

Send as:

```http
Authorization: Bearer <pha_… or phx_… or phs_…>
```

**Project API key** (`phc_…`) is for **public** capture / flag evaluation (`/i/v0/e`, `/flags`), not for private analytics reads.

### Scopes this POC requests

From `app/config.py` via `get_oauth_scopes()`: **every** scope in PostHog’s live
[`scopes_supported`](https://oauth.posthog.com/.well-known/oauth-authorization-server)
list (all `*:read` and `*:write`, plus `openid` / `profile` / `email`). A local
snapshot fallback lives in `OAUTH_SCOPE_LIST` if metadata fetch fails.

Re-authorize (Disconnect → Connect) after changing scopes so the stored `pha_`
token carries the new grant.

### Scopes for common fetch use cases

| Goal | Typical scopes |
| --- | --- |
| HogQL / trends / funnels via `/query` | `query:read` |
| List / refresh saved insights | `insight:read` (`insight:write` to create/update) |
| Persons | `person:read` |
| Cohorts | `cohort:read` |
| Session recordings | `session_recording:read` |
| Feature flags (config) | `feature_flag:read` |
| Experiments | `experiment:read` |
| Dashboards | `dashboard:read` |
| Actions / event definitions | `action:read`, `event_definition:read`, `property_definition:read` |
| Batch / file exports | `batch_export:read` / `batch_export:write` |
| Error tracking, surveys, LLM analytics, etc. | Matching `*:read` scopes from OAuth metadata |

Full live list: [OAuth authorization server metadata](https://oauth.posthog.com/.well-known/oauth-authorization-server) → `scopes_supported`.

---

## 2. Three ways to get data (pick by volume & use case)

| Path | What it’s for | Typical response format | Not for |
| --- | --- | --- | --- |
| **A. Query API** `POST /api/projects/:id/query/` | Ad-hoc analytics, KPIs, embedded charts | **JSON** result sets | Bulk ETL / multi-thousand-row scheduled dumps |
| **B. Resource REST APIs** | Persons, insights, flags, recordings, cohorts, … | **JSON** (paginated `results`) | Dumping entire event history |
| **C. Batch exports / file downloads** | ETL, warehouse sync, large historical pulls | **Parquet**, **JSON Lines** (+ DB tables for warehouse destinations) | Low-latency single-user dashboards |

PostHog is explicit: **`/query` is not a supported export mechanism.** Use [batch exports](https://posthog.com/docs/cdp/batch-exports) or [file download batch exports](https://posthog.com/docs/api/file-download-batch-exports) for bulk/recurring pulls.

---

## 3. Path A — Query API (JSON analytics)

**Endpoint:** `POST /api/projects/:project_id/query/`  
**Docs:** https://posthog.com/docs/api/queries  
**Product guide:** https://posthog.com/docs/product-analytics/surfaces/api

### Request shape (JSON)

```json
{
  "query": {
    "kind": "HogQLQuery",
    "query": "select event, count() from events group by event order by count() desc limit 10"
  },
  "name": "top_events_last_period",
  "refresh": "blocking",
  "client_query_id": "optional-client-id"
}
```

### Query kinds (`query.kind`)

| Kind | What you get |
| --- | --- |
| `HogQLQuery` | Arbitrary SQL over PostHog tables / warehouse |
| `EventsQuery` | Raw event retrieval (UI-style) |
| `TrendsQuery` | Time-series trends |
| `FunnelsQuery` | Conversion funnels |
| `RetentionQuery` | Retention cohorts |
| `PathsQuery` | User journey paths |

Insight-style nodes (trends, funnels, retention, paths, stickiness, lifecycle) map to what you can build in the UI — anything you can chart there, you can run over this API.

### Response format

Always **JSON**. Shape depends on `kind`, but commonly includes:

- `results` — rows / series / funnel steps
- `is_cached`, `cache_key`, `cache_target_age`, `last_refresh`, `next_allowed_client_refresh`
- `timings` — when available
- For async: `query_status` with `id` and `complete`; poll `GET /api/projects/:id/query/:query_id/`

### Query features

| Feature | Details |
| --- | --- |
| **Caching / refresh modes** | `blocking` (default), `async`, `force_blocking`, `force_async`, `force_cache`, `lazy_async`, `async_except_on_cache_miss` |
| **Async execution** | Start with `refresh: async`, poll by query id; cancel with `DELETE …/query/:query_id/` |
| **Dashboard filters** | `filters_override`, `variables_override` |
| **Named queries** | `name` appears in `query_log` for debugging |
| **Row limits** | Default ~100 rows; you can set `LIMIT` up to **50,000** per query |
| **Pagination** | Programmatic callers must use **keyset** pagination on `timestamp` (events) / `id` (persons). **`OFFSET` is rejected** for personal API keys (HTTP 400) and may be rejected for OAuth too |
| **Materialized views** | Precompute heavy aggregations in the warehouse, then query the view |
| **Concurrency / time** | ~3 concurrent queries/project, ~10s max execution, queue wait up to ~30s |

### Rate limits (`/query`)

- **2,400 requests / hour**
- **240 / minute**
- Higher limits / productized APIs: PostHog’s **Endpoints** product (see API overview); for bulk volume use batch exports.

### Example (OAuth token from this POC)

```bash
curl -X POST "$API_HOST/api/projects/$PROJECT_ID/query/" \
  -H "Authorization: Bearer $PHA_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "query": {
      "kind": "HogQLQuery",
      "query": "select count() from events where timestamp > now() - interval 7 day"
    },
    "name": "events_last_7d"
  }'
```

---

## 4. What you can query with HogQL (data warehouse tables)

**Docs:** https://posthog.com/docs/data-warehouse/sources/posthog  
**SQL reference:** https://posthog.com/docs/product-analytics/sql

Core **product** tables (always available in-project):

| Table | Data |
| --- | --- |
| `events` | Every captured event (`uuid`, `event`, `properties`, `timestamp`, `distinct_id`, `person_id`, session joins, groups, …) |
| `persons` | People / user profiles (`id`, `properties`, `is_identified`, `created_at`, `last_seen_at`, …) |
| `groups` | Group analytics entities (`index`, `key`, `properties`, …) |
| `sessions` | Session aggregates (duration, entry URL, UTMs, pageviews, bounce, web vitals, …) |
| `session_replay_features` | Replay behavioral metrics (clicks, rage clicks, scroll, network errors, …) |
| `query_log` | Your query performance metadata (duration, bytes read, exceptions, …) |

Also queryable:

- **`raw_session_replay_events`** and related replay tables (via SQL editor / HogQL)
- **External warehouse sources** you connected (Stripe, HubSpot, Snowflake, etc.) — joinable in SQL
- **Materialized / saved views**
- Many **`system.*`** tables (actions, annotations, batch exports, dashboards, error tracking issues, notebooks, …) — see warehouse docs TOC

Discover schema live:

```sql
SELECT * FROM system.information_schema.tables
SELECT * FROM system.information_schema.columns WHERE table_name = 'events'
```

Special event families you’ll see in `events` (examples):

- Autocapture: `$autocapture` (+ `elements_chain`)
- Error tracking: `$exception`
- AI / LLM observability: `$ai_generation`, `$ai_span`, `$ai_embedding`, …

---

## 5. Path B — Resource REST APIs (JSON CRUD / lists)

All return **JSON**. List endpoints are **cursor-paginated** (`next` / `previous` / `results`). Full catalog: OpenAPI from https://posthog.com/docs/api.

### Product analytics & insights

| Resource | Base path | Docs |
| --- | --- | --- |
| Run any insight query | `POST …/query/` | [Queries](https://posthog.com/docs/api/queries) |
| Saved insights | `…/insights/` | [Insights](https://posthog.com/docs/api/insights) |
| Dashboards | `…/environments/:id/dashboards/` (and related) | [Core / dashboards](https://posthog.com/docs/api/core) |
| Actions | `…/actions/` | [Actions](https://posthog.com/docs/api/actions) |
| Annotations | `…/annotations/` | Annotations API |
| Event / property definitions | `…/event_definitions/`, `…/property_definitions/` | API overview tips |

Insights API features: list/create/update/delete, sharing, thresholds, activity, analyze, suggestions, bulk delete/restore/tags.

### People & segmentation

| Resource | Base path | Docs |
| --- | --- | --- |
| Persons | `…/persons/` | [Persons](https://posthog.com/docs/api/persons) |
| Cohorts | `…/cohorts/` | [Cohorts](https://posthog.com/docs/api/cohorts) |
| Groups | project-scoped group endpoints | API reference |

Persons features include: list/get/patch, activity, properties timeline, batch by distinct id/uuid, bulk delete, split, update/delete property, cohorts membership, etc. Prefer capture/`$set` for creating persons; use Persons API mainly to **read** and manage.

### Session replay

| Resource | Base path | Docs |
| --- | --- | --- |
| Recordings | `…/session_recordings/` | [Replay](https://posthog.com/docs/api/replay) |
| Playlists | `…/session_recording_playlists/` | same |
| Summaries | `…/session_summaries/…` | same |

Returns **metadata** and playlist membership as JSON; actual replay media is served via PostHog’s player / blob URLs (not a simple “download all sessions as CSV” API). For session **tables**, use HogQL (`sessions`, `session_replay_features`) or batch-export the **sessions** model.

### Feature flags & experiments

| Resource | Base path | Docs |
| --- | --- | --- |
| Feature flags | `…/feature_flags/` | [Feature flags](https://posthog.com/docs/api/feature-flags) |
| Runtime evaluation | Public `POST /flags` (project token) | [API overview](https://posthog.com/docs/api) |
| Experiments | `…/experiments/` | [Experiments](https://posthog.com/docs/api/experiments) |

Flag config APIs return JSON (key, variants, rollout, remote config, status, versions, activity). Runtime evaluation for end users uses the **public** flags endpoint with `phc_`, not `pha_`.

### Other fetchable product surfaces (JSON)

Scopes exist for many more areas (see OAuth `scopes_supported`), including:

| Area | Example scope | Typical data |
| --- | --- | --- |
| Surveys | `survey:read` | Survey definitions / responses APIs |
| Error tracking | `error_tracking:read` | Issues, `$exception` analytics |
| Web analytics | `web_analytics:read` | Web metrics APIs / SQL on `sessions` |
| Revenue analytics | `revenue_analytics:read` | Revenue tables / APIs |
| LLM analytics | `llm_analytics:read` | AI event analytics |
| Notebooks | `notebook:read` | Notebook objects |
| Hog functions / flows | `hog_function:read`, `hog_flow:read` | CDP pipeline config |
| Warehouse objects | `warehouse_*:read` | External tables / views metadata |
| Activity logs | `activity_log:read` | Audit-style activity |
| Exports (legacy/misc) | `export:read` | Export jobs |

Treat OpenAPI as the source of truth for exact paths and payloads.

### Org / project metadata (already used by this POC)

| Call | Purpose |
| --- | --- |
| `GET /api/projects/` | List projects + project `api_token` (`phc_`) |
| `GET /api/projects/@current/` | Current project fallback |
| `GET /api/projects/{id}/` | Hydrate one project |
| `GET …/oauth/userinfo/` | OIDC profile (email, etc.) |
| `GET /api/users/@me/` | Current user (personal key / session style) |

---

## 6. Path C — Bulk export formats & destinations

### 6.1 Scheduled batch exports

**Docs:** https://posthog.com/docs/cdp/batch-exports

**Models you can export**

| Model | Meaning |
| --- | --- |
| `events` | Immutable event stream (default) |
| `persons` | Mutable person ↔ distinct_id mappings + properties |
| `sessions` | Session-level aggregates |

**Destinations** (as of PostHog’s batch-export destination types):

- AWS S3 / S3-compatible (R2, GCS, MinIO, Spaces, …)
- BigQuery
- Snowflake
- Redshift
- Postgres
- Databricks
- Azure Blob
- HTTP
- Workflows (and related)

**Features:** scheduled frequencies (e.g. 5m / 15m / hourly / daily / weekly), retries, backfills, event include/exclude filters, progress tracking, resiliency via Temporal workers.

**Formats by destination family**

| Destination family | Output format |
| --- | --- |
| **S3 / S3-compatible / Azure Blob / file download** | **JSON Lines** or **Apache Parquet** |
| **BigQuery / Snowflake / Redshift / Postgres / Databricks** | Native **tables / rows** (load/merge into warehouse) |
| **HTTP** | Batched HTTP payloads to your endpoint |

**S3 file options** ([S3 docs](https://posthog.com/docs/cdp/batch-exports/s3)):

| Option | Values / notes |
| --- | --- |
| Format | `JSONLines`, `Parquet` |
| Compression | e.g. `gzip`, `brotli`, `zstd`, `lz4`, `snappy` (format-dependent; JSONL often gzip/brotli) |
| Max file size | Split into multiple parts + `manifest.json` |
| Key prefix templates | `{year}`, `{month}`, `{day}`, `{hour}`, `{table}`, `{data_interval_start}`, … |
| Encryption (AWS) | `AES256` / `aws:kms` |

Recommended combo from PostHog: **Parquet + zstd** for size/speed.

### 6.2 On-demand file download (API)

**Docs:** https://posthog.com/docs/api/file-download-batch-exports

Create a one-off export, poll status, download parts:

```http
POST /api/projects/:project_id/file_download_batch_exports/
GET  /api/projects/:project_id/file_download_batch_exports/:id/
GET  /api/projects/:project_id/file_download_batch_exports/:id/download/
```

**Request knobs (typical):**

| Field | Values |
| --- | --- |
| `model` | `events`, `persons`, `sessions` |
| `file.format` | `Parquet` or `JSONLines` |
| `file.compression` | `zstd`, `gzip`, `brotli`, `lz4`, `snappy` (JSONL: usually `gzip` / `brotli`) |
| `file.max_size_mb` | Optional part splitting |
| `data_interval_start` / `end` | ISO 8601; range often capped (~1 week for on-demand) |
| `include` / `exclude` | Event-name filters (events model) |
| `hogql_query` | Optional HogQL-shaped filter (where supported) |

**Download format:** binary file stream of the chosen Parquet/JSONL (+ compression), not a JSON API envelope.

Scopes: `batch_export:read` / `batch_export:write`.

---

## 7. Format cheat sheet

| Need | Format you get | Mechanism |
| --- | --- | --- |
| KPI / chart for Helix UI | **JSON** (`results`) | `/query` or `/insights` |
| Person profile lookup | **JSON** | `/persons` or HogQL |
| Flag configuration | **JSON** | `/feature_flags` |
| Flag evaluation at runtime | **JSON** from public API | `/flags` + `phc_` |
| Recording list / metadata | **JSON** | `/session_recordings` |
| Full event history to warehouse | **Parquet / JSONL / SQL table** | Batch export |
| One-off dump for analysis | **Parquet / JSONL** | File download batch export |
| Live push to Slack / webhook | Event payloads (CDP) | Real-time destinations / webhooks (not `/query`) |
| Schema discovery | **JSON** or HogQL rows | OpenAPI, `event_definition`, `information_schema` |

There is no first-class “export everything as CSV via `/query`” path. Prefer Parquet/JSONL exports or warehouse destinations for tabular dumps.

---

## 8. Rate limits (private APIs)

From [API overview](https://posthog.com/docs/api):

| Category | Limit |
| --- | --- |
| Analytics (insights, persons, recordings, …) | **240/min**, **1,200/hour** |
| Query endpoint | **240/min**, **2,400/hour** (+ concurrency / execution caps above) |
| `events/values` | **60/min**, **300/hour** |
| Feature flag local evaluation | **600/min** |
| Other CRUD | **480/min**, **4,800/hour** |
| Public capture `/e`, `/flags` | No request-level rate limit (billing / ingestion protections still apply) |

Limits are **per team/organization**, shared across keys and users.

---

## 9. Mapping to this Connect POC

| Stored credential | Use when fetching |
| --- | --- |
| `pha_` (access) | `Authorization: Bearer` on private REST / query / exports |
| `phr_` (refresh) | Renew `pha_` via OAuth token endpoint |
| `phc_` (project) | Instrument SDKs / public capture — **not** for reading insights |
| `api_host` on connection | `https://us.posthog.com` or `https://eu.posthog.com` |

Current OAuth scopes request **all** PostHog `scopes_supported` (read + write). After changing scopes, **re-authorize** so the stored token reflects the new grant.

Helper already intended for future reads: `get_valid_access_token()` in `app/services/connections.py`.

---

## 10. Recommended patterns for a Helix-style product

1. **Dashboards / conversational KPIs** → `POST …/query/` with named HogQL or insight kinds; cache aggressively; stay under row limits.
2. **Saved charts sync** → Insights + Dashboards REST.
3. **User 360** → Persons + HogQL joins; optional Cohort APIs.
4. **Nightly warehouse / BI** → Batch export `events` (+ `persons` / `sessions`) to S3/BigQuery/Snowflake as **Parquet**.
5. **Occasional analyst dump** → File download batch export API (**Parquet** preferred).
6. **Never** build a connector that pages millions of rows through `/query` — PostHog may rate-limit or reject export-like traffic.

---

## 11. Quick link index

| Doc | Link |
| --- | --- |
| API overview | https://posthog.com/docs/api |
| OAuth | https://posthog.com/docs/api/oauth |
| Queries | https://posthog.com/docs/api/queries |
| Product analytics API | https://posthog.com/docs/product-analytics/surfaces/api |
| Insights | https://posthog.com/docs/api/insights |
| Persons | https://posthog.com/docs/api/persons |
| Cohorts | https://posthog.com/docs/api/cohorts |
| Session replay | https://posthog.com/docs/api/replay |
| Feature flags | https://posthog.com/docs/api/feature-flags |
| Experiments | https://posthog.com/docs/api/experiments |
| Actions | https://posthog.com/docs/api/actions |
| Batch exports | https://posthog.com/docs/cdp/batch-exports |
| S3 export formats | https://posthog.com/docs/cdp/batch-exports/s3 |
| BigQuery export | https://posthog.com/docs/cdp/batch-exports/bigquery |
| Redshift export | https://posthog.com/docs/cdp/batch-exports/redshift |
| File download exports | https://posthog.com/docs/api/file-download-batch-exports |
| HogQL / SQL | https://posthog.com/docs/product-analytics/sql |
| Warehouse tables | https://posthog.com/docs/data-warehouse/sources/posthog |
| OAuth scopes (live) | https://oauth.posthog.com/.well-known/oauth-authorization-server |

---

*Compiled from PostHog public docs for this repo’s connect flow. Destination lists and scopes evolve — prefer the live links above when implementing.*
