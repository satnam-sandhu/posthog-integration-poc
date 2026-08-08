from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import get_settings, get_oauth_scopes
from app.crypto import decrypt_str, encrypt_str, mask_secret
from app.db import get_db, row_to_dict, utc_now
from app.oauth_pkce import generate_code_verifier, generate_state
from app.services import posthog_oauth as ph


def create_oauth_state(tenant_id: str) -> tuple[str, str, str]:
    """Returns (state, code_verifier, authorize_url)."""
    settings = get_settings()
    state = generate_state()
    verifier = generate_code_verifier()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=settings.oauth_state_ttl_seconds)

    with get_db() as conn:
        conn.execute("DELETE FROM oauth_states WHERE expires_at < ?", (utc_now(),))
        conn.execute(
            """
            INSERT INTO oauth_states (state, tenant_id, code_verifier, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (state, tenant_id, verifier, now.isoformat(), expires.isoformat()),
        )

    return state, verifier, ph.build_authorize_url(state=state, code_verifier=verifier)


def consume_oauth_state(state: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM oauth_states WHERE state = ?",
            (state,),
        ).fetchone()
        if row is None:
            raise ValueError("Invalid or expired OAuth state")
        data = dict(row)
        conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))

    if data["expires_at"] < utc_now():
        raise ValueError("OAuth state expired; start Connect PostHog again")
    return data


async def complete_oauth_callback(*, code: str, state: str) -> dict[str, Any]:
    oauth_state = consume_oauth_state(state)
    tenant_id = oauth_state["tenant_id"]
    token_payload = await ph.exchange_code_for_tokens(
        code=code,
        code_verifier=oauth_state["code_verifier"],
    )

    access_token = token_payload["access_token"]
    refresh_token = token_payload.get("refresh_token")
    if not refresh_token:
        raise ph.PostHogOAuthError("token response missing refresh_token")

    api_host, region = ph.infer_api_host(token_payload)
    userinfo: dict[str, Any] = {}
    try:
        userinfo = await ph.fetch_userinfo(access_token=access_token)
    except ph.PostHogOAuthError:
        # userinfo optional if openid scope missing; connection still usable
        pass

    projects, api_host, region = await _discover_projects_with_region_fallback(
        api_host=api_host,
        region=region,
        access_token=access_token,
    )
    connection = _persist_connection(
        tenant_id=tenant_id,
        token_payload=token_payload,
        api_host=api_host,
        region=region,
        userinfo=userinfo,
        projects=projects,
    )
    return connection


async def _discover_projects_with_region_fallback(
    *,
    api_host: str,
    region: str,
    access_token: str,
) -> tuple[list[dict[str, Any]], str, str]:
    """Try inferred host first; if empty, try the other cloud region once."""
    projects = await _discover_projects(api_host=api_host, access_token=access_token)
    if projects:
        return projects, api_host, region

    if "us.posthog.com" in api_host:
        alt_host, alt_region = "https://eu.posthog.com", "eu"
    elif "eu.posthog.com" in api_host:
        alt_host, alt_region = "https://us.posthog.com", "us"
    else:
        return projects, api_host, region

    alt_projects = await _discover_projects(api_host=alt_host, access_token=access_token)
    if alt_projects:
        return alt_projects, alt_host, alt_region
    return projects, api_host, region


async def _discover_projects(*, api_host: str, access_token: str) -> list[dict[str, Any]]:
    """Fetch projects + api_token (phc_...) for SDK instrumentation."""
    try:
        payload = await ph.api_get(api_host=api_host, path="/api/projects/", access_token=access_token)
    except ph.PostHogOAuthError:
        try:
            current = await ph.api_get(
                api_host=api_host,
                path="/api/projects/@current/",
                access_token=access_token,
            )
        except ph.PostHogOAuthError:
            return []
        return [current] if isinstance(current, dict) else []

    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return []

    projects: list[dict[str, Any]] = []
    for item in results:
        if not isinstance(item, dict) or "id" not in item:
            continue
        if item.get("api_token"):
            projects.append(item)
            continue
        try:
            detail = await ph.api_get(
                api_host=api_host,
                path=f"/api/projects/{item['id']}/",
                access_token=access_token,
            )
            if isinstance(detail, dict) and detail.get("api_token"):
                projects.append(detail)
        except ph.PostHogOAuthError:
            continue
    return projects


def _persist_connection(
    *,
    tenant_id: str,
    token_payload: dict[str, Any],
    api_host: str,
    region: str,
    userinfo: dict[str, Any],
    projects: list[dict[str, Any]],
) -> dict[str, Any]:
    now = utc_now()
    connection_id = str(uuid.uuid4())
    org = _extract_organization(userinfo, projects)
    scopes = token_payload.get("scope") or get_oauth_scopes()

    with get_db() as conn:
        existing = conn.execute(
            "SELECT id FROM posthog_connections WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
        if existing:
            connection_id = existing["id"]
            conn.execute(
                """
                UPDATE posthog_connections
                SET posthog_user_uuid = ?,
                    posthog_user_email = ?,
                    organization_id = ?,
                    organization_name = ?,
                    region = ?,
                    api_host = ?,
                    status = ?,
                    scopes = ?,
                    selected_project_id = NULL,
                    selected_project_name = NULL,
                    confirmed_at = NULL,
                    last_validated_at = NULL,
                    updated_at = ?,
                    last_refreshed_at = ?
                WHERE id = ?
                """,
                (
                    userinfo.get("sub") or userinfo.get("uuid"),
                    userinfo.get("email"),
                    org.get("id"),
                    org.get("name"),
                    region,
                    api_host,
                    "pending_project" if projects else "pending_key",
                    scopes,
                    now,
                    now,
                    connection_id,
                ),
            )
            conn.execute("DELETE FROM posthog_projects WHERE connection_id = ?", (connection_id,))
        else:
            conn.execute(
                """
                INSERT INTO posthog_connections (
                    id, tenant_id, posthog_user_uuid, posthog_user_email,
                    organization_id, organization_name, region, api_host,
                    status, scopes, connected_at, updated_at, last_refreshed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    connection_id,
                    tenant_id,
                    userinfo.get("sub") or userinfo.get("uuid"),
                    userinfo.get("email"),
                    org.get("id"),
                    org.get("name"),
                    region,
                    api_host,
                    "pending_project" if projects else "pending_key",
                    scopes,
                    now,
                    now,
                    now,
                ),
            )

        conn.execute(
            """
            INSERT INTO oauth_credentials (
                connection_id, access_token_enc, refresh_token_enc,
                token_type, access_token_expires_at, scope, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(connection_id) DO UPDATE SET
                access_token_enc = excluded.access_token_enc,
                refresh_token_enc = excluded.refresh_token_enc,
                token_type = excluded.token_type,
                access_token_expires_at = excluded.access_token_expires_at,
                scope = excluded.scope,
                updated_at = excluded.updated_at
            """,
            (
                connection_id,
                encrypt_str(token_payload["access_token"]),
                encrypt_str(token_payload["refresh_token"]),
                token_payload.get("token_type") or "Bearer",
                ph.access_token_expires_at(token_payload),
                scopes,
                now,
            ),
        )

        for project in projects:
            api_token = project.get("api_token")
            if not api_token:
                continue
            conn.execute(
                """
                INSERT INTO posthog_projects (
                    id, connection_id, project_id, project_uuid, name,
                    api_token_enc, is_primary, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    connection_id,
                    int(project["id"]),
                    project.get("uuid"),
                    project.get("name") or f"Project {project['id']}",
                    encrypt_str(api_token),
                    0,
                    now,
                    now,
                ),
            )

    return get_connection_summary(tenant_id)


def _extract_organization(userinfo: dict[str, Any], projects: list[dict[str, Any]]) -> dict[str, Any]:
    org = userinfo.get("organization")
    if isinstance(org, dict):
        return {"id": org.get("id"), "name": org.get("name")}
    if projects:
        first = projects[0]
        return {"id": first.get("organization"), "name": None}
    return {}


def get_connection_summary(tenant_id: str) -> dict[str, Any]:
    settings = get_settings()
    with get_db() as conn:
        connection = row_to_dict(
            conn.execute(
                "SELECT * FROM posthog_connections WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        )
        if not connection:
            return {
                "authenticated": False,
                "ready": False,
                "tenant_id": tenant_id,
                "debug_reveal_enabled": settings.allow_debug_reveal_keys,
            }

        projects = [
            dict(row)
            for row in conn.execute(
                """
                SELECT id, project_id, project_uuid, name, is_primary, api_token_enc
                FROM posthog_projects
                WHERE connection_id = ?
                ORDER BY name ASC
                """,
                (connection["id"],),
            ).fetchall()
        ]

    selected_id = connection.get("selected_project_id")
    public_projects = []
    for project in projects:
        item = {
            "id": project["id"],
            "project_id": project["project_id"],
            "project_uuid": project["project_uuid"],
            "name": project["name"],
            "selected": selected_id is not None and int(project["project_id"]) == int(selected_id),
        }
        if settings.allow_debug_reveal_keys:
            item["api_token_masked"] = mask_secret(decrypt_str(project["api_token_enc"]))
        public_projects.append(item)

    warning = None
    if not public_projects:
        warning = (
            "Authenticated but no projects with api_token were synced. "
            "Check OAuth scopes (project:read), org selection, and api_host region."
        )
    elif connection["status"] == "pending_project" or (
        connection.get("selected_project_id") is None and connection["status"] == "active"
    ):
        warning = "Select a PostHog project before instrumentation can proceed."

    ready = connection["status"] == "active" and selected_id is not None

    return {
        "authenticated": True,
        "ready": ready,
        # Back-compat for older UI checks
        "connected": True,
        "tenant_id": tenant_id,
        "warning": warning,
        "debug_reveal_enabled": settings.allow_debug_reveal_keys,
        "connection": {
            "id": connection["id"],
            "status": connection["status"],
            "region": connection["region"],
            "api_host": connection["api_host"],
            "organization_id": connection["organization_id"],
            "organization_name": connection["organization_name"],
            "posthog_user_email": connection["posthog_user_email"],
            "scopes": connection["scopes"],
            "selected_project_id": connection.get("selected_project_id"),
            "selected_project_name": connection.get("selected_project_name"),
            "confirmed_at": connection.get("confirmed_at"),
            "connected_at": connection["connected_at"],
            "updated_at": connection["updated_at"],
            "last_refreshed_at": connection["last_refreshed_at"],
            "last_validated_at": connection.get("last_validated_at"),
        },
        "projects": public_projects,
    }


def select_project(tenant_id: str, project_row_id: str) -> dict[str, Any]:
    """Explicit project confirmation (Helix ticket: require confirm before ready)."""
    now = utc_now()
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT p.*, c.id AS connection_id, c.tenant_id, c.status
            FROM posthog_projects p
            JOIN posthog_connections c ON c.id = p.connection_id
            WHERE p.id = ? AND c.tenant_id = ?
            """,
            (project_row_id, tenant_id),
        ).fetchone()
        if row is None:
            raise LookupError("Project not found")
        data = dict(row)
        if data["status"] in {"invalid", "needs_reauth"}:
            raise ValueError("Connection is not usable; reconnect PostHog first")

        conn.execute(
            "UPDATE posthog_projects SET is_primary = 0 WHERE connection_id = ?",
            (data["connection_id"],),
        )
        conn.execute(
            "UPDATE posthog_projects SET is_primary = 1, updated_at = ? WHERE id = ?",
            (now, project_row_id),
        )
        conn.execute(
            """
            UPDATE posthog_connections
            SET selected_project_id = ?,
                selected_project_name = ?,
                confirmed_at = ?,
                status = 'active',
                updated_at = ?
            WHERE id = ?
            """,
            (
                int(data["project_id"]),
                data["name"],
                now,
                now,
                data["connection_id"],
            ),
        )
    return get_connection_summary(tenant_id)


