"""GET /config — the read-only configuration view (``relay.config_view``)."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from .. import config_view
from ..auth import require_api_key
from ..identity import Actor
from ..models import ConfigResponse

router = APIRouter(tags=["status"])


@router.get("/config", response_model=ConfigResponse)
async def get_config(actor: Actor = Depends(require_api_key)) -> ConfigResponse:
    """Every server setting, grouped, with where its value came from. Secrets
    report only whether they are set. Full access only."""
    return config_view.build(actor=actor)
