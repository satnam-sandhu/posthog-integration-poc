from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any

from app.services import explore as explore_svc

_WINDOW = 30
_HASH_CAP = 5000
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)


async def build_insights(
    connection: dict[str, Any],
    access_token: str,
    bind_doc: dict[str, Any],
    cards: list[dict[str, Any]],
) -> dict[str, Any]:
    surfaces = list(bind_doc.get("surfaces") or [])
    volume_checks = list(bind_doc.get("volume_checks") or [])
    latency = bind_doc.get("latency") if isinstance(bind_doc.get("latency"), dict) else None

    probed = await asyncio.gather(
        *[
            _probe_surface(connection, access_token, spec)
            for spec in surfaces
            if spec.get("event") and spec.get("project_id") is not None
        ]
    )
    extra_volume, latency_row = await asyncio.gather(
        _run_volume_checks(connection, access_token, volume_checks),
        _probe_latency(connection, access_token, latency),
    )

    overlap = _overlap_pairs(probed)
    trust = _trust_checks(probed, overlap, extra_volume, cards)
    briefing = _briefing(probed, overlap, trust, extra_volume, latency_row, cards)
    enriched = [_enrich_card(card, probed, overlap) for card in cards]
    actions = _next_actions(trust, enriched)
    try_by_order = {
        row.get("kpi_sort_order"): row.get("action")
        for row in actions["product"]
        if row.get("severity") == "ready"
    }
    for card in enriched:
        action = try_by_order.get(card.get("sort_order"))
        if action:
            card["try_next"] = action
    census = [{k: v for k, v in row.items() if k != "_hashes"} for row in probed]

    return {
        "window_days": _WINDOW,
        "briefing": briefing["paragraphs"],
        "question": briefing["question"],
        "trust": trust,
        "census": census,
        "overlap": overlap,
        "volume_checks": extra_volume,
        "latency": latency_row,
        "cards": enriched,
        "next_actions": actions,
    }


