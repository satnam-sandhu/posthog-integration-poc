from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.config import get_settings
from app.services.connections import get_valid_access_token
from app.services import posthog_oauth as ph

# Whitelisted PostHog reads for the playground. Paths are under /api/projects/{id}
# unless kind is absolute/org.
RESOURCES: dict[str, dict[str, str]] = {
    "me": {"label": "Current user", "kind": "absolute", "path": "/api/users/@me/"},
    "project": {"label": "Project", "kind": "project_root", "path": "/"},
    "event_definitions": {"label": "Event definitions", "kind": "project", "path": "/event_definitions/"},
    "property_definitions": {"label": "Property definitions", "kind": "project", "path": "/property_definitions/"},
    "persons": {"label": "Persons", "kind": "project", "path": "/persons/"},
    "insights": {"label": "Insights", "kind": "project", "path": "/insights/"},
    "dashboards": {"label": "Dashboards", "kind": "project", "path": "/dashboards/"},
    "feature_flags": {"label": "Feature flags", "kind": "project", "path": "/feature_flags/"},
    "cohorts": {"label": "Cohorts", "kind": "project", "path": "/cohorts/"},
    "session_recordings": {"label": "Session recordings", "kind": "project", "path": "/session_recordings/"},
    "actions": {"label": "Actions", "kind": "project", "path": "/actions/"},
    "annotations": {"label": "Annotations", "kind": "project", "path": "/annotations/"},
    "experiments": {"label": "Experiments", "kind": "project", "path": "/experiments/"},
    "surveys": {"label": "Surveys", "kind": "project", "path": "/surveys/"},
    "notebooks": {"label": "Notebooks", "kind": "project", "path": "/notebooks/"},
    "early_access_features": {
        "label": "Early access features",
        "kind": "project",
        "path": "/early_access_feature/",
    },
}

REDACT_KEYS = frozenset(
    {
        "api_token",
        "live_events_token",
        "secret",
        "secret_token",
        "personal_api_key",
        "access_token",
        "refresh_token",
        "password",
        "client_secret",
    }
)

PREFERRED_COLUMNS: dict[str, tuple[str, ...]] = {
    "event_definitions": ("name", "volume_30_day", "query_usage_30_day", "last_seen_at"),
    "property_definitions": ("name", "property_type", "is_numerical", "volume_30_day"),
    "persons": ("id", "name", "distinct_ids", "created_at"),
    "insights": ("id", "name", "short_id", "description", "updated_at"),
    "dashboards": ("id", "name", "description", "pinned"),
    "feature_flags": ("id", "key", "name", "active", "rollout_percentage"),
    "cohorts": ("id", "name", "count", "is_static"),
    "session_recordings": ("id", "distinct_id", "start_time", "recording_duration"),
    "actions": ("id", "name", "description"),
    "annotations": ("id", "content", "date_marker", "scope"),
    "experiments": ("id", "name", "feature_flag_key", "start_date"),
    "surveys": ("id", "name", "type", "archived"),
    "notebooks": ("id", "title", "short_id", "created_at"),
    "early_access_features": ("id", "name", "stage"),
}

OBJECT_FIELDS: dict[str, tuple[str, ...]] = {
    "me": (
        "email",
        "first_name",
        "last_name",
        "uuid",
        "distinct_id",
        "is_staff",
        "is_active",
        "date_joined",
    ),
    "project": (
        "id",
        "name",
        "uuid",
        "organization",
        "timezone",
        "created_at",
        "updated_at",
    ),
}

DEFAULT_HOGQL = """SELECT event, count() AS events, uniq(distinct_id) AS users
FROM events
WHERE timestamp > now() - INTERVAL 7 DAY
GROUP BY event
ORDER BY events DESC
LIMIT 40"""