def clear_project_selection(tenant_id: str) -> dict[str, Any]:
    """Clear confirmed project (wrong-project scenario) without wiping OAuth."""
    now = utc_now()
    with get_db() as conn:
        connection = conn.execute(
            "SELECT id, status FROM posthog_connections WHERE tenant_id = ?",
            (tenant_id,),
        ).fetchone()
        if connection is None:
            raise LookupError("No PostHog connection")
        if connection["status"] in {"invalid", "needs_reauth"}:
            raise ValueError("Connection is not usable; reconnect PostHog first")
        conn.execute(
            "UPDATE posthog_projects SET is_primary = 0 WHERE connection_id = ?",
            (connection["id"],),
        )
        conn.execute(
            """
            UPDATE posthog_connections
            SET selected_project_id = NULL,
                selected_project_name = NULL,
                confirmed_at = NULL,
                status = 'pending_project',
                updated_at = ?
            WHERE id = ?
            """,
            (now, connection["id"]),
        )
    return get_connection_summary(tenant_id)


def get_project_instrumentation(tenant_id: str, project_row_id: str) -> dict[str, Any]:
    """Return phc_ + host for view/download. Selected project always allowed; others need debug flag."""
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT p.*, c.api_host, c.region, c.status, c.tenant_id,
                   c.selected_project_id
            FROM posthog_projects p
            JOIN posthog_connections c ON c.id = p.connection_id
            WHERE p.id = ? AND c.tenant_id = ?
            """,
            (project_row_id, tenant_id),
        ).fetchone()
    if row is None:
        raise LookupError("Project not found")
    data = dict(row)
    if data["status"] not in {"active", "pending_project"}:
        raise ValueError("Connection is not usable")
    is_selected = (
        data.get("selected_project_id") is not None
        and int(data["project_id"]) == int(data["selected_project_id"])
    )
    if not is_selected and not get_settings().allow_debug_reveal_keys:
        raise PermissionError(
            "Select this project first, or set ALLOW_DEBUG_REVEAL_KEYS=true for debug access."
        )
    token = decrypt_str(data["api_token_enc"])
    ingest_host = f"https://{('eu' if data['region'] == 'eu' else 'us')}.i.posthog.com"
    return {
        "project_id": data["project_id"],
        "name": data["name"],
        "api_token": token,
        "api_host": data["api_host"],
        "ingest_host": ingest_host,
        "region": data["region"],
        "env_file": (
            f"POSTHOG_PROJECT_API_KEY={token}\n"
            f"POSTHOG_HOST={ingest_host}\n"
            f"POSTHOG_PROJECT_ID={data['project_id']}\n"
        ),
        "sdk_snippet": {
            "js": (
                f"posthog.init('{token}', {{ api_host: '{ingest_host}' }})"
            )
        },
    }


def get_selected_instrumentation(tenant_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT p.id
            FROM posthog_projects p
            JOIN posthog_connections c ON c.id = p.connection_id
            WHERE c.tenant_id = ?
              AND c.selected_project_id IS NOT NULL
              AND p.project_id = c.selected_project_id
            """,
            (tenant_id,),
        ).fetchone()
    if row is None:
        raise LookupError("No project selected")
    return get_project_instrumentation(tenant_id, row["id"])