async def _probe_surface(
    connection: dict[str, Any],
    access_token: str,
    spec: dict[str, Any],
) -> dict[str, Any]:
    event = str(spec["event"])
    pid = int(spec["project_id"])
    ev = explore_svc._hogql_str(event)
    base = {
        "id": spec.get("id") or event,
        "name": spec.get("name") or spec.get("project_name"),
        "role": spec.get("role"),
        "event": event,
        "project_id": pid,
        "project_name": spec.get("project_name"),
        "is_activation_census": bool(spec.get("is_activation_census")),
        "window_days": _WINDOW,
    }

    stats = await _hogql_first(
        connection,
        access_token,
        pid,
        [
            (
                "SELECT uniq(distinct_id) AS users, count() AS events,\n"
                f"  uniqIf(distinct_id, timestamp > now() - INTERVAL 7 DAY) AS users_7d,\n"
                f"  uniqIf(distinct_id, timestamp <= now() - INTERVAL 7 DAY"
                f" AND timestamp > now() - INTERVAL 14 DAY) AS users_prev_7d,\n"
                f"  uniqIf(distinct_id, person.properties['$is_identified'] = true\n"
                f"    OR notEmpty(toString(person.properties.email))) AS identified_users,\n"
                f"  uniqIf(distinct_id, notEmpty(toString(person.properties.email))) AS email_users\n"
                f"FROM events\n"
                f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}"
            ),
            (
                "SELECT uniq(distinct_id) AS users, count() AS events,\n"
                f"  uniqIf(distinct_id, timestamp > now() - INTERVAL 7 DAY) AS users_7d,\n"
                f"  uniqIf(distinct_id, timestamp <= now() - INTERVAL 7 DAY"
                f" AND timestamp > now() - INTERVAL 14 DAY) AS users_prev_7d\n"
                f"FROM events\n"
                f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}"
            ),
        ],
    )
    top, hashes = await asyncio.gather(
        _hogql_first(
            connection,
            access_token,
            pid,
            [
                (
                    f"SELECT toString(distinct_id) AS did, count() AS n\n"
                    f"FROM events\n"
                    f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}\n"
                    f"GROUP BY distinct_id\n"
                    f"ORDER BY n DESC\n"
                    f"LIMIT 8"
                )
            ],
        ),
        _hogql_first(
            connection,
            access_token,
            pid,
            [
                (
                    f"SELECT cityHash64(toString(distinct_id)) AS hid, count() AS n\n"
                    f"FROM events\n"
                    f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}\n"
                    f"GROUP BY cityHash64(toString(distinct_id))\n"
                    f"ORDER BY n DESC\n"
                    f"LIMIT {_HASH_CAP}"
                ),
                (
                    f"SELECT toString(distinct_id) AS did, count() AS n\n"
                    f"FROM events\n"
                    f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}\n"
                    f"GROUP BY distinct_id\n"
                    f"ORDER BY n DESC\n"
                    f"LIMIT {_HASH_CAP}"
                ),
            ],
        ),
    )

    users = _num(stats.get("users")) or 0
    events = _num(stats.get("events")) or 0
    identified = _num(stats.get("identified_users"))
    email_users = _num(stats.get("email_users"))
    top_rows = top.get("rows") or []
    top_n = _num(top_rows[0].get("n")) if top_rows else 0
    sample_ids = [_redact_id(str(r.get("did") or "")) for r in top_rows if r.get("did")]
    shapes = [_id_shape(str(r.get("did") or "")) for r in top_rows if r.get("did")]
    shape = _majority(shapes) if shapes else "unknown"
    hash_set = _hash_set(hashes)

    identified_rate = (identified / users) if identified is not None and users else None
    top_share = (top_n / events) if events and top_n else None
    users_7d = _num(stats.get("users_7d"))
    users_prev = _num(stats.get("users_prev_7d"))
    wow = None
    if users_7d is not None and users_prev:
        wow = (users_7d - users_prev) / users_prev
    elif users_7d is not None and users_prev == 0:
        wow = None

    return {
        **base,
        "ok": bool(stats.get("ok")),
        "error": stats.get("error"),
        "users": users,
        "events": events,
        "users_7d": users_7d,
        "users_prev_7d": users_prev,
        "wow": wow,
        "identified_users": identified,
        "email_users": email_users,
        "identified_rate": identified_rate,
        "top_id_events": top_n,
        "top_id_share": top_share,
        "id_shape": shape,
        "sample_ids": sample_ids,
        "hash_count": len(hash_set),
        "_hashes": hash_set,
    }


