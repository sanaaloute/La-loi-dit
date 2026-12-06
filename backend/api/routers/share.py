"""Share router: public read-only answer links.

``POST /share`` (authenticated) snapshots one answer behind an unguessable
token; ``GET /share/{token}`` is PUBLIC (no auth) — the whole point is that
the recipient has no account. Shared snapshots die with the author's account
(``UserStore.delete_user``).

Anti-abuse: the preferred creation flow references a STORED assistant
message (``session_id`` + ``index``) — the server re-reads it owner-scoped
and snapshots its real content, so clients can no longer publish arbitrary
text under the platform's domain. The legacy raw-content body is still
accepted for one release (older web/mobile builds) but is HTML-sanitized
and, like the new flow, bound by a per-user quota.
"""

from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from backend.api.deps import get_ctx, require_user
from backend.core.models import parse_answer_json
from backend.security.jwt import TokenPayload

router = APIRouter(prefix="/share", tags=["share"])

_TAG_RE = re.compile(r"<[^>]*>")


def _strip_html(text: str) -> str:
    """Drop any HTML markup from client-supplied legacy share content."""
    return _TAG_RE.sub("", text)


class ShareIn(BaseModel):
    """Creation payload: a stored-message reference (preferred) or the
    DEPRECATED raw snapshot (sanitized; kept one release for old clients)."""

    session_id: str = Field(default="", max_length=128)
    index: int = Field(default=-1, ge=-1)
    query: str = Field(default="", max_length=2000)
    answer: str = Field(default="", max_length=64_000)
    citations: list[dict] = Field(default_factory=list, max_length=50)
    confidence: float = 0.0


class ShareOut(BaseModel):
    token: str
    url_path: str  # /partage/<token> on the web app


class SharedAnswerOut(BaseModel):
    query: str
    answer: str
    citations: list[dict]
    confidence: float
    created_at: str


def _user_store(request: Request):
    store = getattr(get_ctx(request), "user_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")
    return store


async def _snapshot_from_session(
    request: Request, user_id: str, session_id: str, index: int
) -> tuple[str, str, str, float]:
    """Read one stored assistant message (owner-scoped) and return the share
    snapshot ``(query, answer, citations_json, confidence)`` built from it."""
    ctx = get_ctx(request)
    if ctx.memory is None:
        raise HTTPException(status_code=503, detail="chat history unavailable")
    messages = await ctx.memory.get_session_messages(user_id, session_id)
    if not messages:
        raise HTTPException(status_code=404, detail="Session introuvable.")
    if index < 0:
        # Default: the latest assistant message of the session — clients
        # sharing "this answer" right after a turn need no index bookkeeping.
        index = next(
            (i for i in range(len(messages) - 1, -1, -1) if messages[i].role == "assistant"),
            -1,
        )
    if index < 0 or index >= len(messages):
        raise HTTPException(status_code=404, detail="Message introuvable.")
    message = messages[index]
    if message.role != "assistant":
        raise HTTPException(status_code=422, detail="Seules les réponses de l'assistant se partagent.")
    parsed = parse_answer_json(message.content)
    if parsed is not None:
        answer = parsed["answer"]
        citations = parsed.get("citations") or []
        confidence = float(parsed.get("confidence") or 0.0)
    else:
        # Older turns stored as plain text remain shareable.
        answer, citations, confidence = message.content, [], 0.0
    query = ""
    if index > 0 and messages[index - 1].role == "user":
        query = messages[index - 1].content
    return (
        query[:2000],
        answer[:64_000],
        json.dumps(citations[:50], ensure_ascii=False),
        confidence,
    )


@router.post("", response_model=ShareOut, status_code=201)
async def create_share(
    payload: ShareIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> ShareOut:
    """Snapshot an answer for public sharing.

    Preferred: ``{session_id, index}`` references a stored assistant
    message and the server snapshots its content. Legacy raw
    ``{query, answer, citations}`` bodies are sanitized and deprecated.
    """
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    store = _user_store(request)
    settings = get_ctx(request).settings

    if await store.count_shares(user.user_id) >= settings.share_max_per_user:
        raise HTTPException(
            status_code=400,
            detail=f"Nombre maximal de liens de partage atteint ({settings.share_max_per_user}). "
            "Supprimez un lien existant avant d'en créer un nouveau.",
        )

    if payload.session_id:
        query, answer, citations_json, confidence = await _snapshot_from_session(
            request, user.user_id, payload.session_id, payload.index
        )
    else:
        if not payload.answer.strip():
            raise HTTPException(
                status_code=422,
                detail="Fournissez session_id+index (référence à une réponse) "
                "ou un contenu à partager.",
            )
        query = _strip_html(payload.query)
        answer = _strip_html(payload.answer)
        citations_json = json.dumps(
            [c for c in payload.citations if isinstance(c, dict)], ensure_ascii=False
        )
        confidence = payload.confidence

    token = await store.create_share(user.user_id, query, answer, citations_json, confidence)
    if token is None:
        raise HTTPException(status_code=503, detail="user store unavailable")
    return ShareOut(token=token, url_path=f"/partage/{token}")


@router.get("/{token}", response_model=SharedAnswerOut)
async def get_shared_answer(token: str, request: Request) -> SharedAnswerOut:
    """PUBLIC: read a shared answer snapshot (no auth, 404 when unknown)."""
    record = await _user_store(request).get_share(token)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown or expired share link")
    try:
        citations = json.loads(record["citations_json"] or "[]")
    except ValueError:
        citations = []
    return SharedAnswerOut(
        query=record["query"],
        answer=record["answer"],
        citations=citations,
        confidence=record["confidence"],
        created_at=record["created_at"],
    )


@router.delete("/{token}", status_code=204, response_class=Response)
async def delete_share(
    token: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> Response:
    """Delete one of the caller's share links (owner-scoped, 404 otherwise)."""
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    deleted = await _user_store(request).delete_share(user.user_id, token)
    if not deleted:
        raise HTTPException(status_code=404, detail="unknown share link")
    return Response(status_code=204)
