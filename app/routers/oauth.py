from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import get_settings
from app.services import connections as conn_svc
from app.services.posthog_oauth import PostHogOAuthError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["oauth"])


def _tenant_id() -> str:
    return get_settings().default_tenant_id


@router.get("/oauth-client")
async def oauth_client_metadata() -> JSONResponse:
    """CIMD document — client_id is this URL. PostHog fetches it during authorize."""
    settings = get_settings()
    redirect_uris = [settings.redirect_uri]
    # Localhost redirects only when base is loopback OR explicitly allowed (local tunnel DX).
    if settings.is_loopback_base_url or settings.allow_localhost_redirects:
        for local in (
            "http://127.0.0.1:8000/oauth/callback",
            "http://localhost:8000/oauth/callback",
        ):
            if local not in redirect_uris:
                redirect_uris.append(local)
    body = {
        "client_id": settings.client_id,
        "client_name": "Helix measurement lab",
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    }
    return JSONResponse(
        content=body,
        headers={"Cache-Control": "public, max-age=300", "Content-Type": "application/json"},
    )


@router.get("/api/oauth/start")
async def oauth_start() -> RedirectResponse:
    _, _, authorize_url = conn_svc.create_oauth_state(_tenant_id())
    return RedirectResponse(url=authorize_url, status_code=302)


@router.get("/oauth/callback")
async def oauth_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    if error:
        return RedirectResponse(url=f"/?error={error}", status_code=302)
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing code or state")
    try:
        result = await conn_svc.complete_oauth_callback(code=code, state=state)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except PostHogOAuthError as exc:
        logger.exception(
            "oauth_callback_failed status=%s payload=%s",
            exc.status_code,
            exc.payload,
        )
        raise HTTPException(
            status_code=502,
            detail="PostHog OAuth/token exchange failed. Check server logs.",
        ) from exc

    if not result.get("projects"):
        return RedirectResponse(url="/?connected=1&warn=no_projects", status_code=302)
    return RedirectResponse(url="/?connected=1", status_code=302)
