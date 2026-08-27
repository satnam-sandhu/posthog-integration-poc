from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.config import get_settings
from app.services import connections as conn_svc
from app.services.posthog_oauth import PostHogOAuthError

router = APIRouter(prefix="/api", tags=["connection"])


def _tenant_id() -> str:
    return get_settings().default_tenant_id


@router.get("/connection")
async def get_connection():
    """Lab: unauthenticated. Do not expose on a public host without auth."""
    return conn_svc.get_connection_summary(_tenant_id())


@router.delete("/connection")
async def delete_connection():
    """Lab: unauthenticated. Deletes local rows only (does not revoke at PostHog)."""
    conn_svc.disconnect(_tenant_id())
    return {"ok": True}


@router.post("/connection/projects/{project_row_id}/select")
async def select_project(project_row_id: str):
    """Select the PostHog project (dropdown change). Sets ready=true."""
    try:
        return conn_svc.select_project(_tenant_id(), project_row_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/connection/selection")
async def clear_selection():
    """Clear project selection without disconnecting OAuth."""
    try:
        return conn_svc.clear_project_selection(_tenant_id())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/connection/validate")
async def validate_connection():
    """Re-validate stored OAuth + selected project (returning-user path)."""
    try:
        return await conn_svc.validate_connection(_tenant_id())
    except PostHogOAuthError as exc:
        raise HTTPException(
            status_code=502,
            detail="PostHog validation failed. Check server logs.",
        ) from exc


@router.get("/connection/instrumentation")
async def selected_instrumentation():
    """View selected project's phc_ + hosts (JSON)."""
    try:
        return conn_svc.get_selected_instrumentation(_tenant_id())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/connection/instrumentation/download")
async def download_instrumentation_env():
    """Download .env snippet for selected project (phc_ + host)."""
    try:
        payload = conn_svc.get_selected_instrumentation(_tenant_id())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    filename = f"posthog-{payload['project_id']}.env"
    return Response(
        content=payload["env_file"],
        media_type="application/x-env",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/connection/projects/{project_row_id}/instrumentation")
async def project_instrumentation(project_row_id: str):
    """View phc_ for a project (selected always; others need ALLOW_DEBUG_REVEAL_KEYS)."""
    try:
        return conn_svc.get_project_instrumentation(_tenant_id(), project_row_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
