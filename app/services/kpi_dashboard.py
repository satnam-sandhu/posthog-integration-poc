from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from app.db import get_db
from app.services import explore as explore_svc
from app.services.connections import get_valid_access_token
from app.services.chart_binder import bind_posthog_charts
from app.services.dashboard_insights import build_insights
from app.services.explore import ExploreError

_ROOT = Path(__file__).resolve().parent.parent.parent
_SNAPSHOT = _ROOT / "data" / "helix_kpi_snapshot.json"
_BINDINGS = _ROOT / "data" / "kpi_bindings.json"

_OPERAND_ROLE: dict[str, str] = {
    "activated_users": "activation_event",
    "new_users": "signed_up",
    "reused_insights": "insight_reused",
    "saved_or_completed_analyses": "insight_saved",
    "returned_d7_users": "value_return",
    "cohort_users": "signed_up",
}


def load_snapshot() -> dict[str, Any]:
    if not _SNAPSHOT.exists():
        raise ExploreError("Helix KPI snapshot missing", status_code=500)
    return json.loads(_SNAPSHOT.read_text(encoding="utf-8"))


def load_bindings() -> dict[str, Any]:
    if not _BINDINGS.exists():
        raise ExploreError("KPI bindings missing", status_code=500)
    return json.loads(_BINDINGS.read_text(encoding="utf-8"))