async def validate_connection(tenant_id: str) -> dict[str, Any]:
    """Re-validate stored connection (Helix returning-user scenarios)."""
    now = utc_now()
    try:
        access_token, connection = await get_valid_access_token(tenant_id)
    except LookupError:
        return {
            "valid": False,
            "reason": "no_connection",
            "summary": get_connection_summary(tenant_id),
        }
    except ph.PostHogOAuthError as exc:
        with get_db() as conn:
            row = conn.execute(
                "SELECT id FROM posthog_connections WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
            if row:
                conn.execute(
                    """
                    UPDATE posthog_connections
                    SET status = 'needs_reauth', updated_at = ?
                    WHERE id = ?
                    """,
                    (now, row["id"]),
                )
        return {
            "valid": False,
            "reason": "reauth_required",
            "detail": str(exc),
            "summary": get_connection_summary(tenant_id),
        }

    selected_id = connection.get("selected_project_id")
    if not selected_id:
        with get_db() as conn:
            conn.execute(
                """
                UPDATE posthog_connections
                SET status = 'pending_project', updated_at = ?, last_validated_at = ?
                WHERE id = ?
                """,
                (now, now, connection["id"]),
            )
        return {
            "valid": False,
            "reason": "project_not_selected",
            "summary": get_connection_summary(tenant_id),
        }

    try:
        await ph.api_get(
            api_host=connection["api_host"],
            path=f"/api/projects/{selected_id}/",
            access_token=access_token,
        )
    except ph.PostHogOAuthError as exc:
        status = "needs_reauth" if (exc.status_code or 0) in {401, 403} else "invalid"
        with get_db() as conn:
            conn.execute(
                """
                UPDATE posthog_connections
                SET status = ?, updated_at = ?, last_validated_at = ?
                WHERE id = ?
                """,
                (status, now, now, connection["id"]),
            )
        return {
            "valid": False,
            "reason": status,
            "detail": str(exc),
            "summary": get_connection_summary(tenant_id),
        }

    with get_db() as conn:
        conn.execute(
            """
            UPDATE posthog_connections
            SET status = 'active', updated_at = ?, last_validated_at = ?
            WHERE id = ?
            """,
            (now, now, connection["id"]),
        )
    return {
        "valid": True,
        "reason": "ok",
        "summary": get_connection_summary(tenant_id),
    }


async def get_valid_access_token(tenant_id: str) -> tuple[str, dict[str, Any]]:
    """Return a usable pha_ access token, refreshing via phr_ when expired.

    Kept for porting: future product code that fetches PostHog data should call
    this instead of reading ciphertext directly.
    """
    with get_db() as conn:
        connection = row_to_dict(
            conn.execute(
                "SELECT * FROM posthog_connections WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        )
        if not connection:
            raise LookupError("No active PostHog connection")
        creds = row_to_dict(
            conn.execute(
                "SELECT * FROM oauth_credentials WHERE connection_id = ?",
                (connection["id"],),
            ).fetchone()
        )
        if not creds:
            raise LookupError("Missing OAuth credentials")

    expires_at = creds["access_token_expires_at"]
    access_token = decrypt_str(creds["access_token_enc"])
    if expires_at > utc_now():
        return access_token, connection

    refresh_token = decrypt_str(creds["refresh_token_enc"])
    token_payload = await ph.refresh_access_token(refresh_token=refresh_token)
    new_access = token_payload["access_token"]
    new_refresh = token_payload.get("refresh_token") or refresh_token
    now = utc_now()
    with get_db() as conn:
        conn.execute(
            """
            UPDATE oauth_credentials
            SET access_token_enc = ?,
                refresh_token_enc = ?,
                access_token_expires_at = ?,
                scope = COALESCE(?, scope),
                updated_at = ?
            WHERE connection_id = ?
            """,
            (
                encrypt_str(new_access),
                encrypt_str(new_refresh),
                ph.access_token_expires_at(token_payload),
                token_payload.get("scope"),
                now,
                connection["id"],
            ),
        )
        conn.execute(
            """
            UPDATE posthog_connections
            SET last_refreshed_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, connection["id"]),
        )
    connection["last_refreshed_at"] = now
    return new_access, connection


def disconnect(tenant_id: str) -> None:
    with get_db() as conn:
        conn.execute("DELETE FROM posthog_connections WHERE tenant_id = ?", (tenant_id,))