HOGQL_RECIPES: list[dict[str, str]] = [
    {
        "id": "event_volume",
        "title": "Event volume + unique users (7d)",
        "helix": "Live event-contract analog: names Helix KPI alignment can later match.",
        "query": DEFAULT_HOGQL,
    },
    {
        "id": "activation_rate",
        "title": "User rate (numerator / denominator)",
        "helix": "Playbook `kpi_activation_rate`: activated_users / new_users. Swap in real event names.",
        "query": """SELECT
  uniqIf(distinct_id, event = 'signed_up') AS denominator_users,
  uniqIf(distinct_id, event = 'activation_event') AS numerator_users,
  if(denominator_users = 0, NULL, numerator_users / denominator_users) AS rate
FROM events
WHERE timestamp > now() - INTERVAL 7 DAY
  AND event IN ('signed_up', 'activation_event')""",
    },
    {
        "id": "two_event_funnel",
        "title": "Same-user sequence (A then B, 7d)",
        "helix": "Journey-style KPI: users who did step A and later step B in the window.",
        "query": """SELECT
  uniqIf(person_id, event = 'signed_up') AS step_a,
  uniqIf(person_id, event = 'activation_event') AS step_b
FROM events
WHERE timestamp > now() - INTERVAL 7 DAY
  AND event IN ('signed_up', 'activation_event')""",
    },
]


