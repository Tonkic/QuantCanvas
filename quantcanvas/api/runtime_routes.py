from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from quantcanvas.runtime import get_runtime_manager

from .auth_routes import require_admin, require_csrf, require_user

router = APIRouter(prefix="/api/runtimes", tags=["runtimes"])


@router.get("")
def list_runtimes(_: Annotated[dict, Depends(require_user)]) -> list[dict[str, object]]:
    return get_runtime_manager().list()


@router.post("/{runtime_id}/start", dependencies=[Depends(require_csrf)])
def start_runtime(runtime_id: str, _: Annotated[dict, Depends(require_admin)]) -> dict[str, object]:
    try:
        return get_runtime_manager().start(runtime_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/{runtime_id}/stop", dependencies=[Depends(require_csrf)])
def stop_runtime(runtime_id: str, _: Annotated[dict, Depends(require_admin)]) -> dict[str, object]:
    try:
        return get_runtime_manager().stop(runtime_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/{runtime_id}/probe", dependencies=[Depends(require_csrf)])
def probe_runtime(runtime_id: str, _: Annotated[dict, Depends(require_admin)]) -> dict[str, object]:
    try:
        return get_runtime_manager().probe(runtime_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.get("/{runtime_id}/logs")
def runtime_logs(
    runtime_id: str,
    _: Annotated[dict, Depends(require_user)],
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, object]:
    try:
        return {"runtime_id": runtime_id, "lines": get_runtime_manager().logs(runtime_id, limit)}
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
