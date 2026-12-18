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
    themes: list[ThemeOut] = []


class ThemeOut(BaseModel):
    slug: str
    procedures: list[ThematicProcedureOut] = []


class ThematicProcedureOut(BaseModel):
    slug: str
    title: str
    theme: str = ""
    summary: str = ""
    url: str


def _read_procedures(data_dir) -> dict[str, Any]:
    try:
        raw = json.loads((data_dir / PROCEDURES_FILENAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        logger.warning("procedures.json unreadable", exc_info=True)
        return {}
    return raw if isinstance(raw, dict) else {}


def _read_themes(data_dir) -> dict[str, Any]:
    try:
        raw = json.loads((data_dir / "thematic_procedures.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception:
        logger.warning("thematic_procedures.json unreadable", exc_info=True)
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
    return ProceduresResponse(
        guides=guides,
        total_procedures=len(data.get("procedures", [])),
        themes=_theme_items(ctx.settings.data_dir),
    )


def _theme_items(data_dir) -> list[ThemeOut]:
    data = _read_themes(data_dir)
    by_url: dict[str, dict] = {}
    for p in data.get("procedures", []):
        if p.get("url"):
            by_url[p["url"]] = p
    items: list[ThemeOut] = []
    for theme in data.get("themes", []):
        procedures = [
            ThematicProcedureOut(**by_url[url])
            for url in theme.get("procedure_urls", [])
            if url in by_url
        ]
        items.append(ThemeOut(slug=theme.get("slug", ""), procedures=procedures))
    return items
