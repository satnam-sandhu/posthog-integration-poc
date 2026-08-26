from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
from app.services import explore as explore_svc
from app.services.posthog_oauth import PostHogOAuthError

router = APIRouter(prefix="/api/explore", tags=["explore"])


class HogQLBody(BaseModel):
    query: str = Field(min_length=1, max_length=20_000)


class KpiProbeBody(BaseModel):
    events: list[str] = Field(min_length=1, max_length=8)
    window_days: int = Field(default=7, ge=1, le=90)


def _tenant_id() -> str:
    return get_settings().default_tenant_id


def _raise_explore(exc: explore_svc.ExploreError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _raise_posthog(exc: PostHogOAuthError) -> None:
    raise HTTPException(
        status_code=exc.status_code or 502,
        detail={"message": str(exc), "posthog": exc.payload},
    ) from exc


@router.get("/catalog")
async def explore_catalog() -> dict[str, Any]:
    return {"resources": explore_svc.catalog(), "default_hogql": explore_svc.DEFAULT_HOGQL}


@router.get("/overview")
async def explore_overview(limit: int = 20) -> dict[str, Any]:
    try:
        return await explore_svc.fetch_overview(_tenant_id(), limit=_clamp_limit(limit))
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


@router.get("/kpis")
async def explore_kpis() -> dict[str, Any]:
    try:
        from app.services.kpi_dashboard import build_kpi_dashboard

        return await build_kpi_dashboard(_tenant_id())
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


@router.get("/workspace")
async def explore_workspace() -> dict[str, Any]:
    try:
        return await explore_svc.fetch_workspace(_tenant_id())
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


@router.post("/probe")
async def explore_probe(body: KpiProbeBody) -> dict[str, Any]:
    try:
        return await explore_svc.probe_kpi_events(
            _tenant_id(),
            events=body.events,
            window_days=body.window_days,
        )
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


@router.get("/{resource}")
async def explore_resource(resource: str, limit: int = 50) -> dict[str, Any]:
    try:
        return await explore_svc.fetch_resource(_tenant_id(), resource, limit=_clamp_limit(limit))
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


@router.post("/query")
async def explore_query(body: HogQLBody) -> dict[str, Any]:
    try:
        return await explore_svc.run_hogql(_tenant_id(), body.query)
    except explore_svc.ExploreError as exc:
        _raise_explore(exc)
    except PostHogOAuthError as exc:
        _raise_posthog(exc)


def _clamp_limit(limit: int) -> int:
    return max(1, min(limit, 100))