class ExploreError(Exception):
    def __init__(self, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def catalog() -> list[dict[str, str]]:
    return [{"id": key, "label": spec["label"]} for key, spec in RESOURCES.items()]


async def fetch_resource(tenant_id: str, resource: str, *, limit: int = 50) -> dict[str, Any]:
    if resource not in RESOURCES:
        raise ExploreError(f"Unknown resource: {resource}", status_code=404)
    access_token, connection = await _require_ready(tenant_id)
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        payload = await _get_resource(
            resource=resource,
            connection=connection,
            access_token=access_token,
            limit=limit,
            client=client,
        )
    return _package(resource, payload, connection)


async def fetch_overview(tenant_id: str, *, limit: int = 20) -> dict[str, Any]:
    access_token, connection = await _require_ready(tenant_id)
    settings = get_settings()

    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        keys = list(RESOURCES)
        fetched = await asyncio.gather(
            *[
                _safe_get(key, connection, access_token, limit, client)
                for key in keys
            ]
        )

    sections = []
    for key, item in zip(keys, fetched, strict=True):
        sections.append(item)
    return {
        "project_id": connection["selected_project_id"],
        "project_name": connection.get("selected_project_name"),
        "api_host": connection["api_host"],
        "region": connection.get("region"),
        "organization_name": connection.get("organization_name"),
        "sections": sections,
        "default_hogql": DEFAULT_HOGQL,
    }


async def run_hogql(tenant_id: str, query: str) -> dict[str, Any]:
    sql = (query or "").strip()
    if not sql:
        raise ExploreError("Query is empty")
    access_token, connection = await _require_ready(tenant_id)
    payload = await _hogql(connection, access_token, sql)
    return {
        "ok": True,
        "resource": "query",
        "label": "HogQL query",
        "query": sql,
        **_summarize_query(payload),
    }


async def fetch_workspace(tenant_id: str) -> dict[str, Any]:
    """Helix-oriented slice: live events, saved insights, HogQL recipes."""
    access_token, connection = await _require_ready(tenant_id)
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        events_pack, insights_pack, volume = await asyncio.gather(
            _safe_get("event_definitions", connection, access_token, 100, client),
            _safe_get("insights", connection, access_token, 40, client),
            _safe_hogql(connection, access_token, DEFAULT_HOGQL),
        )
    return {
        "project_id": connection["selected_project_id"],
        "project_name": connection.get("selected_project_name"),
        "api_host": connection["api_host"],
        "region": connection.get("region"),
        "organization_name": connection.get("organization_name"),
        "events": events_pack,
        "volumes": volume,
        "insights": insights_pack,
        "recipes": HOGQL_RECIPES,
        "default_hogql": DEFAULT_HOGQL,
    }


async def probe_kpi_events(
    tenant_id: str,
    *,
    events: list[str],
    window_days: int = 7,
) -> dict[str, Any]:
    """Check whether KPI-style event names exist and have volume (Helix required_events)."""
    names = [item.strip() for item in events if isinstance(item, str) and item.strip()]
    names = names[:8]
    if not names:
        raise ExploreError("Provide at least one event name from a suggested KPI.")
    window_days = max(1, min(int(window_days), 90))
    access_token, connection = await _require_ready(tenant_id)
    settings = get_settings()
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        defs = await _safe_get("event_definitions", connection, access_token, 100, client)
    defined = {
        str(row.get("name"))
        for row in (defs.get("rows") or [])
        if isinstance(row, dict) and row.get("name")
    }
    in_list = ", ".join(_hogql_str(name) for name in names)
    volume_sql = f"""SELECT event, count() AS events, uniq(distinct_id) AS users
FROM events
WHERE timestamp > now() - INTERVAL {window_days} DAY
  AND event IN ({in_list})
GROUP BY event
ORDER BY events DESC"""
    volume = await _safe_hogql(connection, access_token, volume_sql)
    volume_by_event = {
        str(row.get("event")): row
        for row in (volume.get("rows") or [])
        if isinstance(row, dict) and row.get("event") is not None
    }
    checks = []
    for name in names:
        vol = volume_by_event.get(name) or {}
        checks.append(
            {
                "event": name,
                "in_definitions": name in defined,
                "events_in_window": vol.get("events") or 0,
                "users_in_window": vol.get("users") or 0,
            }
        )
    rate = None
    rate_sql = None
    if len(names) >= 2:
        den, num = names[0], names[1]
        rate_sql = f"""SELECT
  uniqIf(distinct_id, event = {_hogql_str(den)}) AS denominator_users,
  uniqIf(distinct_id, event = {_hogql_str(num)}) AS numerator_users,
  if(denominator_users = 0, NULL, numerator_users / denominator_users) AS rate
FROM events
WHERE timestamp > now() - INTERVAL {window_days} DAY
  AND event IN ({_hogql_str(den)}, {_hogql_str(num)})"""
        rate = await _safe_hogql(connection, access_token, rate_sql)
    return {
        "ok": True,
        "window_days": window_days,
        "checks": checks,
        "volume": volume,
        "rate": rate,
        "rate_sql": rate_sql,
        "note": (
            "Line 1 = denominator (e.g. signed_up / new_users). "
            "Line 2 = numerator (e.g. activation). Helix playbook activation_rate is activated / new."
        ),
    }


async def _hogql(
    connection: dict[str, Any],
    access_token: str,
    sql: str,
    *,
    project_id: int | None = None,
) -> Any:
    pid = project_id if project_id is not None else connection["selected_project_id"]
    return await ph.api_post(
        api_host=connection["api_host"],
        path=f"/api/projects/{pid}/query/",
        access_token=access_token,
        json_body={"query": {"kind": "HogQLQuery", "query": sql}},
    )


async def _safe_hogql(
    connection: dict[str, Any],
    access_token: str,
    sql: str,
    *,
    project_id: int | None = None,
) -> dict[str, Any]:
    try:
        payload = await _hogql(connection, access_token, sql, project_id=project_id)
        return {"ok": True, "query": sql, "project_id": project_id, **_summarize_query(payload)}
    except ph.PostHogOAuthError as exc:
        return {
            "ok": False,
            "query": sql,
            "project_id": project_id,
            "error": str(exc),
            "status_code": exc.status_code,
            "detail": _redact(exc.payload) if isinstance(exc.payload, (dict, list)) else exc.payload,
        }


def _hogql_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


async def _require_ready(tenant_id: str) -> tuple[str, dict[str, Any]]:
    try:
        access_token, connection = await get_valid_access_token(tenant_id)
    except LookupError as exc:
        raise ExploreError("No PostHog connection. Connect first.", status_code=409) from exc
    if not connection.get("selected_project_id"):
        raise ExploreError("Select a project on the connect page first.", status_code=409)
    if connection.get("status") not in {"active", "pending_project"}:
        raise ExploreError("Connection is not usable; reconnect PostHog.", status_code=409)
    return access_token, connection


async def _safe_get(
    resource: str,
    connection: dict[str, Any],
    access_token: str,
    limit: int,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    try:
        payload = await _get_resource(
            resource=resource,
            connection=connection,
            access_token=access_token,
            limit=limit,
            client=client,
        )
        return _package(resource, payload, connection)
    except ph.PostHogOAuthError as exc:
        return {
            "ok": False,
            "resource": resource,
            "label": RESOURCES[resource]["label"],
            "error": str(exc),
            "status_code": exc.status_code,
            "detail": _redact(exc.payload) if isinstance(exc.payload, (dict, list)) else exc.payload,
        }


async def _get_resource(
    *,
    resource: str,
    connection: dict[str, Any],
    access_token: str,
    limit: int,
    client: httpx.AsyncClient,
) -> Any:
    spec = RESOURCES[resource]
    project_id = connection["selected_project_id"]
    kind = spec["kind"]
    if kind == "absolute":
        path = spec["path"]
        params = None
    elif kind == "project_root":
        path = f"/api/projects/{project_id}/"
        params = None
    else:
        path = f"/api/projects/{project_id}{spec['path']}"
        params = {"limit": limit}
    return await ph.api_get(
        api_host=connection["api_host"],
        path=path,
        access_token=access_token,
        params=params,
        client=client,
    )


def _package(resource: str, payload: Any, connection: dict[str, Any]) -> dict[str, Any]:
    clean = _redact(payload)
    summary = _summarize(resource, clean)
    return {
        "ok": True,
        "resource": resource,
        "label": RESOURCES[resource]["label"],
        "project_id": connection["selected_project_id"],
        **summary,
    }


def _summarize(resource: str, payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and isinstance(payload.get("results"), list):
        rows = payload["results"]
        count = payload.get("count", len(rows))
        columns = _columns(resource, rows)
        return {
            "kind": "list",
            "count": count,
            "columns": columns,
            "rows": [_project_row(row, columns) for row in rows],
            "next": payload.get("next"),
        }
    if isinstance(payload, list):
        columns = _columns(resource, payload)
        return {
            "kind": "list",
            "count": len(payload),
            "columns": columns,
            "rows": [_project_row(row, columns) for row in payload],
        }
    if isinstance(payload, dict):
        keys = _object_keys(resource, payload)
        return {
            "kind": "object",
            "count": 1,
            "columns": ["field", "value"],
            "rows": [{"field": key, "value": _cell(payload.get(key))} for key in keys],
            "raw": payload,
        }
    return {"kind": "raw", "count": 0, "columns": [], "rows": [], "raw": payload}


def _summarize_query(payload: Any) -> dict[str, Any]:
    clean = _redact(payload)
    if not isinstance(clean, dict):
        return {"kind": "raw", "columns": [], "rows": [], "raw": clean}
    columns = clean.get("columns") or []
    results = clean.get("results") or clean.get("results_preview") or []
    if isinstance(columns, list) and columns and isinstance(results, list):
        col_names = [str(c) for c in columns]
        rows = []
        for item in results:
            if isinstance(item, list):
                rows.append({col_names[i]: _cell(item[i]) for i in range(min(len(col_names), len(item)))})
            elif isinstance(item, dict):
                rows.append({k: _cell(item.get(k)) for k in col_names})
        return {"kind": "list", "count": len(rows), "columns": col_names, "rows": rows, "raw": clean}
    return _summarize("query", clean)


def _object_keys(resource: str, payload: dict[str, Any]) -> list[str]:
    preferred = OBJECT_FIELDS.get(resource, ())
    keys = [key for key in preferred if key in payload]
    if keys:
        return keys
    skip = {"query", "filters", "tiles", "results"}
    return [key for key in payload.keys() if key not in skip][:16]


def _columns(resource: str, rows: list[Any]) -> list[str]:
    preferred = PREFERRED_COLUMNS.get(resource, ())
    keys: list[str] = []
    sample = next((r for r in rows if isinstance(r, dict)), None)
    available = set(sample.keys()) if sample else set()
    for col in preferred:
        if col in available:
            keys.append(col)
    if not keys and sample:
        keys = [k for k in sample.keys() if k not in {"query", "filters", "tiles"}][:8]
    return keys


def _project_row(row: Any, columns: list[str]) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {"value": _cell(row)}
    return {col: _cell(row.get(col)) for col in columns}


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, list):
        if not value:
            return []
        if all(isinstance(x, (str, int, float, bool)) or x is None for x in value):
            return value[:8]
        return f"{len(value)} items"
    if isinstance(value, dict):
        if "name" in value:
            return value.get("name")
        if "email" in value:
            return value.get("email")
        return "{…}"
    return str(value)


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if str(key).lower() in REDACT_KEYS:
                out[key] = "***"
            else:
                out[key] = _redact(item)
        return out
    if isinstance(value, list):
        return [_redact(item) for item in value[:200]]
    return value