def list_synced_projects(connection_id: str) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT project_id, name
            FROM posthog_projects
            WHERE connection_id = ?
            ORDER BY name
            """,
            (connection_id,),
        ).fetchall()
    return [{"project_id": int(r["project_id"]), "name": r["name"]} for r in rows]


def _parse_operands(formula: str) -> list[str]:
    if not formula or "/" not in formula:
        return []
    return [p.strip() for p in formula.split("/") if p.strip()]


def _sort_order(item: dict[str, Any]) -> int:
    raw = item.get("sort_order")
    if raw is None or raw == "":
        return -1
    return int(raw)


def _window_days(item: dict[str, Any], spec: dict[str, Any] | None = None) -> int:
    if spec and spec.get("window_days"):
        return max(1, min(int(spec["window_days"]), 90))
    raw = str(item.get("measurement_window") or "")
    if "30" in raw:
        return 30
    if "d7" in raw or "7" in raw:
        return 7
    return 7


def _loc(bindings: dict[str, Any], role: str) -> dict[str, Any] | None:
    raw = bindings.get(role)
    if not isinstance(raw, dict) or not raw.get("event") or raw.get("project_id") is None:
        return None
    return raw


async def _users_for(
    connection: dict[str, Any],
    access_token: str,
    loc: dict[str, Any],
    window: int,
) -> dict[str, Any]:
    event = str(loc["event"])
    pid = int(loc["project_id"])
    sql = (
        f"SELECT uniq(distinct_id) AS users, count() AS events\n"
        f"FROM events\n"
        f"WHERE timestamp > now() - INTERVAL {window} DAY\n"
        f"  AND event = {explore_svc._hogql_str(event)}"
    )
    result = await explore_svc._safe_hogql(
        connection, access_token, sql, project_id=pid
    )
    row = (result.get("rows") or [{}])[0] if result.get("ok") else {}
    return {
        **result,
        "users": _as_number(row.get("users")),
        "events": _as_number(row.get("events")),
        "event": event,
        "project_id": pid,
        "project_name": loc.get("project_name"),
    }


async def build_kpi_dashboard(tenant_id: str) -> dict[str, Any]:
    try:
        access_token, connection = await get_valid_access_token(tenant_id)
    except LookupError as exc:
        raise ExploreError("No PostHog connection. Connect first.", status_code=409) from exc

    projects = list_synced_projects(connection["id"])
    if not projects:
        raise ExploreError("No PostHog projects synced.", status_code=409)

    snap = load_snapshot()
    bind_doc = load_bindings()
    by_order = {_sort_order(c): c for c in bind_doc.get("cards") or []}

    async def _one(item: dict[str, Any]) -> dict[str, Any]:
        spec = by_order.get(_sort_order(item), {})
        bindings = spec.get("bindings") or {}
        measured = await _measure_item(
            item,
            spec,
            connection,
            access_token,
        )
        return {
            "sort_order": item.get("sort_order"),
            "name": item.get("name"),
            "description": item.get("description"),
            "direction": item.get("direction"),
            "formula": item.get("formula"),
            "unit": item.get("unit"),
            "measurement_window": item.get("measurement_window"),
            "required_events": item.get("required_events"),
            "source_record_id": item.get("source_record_id"),
            "confidence": spec.get("confidence"),
            "rationale": spec.get("rationale"),
            "next_step": spec.get("next_step"),
            "bindings": bindings,
            **measured,
        }

    cards = list(await asyncio.gather(*[_one(item) for item in snap.get("items") or []]))
    cards.sort(key=lambda c: _sort_order(c))
    insights, bound = await asyncio.gather(
        build_insights(connection, access_token, bind_doc, cards),
        bind_posthog_charts(connection, access_token, projects),
    )
    out_cards = insights.get("cards") or cards
    by_kpi = bound.get("by_kpi") or {}
    for card in out_cards:
        chart = by_kpi.get(_sort_order(card))
        if chart:
            card["chart"] = chart

    return {
        "helix_project_name": snap.get("helix_project_name"),
        "helix_project_id": snap.get("helix_project_id"),
        "posthog_projects": projects,
        "catalogue_note": bind_doc.get("note"),
        "cards": out_cards,
        "briefing": insights.get("briefing") or [],
        "question": insights.get("question"),
        "trust": insights.get("trust") or [],
        "census": insights.get("census") or [],
        "overlap": insights.get("overlap") or [],
        "volume_checks": insights.get("volume_checks") or [],
        "latency": insights.get("latency"),
        "insight_window_days": insights.get("window_days"),
        "ph_charts": bound.get("extras") or [],
        "next_actions": insights.get("next_actions")
        or {"tracking": [], "product": []},
    }


async def _measure_item(
    item: dict[str, Any],
    spec: dict[str, Any],
    connection: dict[str, Any],
    access_token: str,
) -> dict[str, Any]:
    bindings = spec.get("bindings") or {}
    measure = spec.get("measure")
    window = _window_days(item, spec)
    if spec.get("confidence") == "none" or not measure:
        return {
            "status": "unbound",
            "value": None,
            "detail": spec.get("rationale") or "No binding for this KPI.",
            "window_days": window,
        }

    if measure == "rate":
        formula = (item.get("formula") or "").strip()
        operands = _parse_operands(formula)
        if len(operands) == 2:
            den_role = _OPERAND_ROLE.get(operands[1], operands[1])
            num_role = _OPERAND_ROLE.get(operands[0], operands[0])
        else:
            den_role, num_role = "signed_up", "activation_event"
            if "insight_saved" in bindings:
                den_role, num_role = "insight_saved", "insight_reused"
        den_loc = _loc(bindings, den_role)
        num_loc = _loc(bindings, num_role)
        if not den_loc or not num_loc:
            return {
                "status": "unbound",
                "value": None,
                "detail": spec.get("rationale") or "Rate is missing a bound event.",
                "window_days": window,
            }
        den, num = await asyncio.gather(
            _users_for(connection, access_token, den_loc, window),
            _users_for(connection, access_token, num_loc, window),
        )
        if not den.get("ok"):
            return {"status": "error", "value": None, "detail": den.get("error"), "window_days": window}
        if not num.get("ok"):
            return {"status": "error", "value": None, "detail": num.get("error"), "window_days": window}
        den_u = den.get("users") or 0
        num_u = num.get("users") or 0
        den_e = den.get("events") or 0
        num_e = num.get("events") or 0
        same_project = int(den_loc["project_id"]) == int(num_loc["project_id"])
        if same_project:
            sql = (
                f"SELECT\n"
                f"  uniqIf(distinct_id, event = {explore_svc._hogql_str(str(den_loc['event']))}) AS denominator_users,\n"
                f"  uniqIf(distinct_id, event = {explore_svc._hogql_str(str(num_loc['event']))}) AS numerator_users,\n"
                f"  countIf(event = {explore_svc._hogql_str(str(den_loc['event']))}) AS denominator_events,\n"
                f"  countIf(event = {explore_svc._hogql_str(str(num_loc['event']))}) AS numerator_events\n"
                f"FROM events\n"
                f"WHERE timestamp > now() - INTERVAL {window} DAY\n"
                f"  AND event IN ({explore_svc._hogql_str(str(den_loc['event']))}, {explore_svc._hogql_str(str(num_loc['event']))})"
            )
            result = await explore_svc._safe_hogql(
                connection, access_token, sql, project_id=int(den_loc["project_id"])
            )
            if result.get("ok"):
                row = (result.get("rows") or [{}])[0]
                den_u = _as_number(row.get("denominator_users")) or 0
                num_u = _as_number(row.get("numerator_users")) or 0
                den_e = _as_number(row.get("denominator_events")) or 0
                num_e = _as_number(row.get("numerator_events")) or 0
        if den_u == 0:
            return {
                "status": "no_volume",
                "value": None,
                "detail": (
                    f"No users on `{den_loc['event']}` "
                    f"({den_loc.get('project_name')}) in the last {window}d."
                ),
                "window_days": window,
                "measure": "rate",
                "numerator_users": num_u,
                "denominator_users": den_u,
                "numerator_events": num_e,
                "denominator_events": den_e,
            }
        rate = num_u / den_u
        return {
            "status": "live",
            "value": rate,
            "display": f"{rate * 100:.1f}%",
            "window_days": window,
            "measure": "rate",
            "numerator_users": num_u,
            "denominator_users": den_u,
            "numerator_events": num_e,
            "denominator_events": den_e,
            "cross_project": not same_project,
            "detail": spec.get("rationale"),
        }

    if measure == "event_rate":
        den_loc = _loc(bindings, "signed_up")
        num_loc = _loc(bindings, "activation_event")
        if not den_loc or not num_loc:
            return {
                "status": "unbound",
                "value": None,
                "detail": spec.get("rationale") or "Event rate is missing a bound event.",
                "window_days": window,
            }
        if int(den_loc["project_id"]) != int(num_loc["project_id"]):
            return {
                "status": "unbound",
                "value": None,
                "detail": "Attempt-level rates only work inside one PostHog project.",
                "window_days": window,
            }
        den_ev = explore_svc._hogql_str(str(den_loc["event"]))
        num_ev = explore_svc._hogql_str(str(num_loc["event"]))
        sql = (
            f"SELECT\n"
            f"  countIf(event = {den_ev}) AS denominator_events,\n"
            f"  countIf(event = {num_ev}) AS numerator_events,\n"
            f"  uniqIf(distinct_id, event = {den_ev}) AS denominator_users,\n"
            f"  uniqIf(distinct_id, event = {num_ev}) AS numerator_users\n"
            f"FROM events\n"
            f"WHERE timestamp > now() - INTERVAL {window} DAY\n"
            f"  AND event IN ({den_ev}, {num_ev})"
        )
        result = await explore_svc._safe_hogql(
            connection, access_token, sql, project_id=int(den_loc["project_id"])
        )
        if not result.get("ok"):
            return {"status": "error", "value": None, "detail": result.get("error"), "window_days": window}
        row = (result.get("rows") or [{}])[0]
        den_e = _as_number(row.get("denominator_events")) or 0
        num_e = _as_number(row.get("numerator_events")) or 0
        if den_e == 0:
            return {
                "status": "no_volume",
                "value": None,
                "detail": (
                    f"No events on `{den_loc['event']}` "
                    f"({den_loc.get('project_name')}) in the last {window}d."
                ),
                "window_days": window,
                "measure": "event_rate",
                "numerator_events": num_e,
                "denominator_events": den_e,
            }
        rate = num_e / den_e
        return {
            "status": "live",
            "value": rate,
            "display": f"{rate * 100:.1f}%",
            "window_days": window,
            "measure": "event_rate",
            "numerator_events": num_e,
            "denominator_events": den_e,
            "numerator_users": _as_number(row.get("numerator_users")) or 0,
            "denominator_users": _as_number(row.get("denominator_users")) or 0,
            "detail": spec.get("rationale"),
        }

    loc = _loc(bindings, "count_event")
    if not loc:
        return {
            "status": "unbound",
            "value": None,
            "detail": spec.get("rationale"),
            "window_days": window,
        }
    stats = await _users_for(connection, access_token, loc, window)
    if not stats.get("ok"):
        return {"status": "error", "value": None, "detail": stats.get("error"), "window_days": window}
    users = stats.get("users") or 0
    events = stats.get("events") or 0
    if measure == "events_per_user":
        if users == 0:
            return {
                "status": "no_volume",
                "value": None,
                "detail": f"No users on `{loc['event']}` ({loc.get('project_name')}) in the last {window}d.",
                "window_days": window,
                "event": loc["event"],
            }
        value = events / users
        return {
            "status": "live",
            "value": value,
            "display": f"{value:.2f}",
            "window_days": window,
            "measure": "events_per_user",
            "event": loc["event"],
            "users": users,
            "events": events,
            "detail": spec.get("rationale"),
        }
    if users == 0 and events == 0:
        return {
            "status": "no_volume",
            "value": None,
            "detail": f"No volume on `{loc['event']}` ({loc.get('project_name')}) in the last {window}d.",
            "window_days": window,
            "event": loc["event"],
        }
    return {
        "status": "live",
        "value": users,
        "display": str(int(users)),
        "window_days": window,
        "measure": "uniq",
        "event": loc["event"],
        "users": users,
        "events": events,
        "detail": spec.get("rationale"),
    }


def _as_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
