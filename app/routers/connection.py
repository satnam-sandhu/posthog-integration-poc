from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.config import get_settings
from app.services import connections as conn_svc

router = APIRouter(prefix="/api", tags=["connection"])


def _tenant_id() -> str:
    return get_settings().default_tenant_id


@router.get("/connection")
async def get_connection():
    """POC: unauthenticated. Do not expose on a public host without auth."""
    return conn_svc.get_connection_summary(_tenant_id())


@router.delete("/connection")
async def delete_connection():
    """POC: unauthenticated. Deletes local rows only (does not revoke at PostHog)."""
    conn_svc.disconnect(_tenant_id())
    return {"ok": True}


@router.get("/connection/projects/{project_row_id}/instrumentation")
async def project_instrumentation(project_row_id: str):
    """POC: returns full phc_ token. Must be authZ + audited in production."""
    try:
        return conn_svc.get_project_instrumentation(_tenant_id(), project_row_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
