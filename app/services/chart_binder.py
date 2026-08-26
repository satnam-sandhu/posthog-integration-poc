from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.services import explore as explore_svc
from app.services import posthog_oauth as ph

# Match live PostHog insights to Helix KPIs. Names are hints; events are the contract.
_RULES: list[dict[str, Any]] = [
    {
        "id": "deploy_funnel",
        "kpi_sort": 3,
        "need_all": ("deployment_started", "deployment_upload_successful"),
        "prefer_name": "deployment funnel",
        "prefer_funnel": True,
    },
    {
        "id": "deploy_volume",
        "kpi_sort": 5,
        "need_all": ("deployment_upload_successful",),
        "forbid": frozenset({"deployment_started"}),
        "prefer_name": "successful deployment",
    },
    {
        "id": "cli_build_success",
        "extra_group": "CLI",
        "need_all": ("cli_build_completed", "cli_build_failed"),
        "prefer_name": "build success",
    },
    {
        "id": "cli_onboarding",
        "extra_group": "CLI",
        "need_all": ("cli_init_completed", "cli_dev_started", "cli_build_completed"),
        "prefer_name": "onboarding funnel",
        "prefer_funnel": True,
    },
    {
        "id": "studio_activation",
        "extra_group": "Studio",
        "need_all": ("activation_project_connected", "activation_studio_entered"),
        "prefer_name": "activation funnel",
        "prefer_funnel": True,
    },
    {
        "id": "studio_usage_activation",
        "extra_group": "Studio",
        "need_all": ("activation_app_launched", "activation_project_connected"),
        "prefer_name": "activation funnel",
        "prefer_funnel": True,
    },
    {
        "id": "web_cloud_intent",
        "extra_group": "Web",
        "need_all": ("activation_page_viewed", "biz_pricing_cta_clicked"),
        "prefer_name": "cloud conversion",
        "prefer_funnel": True,
        "note": "intent, not paid",
    },
    {
        "id": "studio_test_pass",
        "extra_group": "Studio",
        "need_all": ("core_test_case_run",),
        "prefer_name": "test pass",
    },
]


async def bind_posthog_charts(
    connection: dict[str, Any],
    access_token: str,
    projects: list[dict[str, Any]],
) -> dict[str, Any]:
    timeout = httpx.Timeout(max(45.0, get_settings().http_timeout_seconds))
    async with httpx.AsyncClient(timeout=timeout) as client:
        catalogs = await asyncio.gather(
            *[
                _project_tiles(connection, access_token, int(p["project_id"]), str(p["name"]), client)
                for p in projects
            ]
        )
        tiles = [t for group in catalogs for t in group]
        picked: dict[str, dict[str, Any]] = {}
        for rule in _RULES:
            match = _best(tiles, rule)
            if match:
                picked[str(rule["id"])] = {**match, "rule": rule["id"], "note": rule.get("note")}
        hydrated = list(
            await asyncio.gather(
                *[
                    _hydrate(
                        connection,
                        access_token,
                        row,
                        client,
                        project_ids=[int(p["project_id"]) for p in projects],
                    )
                    for row in picked.values()
                ]
            )
        )

    by_kpi: dict[int, dict[str, Any]] = {}
    extras: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in hydrated:
        key = str(row.get("short_id") or row.get("rule"))
        if key in seen:
            continue
        seen.add(key)
        rule = next(r for r in _RULES if r["id"] == row.get("rule"))
        if rule.get("kpi_sort") is not None:
            by_kpi[int(rule["kpi_sort"])] = row
        else:
            extras.append({**row, "group": rule.get("extra_group")})
    extras.sort(key=lambda r: (str(r.get("group") or ""), str(r.get("name") or "")))
    return {"by_kpi": by_kpi, "extras": extras}


