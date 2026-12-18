"""Passage search inside a workspace (evidence browser; no answer composition)."""
from __future__ import annotations

import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.services import documents as docs
from app.api.services import gateways
from app.config import get_settings
from app.security.deps import WorkspaceDep

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["search"])


@router.get("/search")
def search(
    ws: WorkspaceDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    document_id: Annotated[uuid.UUID | None, Query()] = None,
    limit: Annotated[int | None, Query(ge=1, le=50)] = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    k = limit or get_settings().search_top_k
    if document_id is not None:
        docs.require_document(ws.conn, ws.id, document_id)
    results = gateways.search_passages(ws.conn, firm_id=ws.firm_id, workspace_id=ws.id, query=q,
                                       document_id=document_id, limit=k)
    return {
        "results": results,
        "meta": {
            "count": len(results),
            "limit": k,
            "scope": "document" if document_id else "workspace",
            "document_id": document_id,
            "took_ms": round((time.perf_counter() - started) * 1000, 1),
        },
    }
