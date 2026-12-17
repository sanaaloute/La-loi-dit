"""Procedures router: life-event administrative guides (spec "Démarches").

Serves ``data/procedures.json`` (built by scripts/crawl_procedures.py from
service-public.gov.bf): the 11 life-event guides (house, business, birth,
marriage, CNIB, passport, retirement, school, death, criminal record, job
search) with their associated procedure fiches (cost, delay, description,
competent authority, source link).

Read-only, VIEWER role like the corpus sources.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from backend.api.deps import get_ctx
from backend.core.models import Role
from backend.security.jwt import TokenPayload
from backend.security.rbac import require_role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/procedures", tags=["procedures"])

PROCEDURES_FILENAME = "procedures.json"


class ProcedureOut(BaseModel):
    slug: str
    title: str
    theme: str = ""
    public: str = ""
    cost: str = ""
    delay: str = ""
    description: str = ""
    updated_at: str = ""
    url: str


class GuideOut(BaseModel):
    slug: str
    title: str
    subtitle: str = ""
    url: str
    procedures: list[ProcedureOut] = []


class ProceduresResponse(BaseModel):
    guides: list[GuideOut]
    total_procedures: int


def _read_procedures(data_dir) -> dict[str, Any]:
    try:
        raw = json.loads((data_dir / PROCEDURES_FILENAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        logger.warning("procedures.json unreadable", exc_info=True)
        return {}
    return raw if isinstance(raw, dict) else {}


@router.get("", response_model=ProceduresResponse)
async def list_procedures(
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> ProceduresResponse:
    """Life-event guides with their procedure fiches nested, ready for the UI."""
    ctx = get_ctx(request)
    data = _read_procedures(ctx.settings.data_dir)
    by_url = {p.get("url"): p for p in data.get("procedures", []) if p.get("url")}
    guides: list[GuideOut] = []
    for g in data.get("guides", []):
        procedures = [
            ProcedureOut(**by_url[url])
            for url in g.get("procedure_urls", [])
            if url in by_url
        ]
        guides.append(
            GuideOut(
                slug=g.get("slug", ""),
                title=g.get("title", ""),
                subtitle=g.get("subtitle", ""),
                url=g.get("url", ""),
                procedures=procedures,
            )
        )
    return ProceduresResponse(guides=guides, total_procedures=len(data.get("procedures", [])))