async def _project_tiles(
    connection: dict[str, Any],
    access_token: str,
    project_id: int,
    project_name: str,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    try:
        listing = await ph.api_get(
            api_host=connection["api_host"],
            path=f"/api/projects/{project_id}/dashboards/",
            access_token=access_token,
            params={"limit": 100},
            client=client,
        )
    except ph.PostHogOAuthError:
        return []
    dashboards = listing.get("results") if isinstance(listing, dict) else listing
    if not isinstance(dashboards, list):
        return []
    details = await asyncio.gather(
        *[
            _one_dashboard(connection, access_token, project_id, int(d["id"]), client)
            for d in dashboards
            if isinstance(d, dict) and d.get("id") is not None
        ]
    )
    tiles: list[dict[str, Any]] = []
    for dash in details:
        if not dash or str(dash.get("name") or "").strip().lower() == "default":
            continue
        for tile in dash.get("tiles") or []:
            if not isinstance(tile, dict) or not isinstance(tile.get("insight"), dict):
                continue
            insight = tile["insight"]
            events = _events(insight)
            if not events:
                continue
            tiles.append(
                {
                    "project_id": project_id,
                    "project_name": project_name,
                    "dashboard": dash.get("name"),
                    "dashboard_id": dash.get("id"),
                    "insight_id": insight.get("id"),
                    "short_id": insight.get("short_id"),
                    "name": insight.get("name") or insight.get("derived_name") or "(untitled)",
                    "query": insight.get("query") if isinstance(insight.get("query"), dict) else {},
                    "filters": insight.get("filters") if isinstance(insight.get("filters"), dict) else {},
                    "events": events,
                    "math": _math(insight),
                    "kind": _kind(insight),
                    "url": _insight_url(
                        connection["api_host"], project_id, str(insight.get("short_id") or "")
                    ),
                }
            )
    return tiles


async def _one_dashboard(
    connection: dict[str, Any],
    access_token: str,
    project_id: int,
    dashboard_id: int,
    client: httpx.AsyncClient,
) -> dict[str, Any] | None:
    try:
        payload = await ph.api_get(
            api_host=connection["api_host"],
            path=f"/api/projects/{project_id}/dashboards/{dashboard_id}/",
            access_token=access_token,
            client=client,
        )
    except ph.PostHogOAuthError:
        return None
    return payload if isinstance(payload, dict) else None


def _best(tiles: list[dict[str, Any]], rule: dict[str, Any]) -> dict[str, Any] | None:
    need = frozenset(rule.get("need_all") or ())
    forbid = frozenset(rule.get("forbid") or ())
    scored: list[tuple[int, dict[str, Any]]] = []
    for tile in tiles:
        events = set(tile.get("events") or [])
        if need - events:
            continue
        if forbid & events:
            continue
        score = 0
        name = str(tile.get("name") or "").lower()
        hint = str(rule.get("prefer_name") or "")
        if hint and hint in name:
            score += 8
        if rule.get("prefer_funnel") and "funnel" in str(tile.get("kind") or "").lower():
            score += 4
        if rule.get("prefer_funnel") and "funnel" in name:
            score += 3
        scored.append((score, tile))
    if not scored:
        return None
    scored.sort(key=lambda pair: (-pair[0], str(pair[1].get("name") or "")))
    return scored[0][1]


async def _hydrate(
    connection: dict[str, Any],
    access_token: str,
    row: dict[str, Any],
    client: httpx.AsyncClient,
    project_ids: list[int],
) -> dict[str, Any]:
    pid = int(row["project_id"])
    query = row.get("query") or {}
    viz = _empty_viz()
    for candidate in _query_candidates(query):
        try:
            payload = await ph.api_post(
                api_host=connection["api_host"],
                path=f"/api/projects/{pid}/query/",
                access_token=access_token,
                json_body={"query": candidate},
                client=client,
            )
        except ph.PostHogOAuthError as exc:
            viz = {**_empty_viz(), "error": str(exc)}
            continue
        parsed = _parse_viz(payload)
        if parsed.get("type") != "empty":
            return {**_public(row), **parsed}
    fallback = await _count_funnel(
        connection,
        access_token,
        row,
        project_ids,
    )
    if fallback:
        return {**_public(row), **fallback, "note": row.get("note") or "counts on the project that has volume"}
    return {**_public(row), **viz}


async def _count_funnel(
    connection: dict[str, Any],
    access_token: str,
    row: dict[str, Any],
    project_ids: list[int],
) -> dict[str, Any] | None:
    events = [str(e) for e in (row.get("events") or [])]
    rule = next((r for r in _RULES if r["id"] == row.get("rule")), None)
    ordered = list(rule.get("need_all") or []) if rule else events
    if len(ordered) < 2:
        ordered = events
    if len(ordered) < 2:
        return None
    selects = ", ".join(
        f"countIf(event = {explore_svc._hogql_str(event)}) AS s{index}"
        for index, event in enumerate(ordered)
    )
    listed = ", ".join(explore_svc._hogql_str(event) for event in ordered)
    sql = (
        f"SELECT {selects}\n"
        f"FROM events\n"
        f"WHERE timestamp > now() - INTERVAL 30 DAY\n"
        f"  AND event IN ({listed})"
    )
    pids = [int(row["project_id"])] + [p for p in project_ids if p != int(row["project_id"])]
    best: dict[str, Any] | None = None
    best_total = -1
    for pid in pids:
        result = await explore_svc._safe_hogql(connection, access_token, sql, project_id=pid)
        if not result.get("ok"):
            continue
        data = (result.get("rows") or [{}])[0]
        steps = []
        total = 0.0
        for index, event in enumerate(ordered):
            value = float(data.get(f"s{index}") or 0)
            total += value
            steps.append({"name": event, "count": value})
        if total > best_total:
            best_total = total
            best = {"type": "funnel", "ok": True, "steps": steps, "project_id": pid}
    if best and best_total > 0:
        return best
    return None


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule": row.get("rule"),
        "note": row.get("note"),
        "name": row.get("name"),
        "project_id": row.get("project_id"),
        "project_name": row.get("project_name"),
        "dashboard": row.get("dashboard"),
        "short_id": row.get("short_id"),
        "url": row.get("url"),
        "events": sorted(row.get("events") or []),
        "kind": row.get("kind"),
    }


