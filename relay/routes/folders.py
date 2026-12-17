from __future__ import annotations

import aiosqlite
from fastapi import APIRouter, Depends

from .. import service
from ..auth import require_api_key
from ..database import get_db
from ..identity import Actor
from ..models import FolderListResponse, RefileRequest, RefileResponse

router = APIRouter(tags=["folders"])


@router.get(
    "/folders",
    response_model=FolderListResponse,
    dependencies=[Depends(require_api_key)],
)
async def list_folders(
    db: aiosqlite.Connection = Depends(get_db),
) -> FolderListResponse:
    """First-level vault folders with post counts — for the sidebar tree view."""
    return await service.list_folders(db)


@router.post("/folders/refile", response_model=RefileResponse)
async def refile_posts(
    body: RefileRequest,
    db: aiosqlite.Connection = Depends(get_db),
    actor: Actor = Depends(require_api_key),
) -> RefileResponse:
    """Move posts into the folder their tags call for now — after a taxonomy
    change or a retag. A dry run unless `dry_run` is false; full access only."""
    return await service.refile_posts(db, body.ids, dry_run=body.dry_run, actor=actor)