async def _run_volume_checks(
    connection: dict[str, Any],
    access_token: str,
    specs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    async def _one(spec: dict[str, Any]) -> dict[str, Any]:
        event = str(spec["event"])
        pid = int(spec["project_id"])
        ev = explore_svc._hogql_str(event)
        row = await _hogql_first(
            connection,
            access_token,
            pid,
            [
                (
                    f"SELECT uniq(distinct_id) AS users, count() AS events\n"
                    f"FROM events\n"
                    f"WHERE timestamp > now() - INTERVAL {_WINDOW} DAY AND event = {ev}"
                )
            ],
        )
        return {
            "id": spec.get("id") or event,
            "label": spec.get("label") or event,
            "event": event,
            "project_id": pid,
            "project_name": spec.get("project_name"),
            "compare_to": spec.get("compare_to"),
            "ok": bool(row.get("ok")),
            "error": row.get("error"),
            "users": _num(row.get("users")) or 0,
            "events": _num(row.get("events")) or 0,
        }

    if not specs:
        return []
    return list(await asyncio.gather(*[_one(s) for s in specs if s.get("event")]))


async def _probe_latency(
    connection: dict[str, Any],
    access_token: str,
    spec: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not spec or spec.get("project_id") is None:
        return None
    start = explore_svc._hogql_str(str(spec["start_event"]))
    ok_ev = explore_svc._hogql_str(str(spec["success_event"]))
    pid = int(spec["project_id"])
    row = await _hogql_first(
        connection,
        access_token,
        pid,
        [
            (
                "SELECT median(dateDiff('second', first_start, first_ok)) AS median_seconds,\n"
                "  count() AS users_with_both\n"
                "FROM (\n"
                "  SELECT distinct_id,\n"
                f"    minIf(timestamp, event = {start}) AS first_start,\n"
                f"    minIf(timestamp, event = {ok_ev}) AS first_ok\n"
                "  FROM events\n"
                f"  WHERE timestamp > now() - INTERVAL {_WINDOW} DAY\n"
                f"    AND event IN ({start}, {ok_ev})\n"
                "  GROUP BY distinct_id\n"
                "  HAVING first_start IS NOT NULL AND first_ok IS NOT NULL AND first_ok >= first_start\n"
                ")"
            )
        ],
    )
    seconds = _num(row.get("median_seconds"))
    return {
        "ok": bool(row.get("ok")),
        "error": row.get("error"),
        "start_event": spec.get("start_event"),
        "success_event": spec.get("success_event"),
        "project_name": spec.get("project_name"),
        "median_seconds": seconds,
        "median_display": _fmt_duration(seconds),
        "users_with_both": _num(row.get("users_with_both")) or 0,
        "window_days": _WINDOW,
        "note": "Same PostHog project only — not CLI download to Studio deploy.",
    }


def _overlap_pairs(surfaces: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs = []
    for i, a in enumerate(surfaces):
        for b in surfaces[i + 1 :]:
            ha, hb = a.get("_hashes") or set(), b.get("_hashes") or set()
            inter = len(ha & hb) if ha and hb else 0
            pairs.append(
                {
                    "left": a.get("name"),
                    "right": b.get("name"),
                    "left_id": a.get("id"),
                    "right_id": b.get("id"),
                    "sampled": min(len(ha), _HASH_CAP),
                    "intersection": inter,
                    "joinable": inter > 0,
                    "detail": (
                        f"{inter} hashed distinct_id overlap in the top-{_HASH_CAP} actives "
                        f"({a.get('name')} {len(ha)} vs {b.get('name')} {len(hb)})."
                        if ha and hb
                        else "Could not hash distinct_ids on one or both surfaces."
                    ),
                    "coverage_note": (
                        None
                        if not ha or not hb
                        else f"Compared up to {_HASH_CAP} most-active ids per surface, not a full census."
                    ),
                }
            )
    return pairs


def _trust_checks(
    surfaces: list[dict[str, Any]],
    overlap: list[dict[str, Any]],
    volume_checks: list[dict[str, Any]],
    cards: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    joined = any(p.get("joinable") for p in overlap)
    any_overlap_ok = bool(overlap)
    checks.append(
        {
            "id": "identity_join",
            "label": "Identity joins across surfaces",
            "status": "ok" if joined else "blocked",
            "detail": (
                "At least one pair of surfaces shares hashed distinct_ids."
                if joined
                else (
                    "Hashed distinct_ids do not overlap. Do not divide one surface by another."
                    if any_overlap_ok
                    else "Overlap could not be computed."
                )
            ),
        }
    )

    studio = next((s for s in surfaces if s.get("is_activation_census")), None)
    if studio and studio.get("ok"):
        rate = studio.get("identified_rate")
        identified = studio.get("identified_users")
        users = studio.get("users") or 0
        if rate is None:
            status, detail = "proxy", "Could not read $is_identified / person email on this event."
        elif rate < 0.1:
            status = "blocked"
            detail = (
                f"{_pct(rate)} identified ({_fmt_int(identified)} / {_fmt_int(users)} uniq) "
                f"on `{studio.get('event')}`. Login-gated deploy is still mostly anonymous."
            )
        elif rate < 0.5:
            status = "proxy"
            detail = f"{_pct(rate)} identified on the activation surface — person KPIs are shaky."
        else:
            status = "ok"
            detail = f"{_pct(rate)} identified on `{studio.get('event')}`."
        checks.append(
            {
                "id": "identify_rate",
                "label": "Identify firing on activation surface",
                "status": status,
                "detail": detail,
            }
        )

    for surf in surfaces:
        if not surf.get("ok"):
            continue
        shape = surf.get("id_shape")
        if shape == "other":
            checks.append(
                {
                    "id": f"id_shape_{surf.get('id')}",
                    "label": f"distinct_id shape · {surf.get('name')}",
                    "status": "proxy",
                    "detail": (
                        f"Top ids on `{surf.get('event')}` look like machine/session junk, "
                        f"not email or UUID. Reinstall likely creates a new “user.” "
                        f"Samples: {', '.join(surf.get('sample_ids') or [])}."
                    ),
                }
            )
        if (surf.get("top_id_share") or 0) >= 0.15:
            checks.append(
                {
                    "id": f"concentration_{surf.get('id')}",
                    "label": f"Concentration · {surf.get('name')}",
                    "status": "proxy",
                    "detail": (
                        f"One distinct_id is {_pct(surf.get('top_id_share'))} of "
                        f"`{surf.get('event')}` volume. Uniques hide a power-user / bot / shared machine."
                    ),
                }
            )

    by_id = {v.get("id"): v for v in volume_checks}
    install = by_id.get("cli_install")
    build = next((s for s in surfaces if s.get("id") == "cli"), None)
    if install and build and build.get("ok") and install.get("ok"):
        if install["users"] * 3 < (build.get("users") or 0) or install["users"] < 10:
            checks.append(
                {
                    "id": "install_underfired",
                    "label": "Install event vs CLI builds",
                    "status": "blocked",
                    "detail": (
                        f"`cli_install_completed`: {_fmt_int(install['users'])} uniq / "
                        f"{_fmt_int(install['events'])} events vs "
                        f"`cli_build_completed`: {_fmt_int(build.get('users'))} uniq. "
                        "Install is not a usable download denominator."
                    ),
                }
            )

    for card in cards:
        if card.get("measure") != "event_rate":
            continue
        den_u = card.get("denominator_users") or 0
        num_u = card.get("numerator_users") or 0
        den_e = card.get("denominator_events") or 0
        num_e = card.get("numerator_events") or 0
        if den_u and den_e and (num_u / den_u) >= 0.95 and (num_e / den_e) < 0.95:
            checks.append(
                {
                    "id": "unit_mismatch",
                    "label": "People rate vs attempt rate",
                    "status": "ok",
                    "detail": (
                        f"`{card.get('name')}`: unique-user rate {_pct(num_u / den_u)} "
                        f"because almost everyone who started also succeeded once; "
                        f"attempt rate is {_pct(num_e / den_e)}. The % on the card uses attempts."
                    ),
                }
            )

    order = {"blocked": 0, "proxy": 1, "ok": 2}
    checks.sort(key=lambda c: order.get(str(c.get("status")), 9))
    return checks


def _briefing(
    surfaces: list[dict[str, Any]],
    overlap: list[dict[str, Any]],
    trust: list[dict[str, Any]],
    volume_checks: list[dict[str, Any]],
    latency: dict[str, Any] | None,
    cards: list[dict[str, Any]],
) -> dict[str, str | list[str]]:
    studio = next((s for s in surfaces if s.get("is_activation_census")), None)
    cli = next((s for s in surfaces if s.get("id") == "cli"), None)
    web = next((s for s in surfaces if s.get("id") == "web"), None)
    paragraphs: list[str] = []

    if studio and studio.get("ok"):
        id_bit = ""
        if studio.get("identified_rate") is not None:
            id_bit = (
                f" Identify is {_pct(studio['identified_rate'])} "
                f"({_fmt_int(studio.get('identified_users'))} of {_fmt_int(studio.get('users'))} uniq)."
            )
        paragraphs.append(
            f"Activation census is {studio.get('name')}: "
            f"{_fmt_int(studio.get('users'))} unique `{studio.get('event')}` in {_WINDOW}d "
            f"({_fmt_int(studio.get('events'))} events)."
            + id_bit
        )

    if cli and cli.get("ok") and studio:
        pair = next(
            (
                p
                for p in overlap
                if {p.get("left_id"), p.get("right_id")} == {cli.get("id"), studio.get("id")}
            ),
            None,
        )
        inter = pair.get("intersection") if pair else None
        paragraphs.append(
            f"CLI `{cli.get('event')}` is {_fmt_int(cli.get('users'))} uniq / "
            f"{_fmt_int(cli.get('events'))} events — {cli.get('role') or 'not the same census'}."
            + (
                f" Hashed overlap with Studio is {inter}."
                if inter is not None
                else ""
            )
        )

    if web and web.get("ok"):
        paragraphs.append(
            f"Web `{web.get('event')}`: {_fmt_int(web.get('users'))} uniq in {_WINDOW}d. "
            "Paid conversion is not in the catalogue; pricing CTA is intent, not upgrade."
        )

    event_rate = next((c for c in cards if c.get("measure") == "event_rate" and c.get("status") == "live"), None)
    if event_rate:
        paragraphs.append(
            f"Inside Studio, deploy *attempts* succeed {_display(event_rate)} "
            f"({_fmt_int(event_rate.get('numerator_events'))} / "
            f"{_fmt_int(event_rate.get('denominator_events'))} events). "
            f"Unique-user “success” would be "
            f"{_pct((event_rate.get('numerator_users') or 0) / (event_rate.get('denominator_users') or 1))}."
        )

    if latency and latency.get("ok") and latency.get("median_seconds") is not None:
        paragraphs.append(
            f"Median time from `{latency.get('start_event')}` to `{latency.get('success_event')}` "
            f"for people who have both is {latency.get('median_display')} "
            f"({_fmt_int(latency.get('users_with_both'))} uniq). Not download→deploy."
        )

    blocked = [c for c in cards if c.get("confidence") == "none" or c.get("status") == "unbound"]
    if blocked:
        names = ", ".join(str(c.get("name")) for c in blocked[:3])
        paragraphs.append(f"Not shown as rates: {names}.")

    identify = next((t for t in trust if t.get("id") == "identify_rate"), None)
    join = next((t for t in trust if t.get("id") == "identity_join"), None)
    if identify and identify.get("status") == "blocked":
        question = "Why is identify almost unused on a login-gated Studio deploy?"
    elif join and join.get("status") == "blocked":
        question = "Do we need a shared person key, or should every KPI stay per-surface forever?"
    else:
        question = "What changed this week on the activation surface — people or just events?"

    return {"paragraphs": paragraphs, "question": question}


def _enrich_card(
    card: dict[str, Any],
    surfaces: list[dict[str, Any]],
    overlap: list[dict[str, Any]],
) -> dict[str, Any]:
    bits: list[dict[str, str]] = []
    next_step = card.get("next_step")

    if card.get("measure") == "event_rate" and (card.get("denominator_users") or 0):
        people = (card.get("numerator_users") or 0) / (card.get("denominator_users") or 1)
        bits.append(
            {
                "kind": "unit",
                "text": (
                    f"People rate would be {_pct(people)} "
                    f"({_fmt_int(card.get('numerator_users'))} uniq / "
                    f"{_fmt_int(card.get('denominator_users'))} uniq). "
                    "The card uses event counts because a person can fail then succeed."
                ),
            }
        )

    if card.get("cross_project"):
        bits.append(
            {
                "kind": "join",
                "text": "Numerator and denominator live in different PostHog projects. This is two headcounts, not a funnel.",
            }
        )

    loc = (card.get("bindings") or {}).get("count_event") or {}
    event = loc.get("event") or card.get("event")
    match = next((s for s in surfaces if s.get("event") == event), None)
    if match and card.get("measure") in {"uniq", "events_per_user"}:
        if match.get("top_id_share"):
            bits.append(
                {
                    "kind": "concentration",
                    "text": (
                        f"Busiest distinct_id is {_pct(match.get('top_id_share'))} of volume "
                        f"({_fmt_int(match.get('top_id_events'))} of {_fmt_int(match.get('events'))} events)."
                    ),
                }
            )
        if match.get("users_7d") is not None:
            prev = match.get("users_prev_7d")
            bits.append(
                {
                    "kind": "trend",
                    "text": (
                        f"Last 7d: {_fmt_int(match.get('users_7d'))} uniq vs "
                        f"{_fmt_int(prev)} the 7d before."
                    ),
                }
            )

    if card.get("confidence") == "proxy" and not next_step:
        next_step = "Keep this off the executive scoreboard until identity joins, or treat it as two independent counts."
    if (card.get("confidence") == "none" or card.get("status") == "unbound") and not next_step:
        next_step = card.get("detail") or card.get("rationale")

    out = {k: v for k, v in card.items() if k != "next_step"}
    out["insights"] = bits
    if next_step:
        out["next_step"] = next_step
    return out


def _card_kind(card: dict[str, Any]) -> str:
    if card.get("confidence") == "proxy":
        return "estimate"
    if card.get("status") == "live" and card.get("confidence") != "proxy":
        return "ready"
    return "paused"


def _next_actions(
    trust: list[dict[str, Any]],
    cards: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    tracking = [
        row
        for check in trust
        if check.get("status") in {"blocked", "proxy"}
        for row in [_tracking_action(check, cards)]
        if row
    ]
    product = []
    for card in cards:
        kind = _card_kind(card)
        if kind not in {"ready", "estimate"}:
            continue
        row = _product_action(card, kind)
        if row:
            product.append(row)
    product.sort(key=lambda r: 0 if r.get("severity") == "ready" else 1)
    return {"tracking": tracking, "product": product}


def _tracking_action(
    check: dict[str, Any],
    cards: list[dict[str, Any]],
) -> dict[str, Any] | None:
    cid = str(check.get("id") or "")
    copy = _tracking_copy(cid, check)
    if not copy:
        return None
    return {
        "id": cid,
        "severity": "blocked" if check.get("status") == "blocked" else "watch",
        "title": copy["title"],
        "evidence": check.get("detail") or "",
        "hypothesis": copy["hypothesis"],
        "action": copy["action"],
        "unblocks": _unblocks(cards, copy["needles"]),
    }


def _tracking_copy(cid: str, check: dict[str, Any]) -> dict[str, Any] | None:
    label = str(check.get("label") or cid)
    if cid == "identity_join":
        return {
            "title": "Keep every rate inside one surface",
            "hypothesis": (
                "CLI, Studio, and Web mint different distinct_ids. "
                "A cross-product % is two headcounts, not a funnel."
            ),
            "action": (
                "Identify on Studio login and pass a shared person key into CLI, "
                "or leave download→deploy paused."
            ),
            "needles": ("download", "funnel", "completion", "time", "join", "cli"),
        }
    if cid == "identify_rate":
        return {
            "title": "Call identify() after Studio login",
            "hypothesis": (
                "Deploy is login-gated, but the activation event is still mostly anonymous. "
                "Person-level KPIs cannot be trusted until identify fires."
            ),
            "action": "Instrument identify() on Studio auth. Do not paint person rates until it does.",
            "needles": ("unique", "person", "census", "deploy", "activation"),
        }
    if cid == "install_underfired":
        return {
            "title": "Stop using install as the download denominator",
            "hypothesis": "Install barely fires while CLI builds have far more uniques, so install is under-captured.",
            "action": "Capture a real install/download event, or keep download→deploy unbound.",
            "needles": ("install", "download"),
        }
    if cid.startswith("id_shape_"):
        return {
            "title": f"Do not treat {label.split('·')[-1].strip() or 'this surface'} ids as people",
            "hypothesis": (
                "Top distinct_ids look like machine or session junk. "
                "Reinstall likely creates a new “user.”"
            ),
            "action": "Identify a stable person key on this surface, or report event volume instead of uniques.",
            "needles": ("cli", "unique", "people"),
        }
    if cid.startswith("concentration_"):
        surface = label.split("·")[-1].strip() or "this surface"
        return {
            "title": f"Check the heavy distinct_id on {surface}",
            "hypothesis": (
                "One id is a large share of volume. Uniques may be a bot, shared machine, or power user."
            ),
            "action": f"Inspect that {surface} distinct_id before using uniques as a people census.",
            "needles": (surface.lower(),),
        }
    return None


def _unblocks(cards: list[dict[str, Any]], needles: tuple[str, ...]) -> list[str]:
    names: list[str] = []
    for card in cards:
        if _card_kind(card) != "paused":
            continue
        blob = " ".join(
            str(card.get(k) or "")
            for k in ("name", "rationale", "detail", "next_step")
        ).lower()
        if any(n.lower() in blob for n in needles):
            name = str(card.get("name") or "")
            if name:
                names.append(name)
    return names


def _product_action(card: dict[str, Any], kind: str) -> dict[str, Any]:
    name = str(card.get("name") or "KPI")
    bits = {
        str(b.get("kind")): str(b.get("text") or "")
        for b in (card.get("insights") or [])
        if isinstance(b, dict)
    }
    evidence = bits.get("unit") or bits.get("trend") or card.get("rationale") or ""
    if kind == "estimate":
        return {
            "id": f"kpi-{card.get('sort_order')}",
            "severity": "estimate",
            "title": f'Treat "{name}" as directional',
            "evidence": evidence or str(card.get("display") or ""),
            "hypothesis": (
                card.get("rationale")
                or "This card uses a proxy (unjoined populations or intent, not the playbook event)."
            ),
            "action": card.get("next_step")
            or "Do not run an experiment on this card until identity joins or the real event exists.",
            "kpi_name": name,
            "kpi_sort_order": card.get("sort_order"),
            "display": card.get("display"),
            "unit_note": "directional",
        }

    measure = card.get("measure")
    if measure == "event_rate":
        hypothesis = (
            "A person can fail then succeed. Unique-user “success” hides failed attempts."
        )
        action = (
            "Reduce failed Studio uploads. Primary metric: this attempt rate, "
            "not unique-user success."
        )
        title = f'"{name}" is the honest attempt rate'
    elif measure == "uniq":
        hypothesis = bits.get("concentration") or (
            "This is unique people on the activation event in one PostHog project."
        )
        action = (
            "Get more logged-in people to a first successful deploy. "
            "Do not divide this census by CLI uniques."
        )
        title = f'Watch "{name}" as the activation census'
    elif measure == "events_per_user":
        hypothesis = (
            "Frequency on the activation surface. Concentration on one id can inflate it."
        )
        action = "If frequency drops, inspect failed retries vs fewer people shipping."
        title = f'Watch frequency on "{name}"'
    else:
        hypothesis = str(card.get("rationale") or "Live number on a bound event in one project.")
        action = "Treat this as the primary metric for any product change on this surface."


    return {
        "id": f"kpi-{card.get('sort_order')}",
        "severity": "ready",
        "title": title,
        "evidence": evidence or str(card.get("display") or ""),
        "hypothesis": hypothesis,
        "action": action,
        "kpi_name": name,
        "kpi_sort_order": card.get("sort_order"),
        "display": card.get("display"),
        "unit_note": "attempts" if measure == "event_rate" else (card.get("unit") or ""),
    }


async def _hogql_first(
    connection: dict[str, Any],
    access_token: str,
    project_id: int,
    sqls: list[str],
) -> dict[str, Any]:
    last: dict[str, Any] = {"ok": False, "error": "no query"}
    for sql in sqls:
        result = await explore_svc._safe_hogql(
            connection, access_token, sql, project_id=project_id
        )
        last = result
        if result.get("ok"):
            row = (result.get("rows") or [{}])[0] if result.get("rows") is not None else {}
            if result.get("columns") and not result.get("rows"):
                return {**result, "ok": True}
            return {**result, **(row if isinstance(row, dict) else {})}
    return last


def _hash_set(result: dict[str, Any]) -> set[str]:
    rows = result.get("rows") or []
    out: set[str] = set()
    for row in rows:
        hid = row.get("hid")
        if hid is not None and hid != "":
            out.add(str(hid))
            continue
        did = row.get("did")
        if did:
            out.add(hashlib.sha256(str(did).encode("utf-8")).hexdigest())
    return out


def _id_shape(value: str) -> str:
    raw = value.strip()
    if "@" in raw and "." in raw.split("@")[-1]:
        return "email"
    if _UUID_RE.match(raw):
        return "uuid"
    return "other"


def _redact_id(value: str) -> str:
    raw = value.strip()
    if "@" in raw:
        name, _, rest = raw.partition("@")
        return (name[:1] or "*") + "***@" + rest
    if len(raw) <= 10:
        return raw
    return raw[:8] + "…"


def _majority(items: list[str]) -> str:
    counts: dict[str, int] = {}
    for item in items:
        counts[item] = counts.get(item, 0) + 1
    return max(counts, key=counts.get) if counts else "unknown"


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.1f}%"


def _fmt_int(value: Any) -> str:
    try:
        return f"{int(float(value)):,}"
    except (TypeError, ValueError):
        return "0"


def _display(card: dict[str, Any]) -> str:
    return str(card.get("display") or "—")


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    sec = max(0, int(seconds))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m {sec % 60}s"
    hours = sec // 3600
    minutes = (sec % 3600) // 60
    return f"{hours}h {minutes}m"
