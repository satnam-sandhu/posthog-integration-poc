from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import Settings, get_settings, OAUTH_REQUIRED_ACCESS_LEVEL, get_oauth_scopes
from app.oauth_pkce import code_challenge_s256


class PostHogOAuthError(Exception):
    def __init__(self, message: str, *, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


def build_authorize_url(*, state: str, code_verifier: str, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": settings.client_id,
        "redirect_uri": settings.redirect_uri,
        "scope": get_oauth_scopes(),
        "state": state,
        "code_challenge": code_challenge_s256(code_verifier),
        "code_challenge_method": "S256",
    }
    if OAUTH_REQUIRED_ACCESS_LEVEL:
        params["required_access_level"] = OAUTH_REQUIRED_ACCESS_LEVEL
    return f"{settings.authorize_url}?{urlencode(params)}"


async def exchange_code_for_tokens(
    *,
    code: str,
    code_verifier: str,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.redirect_uri,
        "client_id": settings.client_id,
        "code_verifier": code_verifier,
    }
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        response = await client.post(
            settings.token_url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        )
    return _parse_token_response(response)


async def refresh_access_token(
    *,
    refresh_token: str,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": settings.client_id,
    }
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        response = await client.post(
            settings.token_url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        )
    return _parse_token_response(response)


async def fetch_userinfo(
    *,
    access_token: str,
    settings: Settings | None = None,
) -> dict[str, Any]:
    settings = settings or get_settings()
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as client:
        response = await client.get(
            settings.userinfo_url,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )
    if response.status_code >= 400:
        raise PostHogOAuthError(
            "userinfo request failed",
            status_code=response.status_code,
            payload=_safe_json(response),
        )
    return response.json()


async def api_get(
    *,
    api_host: str,
    path: str,
    access_token: str,
    settings: Settings | None = None,
    params: dict[str, Any] | None = None,
    client: httpx.AsyncClient | None = None,
) -> Any:
    settings = settings or get_settings()
    url = f"{api_host.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}

    async def _do(http: httpx.AsyncClient) -> Any:
        response = await http.get(url, headers=headers, params=params)
        if response.status_code >= 400:
            raise PostHogOAuthError(
                f"API GET {path} failed",
                status_code=response.status_code,
                payload=_safe_json(response),
            )
        return response.json()

    if client is not None:
        return await _do(client)
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as own:
        return await _do(own)


async def api_post(
    *,
    api_host: str,
    path: str,
    access_token: str,
    json_body: dict[str, Any],
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
) -> Any:
    settings = settings or get_settings()
    url = f"{api_host.rstrip('/')}{path}"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    async def _do(http: httpx.AsyncClient) -> Any:
        response = await http.post(url, json=json_body, headers=headers)
        if response.status_code >= 400:
            raise PostHogOAuthError(
                f"API POST {path} failed",
                status_code=response.status_code,
                payload=_safe_json(response),
            )
        return response.json()

    if client is not None:
        return await _do(client)
    async with httpx.AsyncClient(timeout=settings.http_timeout_seconds) as own:
        return await _do(own)


def access_token_expires_at(token_payload: dict[str, Any]) -> str:
    expires_in = int(token_payload.get("expires_in") or 3600)
    # Refresh a bit early in production paths.
    skew = min(60, max(0, expires_in // 10))
    return (datetime.now(timezone.utc) + timedelta(seconds=expires_in - skew)).isoformat()


def infer_api_host(token_payload: dict[str, Any], settings: Settings | None = None) -> tuple[str, str]:
    """Return (api_host, region) from token metadata when present.

    If PostHog omits region fields, defaults to US. Callers that get empty
    project lists should try the other region (see _discover_projects).
    """
    settings = settings or get_settings()
    for key in ("api_host", "posthog_base_url", "instance_url"):
        value = token_payload.get(key)
        if isinstance(value, str) and value.startswith("http"):
            region = "eu" if "eu.posthog.com" in value else "us"
            return value.rstrip("/"), region

    raw = token_payload.get("posthog_region") or token_payload.get("region")
    if raw is None:
        return "https://us.posthog.com", "us"
    region = str(raw).lower()
    if region == "eu":
        return "https://eu.posthog.com", "eu"
    if region == "us":
        return "https://us.posthog.com", "us"
    # Unknown value — still default US but keep string for debugging in DB
    return "https://us.posthog.com", region


def _parse_token_response(response: httpx.Response) -> dict[str, Any]:
    payload = _safe_json(response)
    if response.status_code >= 400:
        detail = payload.get("error_description") or payload.get("error") or response.text
        raise PostHogOAuthError(
            f"token endpoint error: {detail}",
            status_code=response.status_code,
            payload=payload,
        )
    if "access_token" not in payload:
        raise PostHogOAuthError("token response missing access_token", payload=payload)
    return payload


def _safe_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except Exception:
        return {"raw": response.text}