def _query_candidates(query: dict[str, Any]) -> list[dict[str, Any]]:
    if not query:
        return []
    out = [query]
    source = query.get("source")
    if isinstance(source, dict) and source.get("kind"):
        out.append(source)
    return out


def _parse_viz(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return _empty_viz()
    results = payload.get("results")
    if results is None:
        results = payload.get("result")
    funnel = _as_funnel(results)
    if funnel:
        return {"type": "funnel", "ok": True, "steps": funnel}
    series = _as_trend(results)
    if series:
        return {"type": "trend", "ok": True, "series": series}
    return _empty_viz()


def _as_funnel(results: Any) -> list[dict[str, Any]] | None:
    rows = results
    if isinstance(results, list) and results and isinstance(results[0], list):
        rows = results[0]
    if not isinstance(rows, list) or not rows:
        return None
    steps: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            return None
        name = item.get("name") or item.get("custom_name") or item.get("action_id")
        count = item.get("count")
        if count is None:
            count = item.get("count_from_total")
        if name is None and count is None:
            return None
        try:
            num = float(count or 0)
        except (TypeError, ValueError):
            return None
        steps.append({"name": str(name or "step"), "count": num})
    if len(steps) < 2:
        return None
    return steps


def _as_trend(results: Any) -> list[dict[str, Any]] | None:
    if not isinstance(results, list) or not results:
        return None
    series: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict):
            return None
        data = item.get("data")
        if not isinstance(data, list) or not data:
            continue
        nums: list[float] = []
        for cell in data[-24:]:
            try:
                nums.append(float(cell or 0))
            except (TypeError, ValueError):
                nums.append(0.0)
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        series.append(
            {
                "label": str(item.get("label") or action.get("name") or "series"),
                "data": nums,
                "count": item.get("count") or item.get("aggregated_value"),
            }
        )
    return series or None


def _empty_viz() -> dict[str, Any]:
    return {"type": "empty", "ok": False}


def _events(insight: dict[str, Any]) -> set[str]:
    found: set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            event = obj.get("event")
            if isinstance(event, str) and event:
                found.add(event)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(insight.get("query"))
    walk(insight.get("filters"))
    return found


def _math(insight: dict[str, Any]) -> list[str]:
    found: list[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            if obj.get("math"):
                found.append(str(obj["math"]))
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(insight.get("query"))
    walk(insight.get("filters"))
    return sorted(set(found))


def _kind(insight: dict[str, Any]) -> str:
    query = insight.get("query") if isinstance(insight.get("query"), dict) else {}
    source = query.get("source") if isinstance(query.get("source"), dict) else {}
    filters = insight.get("filters") if isinstance(insight.get("filters"), dict) else {}
    return str(source.get("kind") or query.get("kind") or filters.get("insight") or "")


def _insight_url(api_host: str, project_id: int, short_id: str) -> str:
    parsed = urlparse(api_host)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else api_host.rstrip("/")
    if not short_id:
        return f"{origin}/project/{project_id}"
    return f"{origin}/project/{project_id}/insights/{short_id}"
