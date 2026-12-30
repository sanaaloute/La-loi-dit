"""Chat router: REST, SSE streaming and WebSocket endpoints.

Streaming strategy: per-node graph updates (`stream_query`, stream_mode
"updates") flow as they happen and the final `ChatResponse` is reconstructed
from the accumulated node updates — the graph runs exactly once. LLM tokens
stream live: reasoning-capable nodes emit `reasoning_delta` frames and the
response generator emits the draft answer as `delta` frames as tokens arrive
(a corrective rewrite emits `delta_reset` first). When a run produced no live
deltas (cache hit, direct fast path, non-stream fallback), the verified
answer is typed out via `_answer_deltas` playback. A closing `final` event
always carries the full authoritative ChatResponse. Memory persistence happens
via the REST endpoint's `run_query` and, for SSE, after the stream finishes
successfully (`_stream_events` appends the same user/assistant turns); the
WebSocket path stays unpersisted, matching `stream_query`'s original
contract.)

All chat entry points create a Langfuse trace per request with descriptive
names, user/session ids, feature tags, and explicit input/output. The trace
id is returned to the client so explicit feedback can be scored on the
correct trace.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import date, datetime, timezone
from typing import Any, AsyncIterator, Literal, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from langchain_core.callbacks import AsyncCallbackHandler
from pydantic import BaseModel, ValidationError

from backend.agents.query_router import is_direct_shortcut
from backend.agents.response_generator import response_generator_node
from backend.api.deps import get_ctx, get_graph, require_user
from backend.core.answer_cache import AnswerCache, cache_identity, is_cacheable
from backend.core.attachments import AttachmentError, attachment_chunks, accepted_types_label, classify_extension, extract_attachment
from backend.core.config import Settings
from backend.core import plans, pricing
from backend.core.exceptions import QuotaExceededError
from backend.core.model_router import check_budget, resolve_llm, resolve_model_entry
from backend.core.models import ChatMessage, ChatRequest, ChatResponse, FinalAnswer, Role, parse_answer_json
from backend.core.state import GraphState
from backend.observability import metrics
from backend.observability.langfuse_client import (
    create_feedback_score,
    traced_chat_run,
    update_trace_output,
)
from backend.security.jwt import TokenPayload
from backend.security.rbac import has_role, require_role

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

_LIST_KEYS = {"trace", "errors"}  # state keys that accumulate across node updates


def _strip_trace_frame(event: dict[str, Any], include_trace: bool) -> dict[str, Any]:
    """Drop internal trace entries from a stream event for non-admin callers.

    Spec §48: the internal chain-of-thought is exposed to administrators
    only; other roles get trace-free stream frames and an empty final trace.
    """
    if include_trace:
        return event
    update = event.get("update")
    if isinstance(update, dict) and "trace" in update:
        event = {**event, "update": {k: v for k, v in update.items() if k != "trace"}}
    return event


class FeedbackPayload(BaseModel):
    trace_id: str
    score: Literal["thumbs-up", "thumbs-down"] | int = "thumbs-up"
    comment: Optional[str] = None


class CancelPayload(BaseModel):
    session_id: str


# Local task handles plus shared run metadata for multi-worker cancellation.
_RUNNING: dict[str, "asyncio.Task[Any]"] = {}
_RUN_PROGRESS: dict[str, str] = {}
_RUN_REGISTRY_PREFIX = "chat:run:"
_RUN_CANCEL_PREFIX = "chat:cancel:"
_RUN_WATCH_INTERVAL_SECONDS = 1.0

#: Persisted as the assistant turn when a run cannot complete after the client
#: disconnected (timeout/error), so history-polling recovery resolves with an
#: honest message instead of waiting for an answer that will never exist.
RUN_FAILURE_NOTE = (
    "Le traitement de votre question a dépassé le délai maximal ou a échoué "
    "côté serveur. Veuillez relancer la question — si le problème persiste, "
    "simplifiez-la ou réessayez plus tard."
)


def _run_key(session_id: str) -> str:
    return f"{_RUN_REGISTRY_PREFIX}{session_id}"


def _cancel_key(session_id: str) -> str:
    return f"{_RUN_CANCEL_PREFIX}{session_id}"


def _run_ttl(settings: Any) -> int:
    return max(60, int(settings.chat_run_timeout_seconds + 60))


def _run_id(task: "asyncio.Task[Any]") -> str:
    return str(getattr(task, "_yawoto_run_id", ""))


def _is_timed_out(task: "asyncio.Task[Any]") -> bool:
    return bool(getattr(task, "_yawoto_timed_out", False))


async def _set_run_node(session_id: str, run_id: str, node: Optional[str], ctx: Any) -> None:
    if node is not None:
        _RUN_PROGRESS[session_id] = node
    metadata = await ctx.cache.get(_run_key(session_id))
    if metadata is None:
        metadata = {"run_id": run_id}
    if isinstance(metadata, dict) and metadata.get("run_id") == run_id:
        metadata["node"] = node
        await ctx.cache.set(_run_key(session_id), metadata, ttl=_run_ttl(ctx.settings))


async def _watch_run(session_id: str, task: "asyncio.Task[Any]", ctx: Any) -> None:
    """Cancel the local task on a shared Stop request or the hard deadline.

    A transient cache error must not kill the watcher: it is the only
    enforcement of the run timeout and of cancel requests that landed on
    another worker, so a single failed read just retries on the next tick.
    """
    run_id = _run_id(task)
    deadline = time.perf_counter() + ctx.settings.chat_run_timeout_seconds
    while not task.done():
        try:
            cancelled = await ctx.cache.get(_cancel_key(session_id))
        except Exception:
            cancelled = None
        if isinstance(cancelled, dict) and cancelled.get("run_id") == run_id:
            task.cancel()
            return
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            setattr(task, "_yawoto_timed_out", True)
            logger.warning("chat run timed out", extra={"session_id": session_id})
            task.cancel()
            return
        try:
            await asyncio.sleep(min(_RUN_WATCH_INTERVAL_SECONDS, remaining))
        except asyncio.CancelledError:
            return


async def _register_run(session_id: str, task: "asyncio.Task[Any]", ctx: Any, run_id: str) -> None:
    if not session_id:
        return
    # A retry on the same session supersedes any run still draining from a
    # disconnected stream: without this, duplicate runs pile onto the single
    # GPU and every run crawls past its timeout.
    previous = _RUNNING.get(session_id)
    if previous is not None and previous is not task and not previous.done():
        previous.cancel()
        try:
            await ctx.cache.set(_cancel_key(session_id), {"run_id": _run_id(previous)}, ttl=_run_ttl(ctx.settings))
        except Exception:
            pass
    setattr(task, "_yawoto_run_id", run_id)
    _RUNNING[session_id] = task
    await _set_run_node(session_id, run_id, None, ctx)
    asyncio.create_task(_watch_run(session_id, task, ctx))


async def _unregister_run(session_id: str, task: "asyncio.Task[Any]", ctx: Any) -> None:
    if _RUNNING.get(session_id) is task:
        _RUNNING.pop(session_id, None)
    run_id = _run_id(task)
    if not run_id:
        return
    metadata = await ctx.cache.get(_run_key(session_id))
    if isinstance(metadata, dict) and metadata.get("run_id") == run_id:
        await ctx.cache.delete(_run_key(session_id))
        await ctx.cache.delete(_cancel_key(session_id))


async def _cancel_run(session_id: str, ctx: Any) -> bool:
    task = _RUNNING.get(session_id)
    run_id = _run_id(task) if task is not None else ""
    if not run_id:
        metadata = await ctx.cache.get(_run_key(session_id))
        if isinstance(metadata, dict):
            run_id = str(metadata.get("run_id") or "")
    if not run_id:
        return False
    await ctx.cache.set(_cancel_key(session_id), {"run_id": run_id}, ttl=_run_ttl(ctx.settings))
    if task is not None and not task.done():
        task.cancel()
    return True


async def _push_answer_ready(ctx: Any, user_id: Optional[str], session_id: str) -> None:
    """Notify a disconnected client that its answer landed in the history.

    This is the locked-phone path: the OS suspended the app, the run kept
    going server-side and was persisted, so the user's devices get a push
    instead of the answer dying with the stream. Never raises.
    """
    from backend.core.push import send_push_to_user

    await send_push_to_user(
        ctx,
        user_id,
        "Réponse prête",
        "Yawoto a terminé le traitement de votre question. Touchez pour l'afficher.",
        {"kind": "chat_answer", "session_id": session_id},
        channel="reponses",
    )


async def _persist_turn_with_retry(
    memory: Any,
    session_id: str,
    user_id: str,
    messages: list[ChatMessage],
    *,
    attempts: int = 3,
    delay_seconds: float = 2.0,
) -> bool:
    """Persist a chat turn, retrying transient store failures.

    A disconnected client recovers the answer ONLY from this write: a single
    transient failure (stale pooled connection, Postgres blip) must not lose
    the turn — the client would poll the history in vain and the question
    would appear to vanish. ``append_turn`` reports DB success with its
    return value; the in-memory mirror keeps the turn regardless, so even a
    total failure stays recoverable via the mirror fallback while the
    process lives.
    """
    for attempt in range(attempts):
        try:
            persisted = await memory.append_turn(session_id, user_id, messages)
        except Exception:
            persisted = False
        if persisted is not False:
            if attempt:
                logger.info(
                    "chat turn persisted on retry",
                    extra={"session_id": session_id},
                )
            return True
        logger.warning(
            "chat turn persist failed (attempt %d/%d)",
            attempt + 1,
            attempts,
            extra={"session_id": session_id},
        )
        if attempt + 1 < attempts:
            await asyncio.sleep(delay_seconds)
    logger.error(
        "chat turn not persisted to the database after %d attempts (mirror only)",
        attempts,
        extra={"session_id": session_id},
    )
    return False


async def _drain_run(
    session_id: str, task: "asyncio.Task[Any]", ctx: Any, user_id: Optional[str] = None
) -> None:
    """Keep a disconnected POST run registered until it finishes."""
    try:
        response = await task
    except asyncio.CancelledError:
        pass
    except Exception:
        logger.warning("chat run failed after client disconnect", exc_info=True)
    else:
        # run_query persisted the turn during the drain: the suspended client
        # recovers it from the session history — the push tells it to look.
        if getattr(response, "answer", None) is not None:
            await _push_answer_ready(ctx, user_id, session_id)
    finally:
        await _unregister_run(session_id, task, ctx)


@router.post("/chat/cancel")
async def chat_cancel(
    payload: CancelPayload,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> dict[str, bool]:
    """Stop an in-flight chat run from any API worker."""
    return {"cancelled": await _cancel_run(payload.session_id, get_ctx(request))}


@router.get("/chat/sessions/{session_id}/run")
async def get_chat_run_status(
    session_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """Return shared run status and current node for the UI progress poll."""
    ctx = get_ctx(request)
    task = _RUNNING.get(session_id)
    metadata = await ctx.cache.get(_run_key(session_id))
    running = (task is not None and not task.done()) or isinstance(metadata, dict)
    node = _RUN_PROGRESS.get(session_id)
    if node is None and isinstance(metadata, dict):
        node = metadata.get("node")
    return {"running": running, "node": node}


def _state_user_id(payload: ChatRequest, user: TokenPayload) -> str:
    """Identity a turn is recorded under.

    Authenticated callers: the JWT identity — DB `user_id` claim, falling
    back to the username — so history is keyed by a stable id the client
    cannot spoof (`payload.user_id` is ignored). Anonymous chats keep the
    ephemeral client-supplied id; they are simply not listable.
    """
    if user.sub != "anonymous":
        return user.user_id or user.sub
    return payload.user_id or "anonymous"


def _prompt_user_id(user: TokenPayload) -> str:
    """Stable identity used for the prompt audit trail.

    Authenticated users are recorded under their DB user id; anonymous
    callers fall back to their subject claim or the literal "anonymous".
    """
    if user.sub != "anonymous":
        return user.user_id or user.sub
    return "anonymous"


async def _session_allowed(ctx: Any, payload: ChatRequest, user_sub: str) -> bool:
    """False when ``payload.session_id`` belongs to a different user.

    Session ids are client-generated: without this check, knowing a victim's
    session id would let a caller pull the victim's history into their own
    chat context (context_agent.load_buffer is keyed by session id) and
    append into it. Unknown sessions may be claimed by the caller; a store
    hiccup fails open so history checks never break the chat path.
    """
    if not payload.session_id or getattr(ctx, "memory", None) is None:
        return True
    try:
        owner = await ctx.memory.session_owner(payload.session_id)
    except Exception:
        return True
    return owner is None or owner == user_sub


def _make_state(
    payload: ChatRequest,
    user_sub: str,
    attachments: Optional[list[Any]] = None,
) -> GraphState:
    from backend.workflows.graph import initial_state

    # ``user_sub`` is ALWAYS the JWT-derived identity computed by
    # ``_state_user_id`` — never ``payload.user_id``: the client-supplied id
    # is deprecated and ignored here so a forged one cannot read another
    # user's memories or write into another user's history.
    state = initial_state(
        payload.query,
        session_id=payload.session_id,
        user_id=user_sub,
        language=payload.language,
        scenario_date=payload.scenario_date.isoformat() if payload.scenario_date else None,
    )
    if attachments:
        # UPLOADED_DOCUMENT chunks ride the whole pipeline: retrieval_merge
        # keeps state evidence, and their authority (below legal sources) makes
        # the corpus win any conflict with the user's own documents.
        state["evidence"] = list(attachments)
    return state


async def _attachment_chunks(
    ctx: Any,
    payload: ChatRequest,
    user: TokenPayload,
    settings: Settings,
) -> list[Any]:
    """Load the caller's chat attachments as evidence chunks (tier-gated)."""
    ids = [a for a in payload.attachment_ids if a]
    if not ids:
        return []
    if not plans.attachments_allowed(user.tier or ""):
        raise HTTPException(
            status_code=403,
            detail="Les pièces jointes sont réservées aux offres Pro et Cabinet.",
        )
    ids = ids[: settings.chat_attachment_max_files]
    if not user.user_id or ctx.user_store is None:
        return []
    rows = await ctx.user_store.get_attachments(user.user_id, ids)
    return attachment_chunks(rows)


async def _attach_case_context(
    ctx: Any,
    payload: ChatRequest,
    user: TokenPayload,
    state: GraphState,
) -> None:
    """Attach a case folder's persistent memory and documents to a chat run.

    Ownership-checked (foreign or unknown folder_id -> 404). Case memory and
    user documents enter as case FACTS (UPLOADED_DOCUMENT chunks), never as
    legal authority; the shared answer cache is bypassed by callers.
    """
    folder_id = (payload.folder_id or "").strip()
    if not folder_id:
        return
    if not user.user_id or ctx.user_store is None:
        raise HTTPException(status_code=400, detail="Associer un dossier nécessite un compte connecté.")
    folder = await ctx.user_store.get_folder(user.user_id, folder_id)
    if folder is None:
        raise HTTPException(status_code=404, detail="Dossier introuvable.")

    from backend.api.routers.dossiers import _dossier_text
    from backend.core.attachments import MAX_INJECTED_CHARS_PER_DOC
    from backend.core.models import AuthorityLevel, EvidenceChunk, SearchKind
    from backend.legal_intel.case_memory import (
        build_or_refresh_case_memory,
        document_fingerprint,
        format_case_memory_block,
        load_case_memory,
    )

    all_docs = await ctx.user_store.list_dossiers(user.user_id, folder_id)
    docs: list[dict[str, Any]] = []
    texts: dict[str, str] = {}
    for d in all_docs:
        if d.get("status") != "ready":
            continue
        t = _dossier_text(ctx, user.user_id, d["id"])
        if t.strip():
            docs.append(d)
            texts[d["id"]] = t

    memory = await load_case_memory(ctx, user.user_id, folder_id, folder.get("name", ""))
    fp = document_fingerprint(docs)
    if not memory.extraction_stats.get("completed") or memory.document_fingerprint != fp:
        memory = await build_or_refresh_case_memory(ctx, user.user_id, folder, docs, texts, llm=None, force=True)

    state["case_id"] = folder_id
    state["case_memory_text"] = format_case_memory_block(memory, max_chars=4200)

    # Also inject folder documents as uploaded-document case-fact evidence so
    # citation verification can ground factual statements about the file itself.
    max_docs = min(len(docs), max(3, int(getattr(ctx.settings, "chat_attachment_max_files", 5) or 5)))
    folder_chunks: list[Any] = []
    for d in docs[:max_docs]:
        content = texts[d["id"]][:MAX_INJECTED_CHARS_PER_DOC]
        if len(texts[d["id"]]) > MAX_INJECTED_CHARS_PER_DOC:
            content += "\n… [document tronqué]"
        folder_chunks.append(
            EvidenceChunk(
                chunk_id=f"folderdoc-{d['id']}",
                document_id=d["id"],
                document_name=f"{d['name']} (pièce du dossier « {folder['name']} »)",
                content=content,
                source_kind=SearchKind.UPLOADED,
                authority=AuthorityLevel.UPLOADED_DOCUMENT,
                retrieval_score=1.0,
                confidence=0.85,
            )
        )
    existing = list(state.get("evidence", []) or [])
    existing_ids = {c.chunk_id for c in existing}
    state["evidence"] = [*existing, *[c for c in folder_chunks if c.chunk_id not in existing_ids]]


def _merge_update(merged: dict[str, Any], update: dict[str, Any]) -> None:
    """Merge one serialized node update into the accumulated final state."""
    for key, value in update.items():
        if key in _LIST_KEYS and isinstance(value, list):
            merged.setdefault(key, [])
            merged[key] = merged[key] + value
        else:
            merged[key] = value


def _final_response(
    merged: dict[str, Any],
    state: GraphState,
    started: float,
    *,
    trace_id: str = "",
) -> ChatResponse:
    """Reconstruct the ChatResponse from accumulated stream updates."""
    raw_answer = merged.get("final_answer")
    answer = FinalAnswer(**raw_answer) if isinstance(raw_answer, dict) else FinalAnswer(answer="")
    return ChatResponse(
        session_id=state.get("session_id", ""),
        answer=answer,
        trace=merged.get("trace", []),
        latency_ms=round((time.perf_counter() - started) * 1000, 1),
        trace_id=trace_id,
    )


def _graph_config(handler: Any | None) -> dict[str, Any] | None:
    """Build the LangGraph callback config when a Langfuse handler is available."""
    return {"callbacks": [handler]} if handler is not None else None


def _trace_output_from_response(response: ChatResponse) -> dict[str, Any]:
    """Sanitised trace output: answer text plus metadata, never full PII."""
    return {
        "session_id": response.session_id,
        "answer": response.answer.answer[:2000],
        "confidence": response.answer.confidence,
        "refused": response.answer.refused,
        "requires_human_review": response.answer.requires_human_review,
    }


def _cached_response(cached: dict[str, Any], state: GraphState) -> ChatResponse:
    """Rebuild a ChatResponse from a cache entry with fresh request metadata."""
    response = ChatResponse(**cached)
    response.session_id = state.get("session_id", "")
    response.latency_ms = 0.0
    response.trace_id = ""
    response.answer.metadata["cache_hit"] = True
    return response


async def _direct_fast_path(
    ctx: Any,
    state: GraphState,
    payload: ChatRequest,
    user: TokenPayload,
    *,
    usage_before: Optional[dict[str, int]] = None,
    by_model_before: Optional[dict[str, dict[str, int]]] = None,
    answer_cache: Optional[AnswerCache] = None,
    model_id: str = "",
) -> Optional[ChatResponse]:
    """Single-LLM shortcut for greetings/thanks/meta questions.

    Returns a ChatResponse without entering the LangGraph when the query is a
    deterministic direct shortcut. The existing graph nodes remain available for
    every other query.
    """
    if not is_direct_shortcut(state.get("query", "")):
        return None

    fast_state = {**state, "route": "direct"}
    started = time.perf_counter()
    result = await response_generator_node(fast_state, ctx)
    latency_ms = (time.perf_counter() - started) * 1000
    answer: FinalAnswer = result["final_answer"]
    trace = [*result.get("trace", []), "direct_fast_path: served"]

    # Persist the turn exactly like a normal graph run.
    received_at = datetime.now(timezone.utc)
    if ctx.memory is not None:
        try:
            await ctx.memory.append_turn(
                state.get("session_id", ""),
                state.get("user_id", "anonymous"),
                [
                    ChatMessage(role="user", content=state.get("original_query") or state.get("query", ""), created_at=received_at),
                    ChatMessage(role="assistant", content=answer.model_dump_json()),
                ],
            )
            from backend.memory.summarizer import maybe_summarize

            await maybe_summarize(
                ctx.memory,
                state.get("session_id", ""),
                llm=state.get("llm") or ctx.llm,
                user_id=state.get("user_id", "anonymous"),
            )
        except Exception:
            pass

    # Meter token usage and AI credits for DB-backed users.
    llm = state.get("llm") or getattr(ctx, "llm", None)
    if user.user_id and ctx.user_store is not None and usage_before is not None and llm is not None:
        await pricing.meter_request(
            ctx.user_store,
            user,
            llm,
            usage_before,
            by_model_before,
            settings=ctx.settings,
            query=payload.query,
            answer=answer.answer,
        )

    response = ChatResponse(
        session_id=state.get("session_id", ""),
        answer=answer,
        trace=trace,
        latency_ms=round(latency_ms, 1),
    )

    if answer_cache is not None and is_cacheable(response.model_dump(mode="json"), ctx.settings):
        cache_payload = response.model_dump(mode="json")
        cache_payload["trace"] = []
        await answer_cache.set(payload.query, model_id, cache_payload)

    return response


async def _direct_stream_events(
    response: ChatResponse,
    include_trace: bool = False,
) -> AsyncIterator[str]:
    """Synthetic SSE sequence for a direct fast-path answer."""
    update: dict[str, Any] = {"node": "direct_fast_path", "update": {}}
    if include_trace:
        update["update"] = {"trace": response.trace or []}
    yield f"data: {json.dumps({'type': 'update', **update}, ensure_ascii=False, default=str)}\n\n"
    async for _delta in _answer_deltas(response.answer.answer):
        yield f"data: {json.dumps({'type': 'delta', 'text': _delta}, ensure_ascii=False)}\n\n"
    yield f"data: {json.dumps({'type': 'final', 'response': response.model_dump(mode='json')}, ensure_ascii=False)}\n\n"


async def _meter(
    ctx: Any,
    user: TokenPayload,
    llm: Any,
    before: dict[str, int],
    *,
    query: str = "",
    answer: str = "",
    by_model_before: Optional[dict[str, dict[str, int]]] = None,
) -> None:
    """Record this request's token usage and AI credits (see pricing.meter_request)."""
    await pricing.meter_request(
        ctx.user_store,
        user,
        llm,
        before,
        by_model_before,
        settings=ctx.settings,
        query=query,
        answer=answer,
    )


def _enforce_word_limit(query: str, settings: Settings) -> None:
    """Reject over-long questions (word count), matching the UI input limit."""
    max_words = getattr(settings, "input_max_words", 0)
    if max_words and len(query.split()) > max_words:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Votre question dépasse la limite de {max_words} mots. "
                "Raccourcissez-la puis réessayez."
            ),
        )


class AttachmentOut(BaseModel):
    """Public view of one uploaded chat attachment."""

    id: str
    name: str
    kind: str
    size_bytes: int
    char_count: int
    created_at: str


@router.post("/chat/attachments", response_model=AttachmentOut, status_code=201)
async def upload_chat_attachment(
    request: Request,
    file: UploadFile = File(...),
    user: TokenPayload = Depends(require_user),
) -> AttachmentOut:
    """Upload one document/image/audio file for use in chat (pro/cabinet).

    The file content is extracted immediately (text, OCR, transcription) and
    stored short-lived; its id can then be passed as ``attachment_ids`` to the
    chat endpoints. Video files are never accepted.
    """
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    if not plans.attachments_allowed(user.tier or ""):
        raise HTTPException(
            status_code=403,
            detail="Les pièces jointes sont réservées aux offres Pro et Cabinet. "
            "Passez à une offre supérieure pour joindre des fichiers.",
        )
    ctx = get_ctx(request)
    settings: Settings = ctx.settings
    max_bytes = settings.chat_attachment_max_bytes
    too_large = f"Fichier trop volumineux (max {max_bytes // (1024 * 1024)} Mo)"
    content_length = request.headers.get("content-length")
    if (
        content_length
        and content_length.isdigit()
        and int(content_length) > max_bytes + 1024 * 256
    ):
        raise HTTPException(status_code=413, detail=too_large)

    if (file.content_type or "").startswith("video/"):
        raise HTTPException(
            status_code=415,
            detail="Les vidéos ne sont pas acceptées. "
            f"Formats acceptés : {accepted_types_label()}.",
        )
    original_name = file.filename or "fichier"
    extension = "." + original_name.rsplit(".", 1)[-1].lower() if "." in original_name else ""
    if not classify_extension(extension):
        raise HTTPException(
            status_code=415,
            detail=f"Format non pris en charge ({extension or 'inconnu'}). "
            f"Formats acceptés : {accepted_types_label()}. Les vidéos ne sont pas acceptées.",
        )

    from backend.core.upload_security import (
        UploadRejectedError,
        UploadScannerUnavailableError,
        UploadTooLargeError,
        read_capped,
        validate_upload,
    )

    try:
        content = await read_capped(file, max_bytes)
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    if not content:
        raise HTTPException(status_code=400, detail="Fichier vide.")
    try:
        await validate_upload(content, extension, settings)
    except UploadRejectedError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UploadScannerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        extraction = await extract_attachment(settings, original_name, content)
    except AttachmentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if ctx.user_store is None:
        raise HTTPException(status_code=503, detail="attachment store unavailable")
    row = await ctx.user_store.add_attachment(
        user.user_id,
        {
            "name": original_name[:500],
            "kind": extraction.kind,
            "mime": file.content_type or "",
            "size_bytes": len(content),
            "status": "ready",
            "text": extraction.text,
            "char_count": len(extraction.text),
        },
    )
    if row is None:
        raise HTTPException(status_code=503, detail="attachment store unavailable")
    # Best-effort expiry sweep piggybacked on each upload.
    try:
        await ctx.user_store.delete_expired_attachments(settings.chat_attachment_ttl_hours)
    except Exception:
        logger.warning("attachment TTL cleanup failed", exc_info=True)
    return AttachmentOut(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        size_bytes=row["size_bytes"],
        char_count=row["char_count"],
        created_at=row["created_at"],
    )


@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> ChatResponse:
    """Run the full agentic workflow for one user query."""
    from backend.workflows.graph import run_query

    ctx = get_ctx(request)
    graph = get_graph(request)
    settings: Settings = ctx.settings
    _enforce_word_limit(payload.query, settings)
    attachments = await _attachment_chunks(ctx, payload, user, settings)
    state = _make_state(payload, _state_user_id(payload, user), attachments)
    if not await _session_allowed(ctx, payload, state["user_id"]):
        raise HTTPException(status_code=403, detail="Session inaccessible.")
    await _attach_case_context(ctx, payload, user, state)
    await check_budget(ctx.user_store, user, settings)
    entry = resolve_model_entry(ctx, user, payload.model, query=payload.query)
    model_id = entry.id if entry is not None else ""
    llm = resolve_llm(ctx, user, payload.model, query=payload.query)
    state["llm"] = llm
    model_id = cache_identity(
        settings,
        model_id=model_id,
        language=payload.language,
        scenario_date=payload.scenario_date,
        user_id=_state_user_id(payload, user),
        tier=user.tier,
    )

    # Answer cache: an explicit session_id or linked case folder means contextual
    # input (case memory / user documents), which must never enter shared cache.
    answer_cache = AnswerCache(ctx.cache, ctx.embedder, settings)
    use_cache = not payload.session_id and not payload.folder_id
    if use_cache:
        cached = await answer_cache.get(payload.query, model_id)
        if cached is not None:
            metrics.chat_requests_total.inc()
            return _cached_response(cached, state)

    usage_before = dict(llm.usage_totals)
    by_model_before = pricing.snapshot_usage_by_model(llm)
    metrics.chat_requests_total.inc()
    if ctx.user_store is not None:
        await ctx.user_store.record_prompt(
            _prompt_user_id(user),
            payload.query,
            source="chat",
            session_id=payload.session_id or "",
        )
    with metrics.time_histogram(metrics.chat_latency_seconds):
        async with traced_chat_run(
            payload.query,
            user_id=_prompt_user_id(user),
            session_id=payload.session_id,
            feature="chat",
            settings=settings,
        ) as (trace_id, trace, handler):
            # Fast path for greetings/thanks/meta questions: one LLM call, no graph.
            fast_response = await _direct_fast_path(
                ctx,
                state,
                payload,
                user,
                usage_before=usage_before,
                by_model_before=by_model_before,
                answer_cache=answer_cache if use_cache else None,
                model_id=model_id,
            )
            if fast_response is not None:
                fast_response.trace_id = trace_id
                update_trace_output(trace, _trace_output_from_response(fast_response), settings=settings)
                if not has_role(user.role, Role.ADMIN):
                    fast_response.trace = []
                return fast_response

            run_task = asyncio.create_task(run_query(graph, ctx, state, config=_graph_config(handler)))
            await _register_run(state.get("session_id", ""), run_task, ctx, uuid.uuid4().hex)
            # Wall-clock time the question arrived: the persisted prompt is
            # stamped with it (see the timeout-marker path below).
            received_at = datetime.now(timezone.utc)
            keep_registered = False
            try:
                # shield: a client disconnect cancels this request coroutine
                # but must not kill the graph run (see CancelledError below).
                response = await asyncio.wait_for(
                    asyncio.shield(run_task), timeout=settings.chat_run_timeout_seconds
                )
            except asyncio.TimeoutError:
                run_task.cancel()  # the shield keeps it alive; enforce the cap
                if ctx.memory is not None:
                    try:
                        await ctx.memory.append_turn(
                            state.get("session_id", ""),
                            state.get("user_id", "anonymous"),
                            [
                                ChatMessage(role="user", content=payload.query, created_at=received_at),
                                ChatMessage(role="assistant", content=RUN_FAILURE_NOTE),
                            ],
                        )
                    except Exception:
                        pass  # memory persistence must never break the answer path
                raise HTTPException(status_code=504, detail="le traitement a dépassé le délai maximal")
            except asyncio.CancelledError:
                if _is_timed_out(run_task):
                    if ctx.memory is not None:
                        try:
                            await ctx.memory.append_turn(
                                state.get("session_id", ""),
                                state.get("user_id", "anonymous"),
                                [
                                    ChatMessage(role="user", content=payload.query, created_at=received_at),
                                    ChatMessage(role="assistant", content=RUN_FAILURE_NOTE),
                                ],
                            )
                        except Exception:
                            pass
                    raise HTTPException(status_code=504, detail="le traitement a dépassé le délai maximal")
                if run_task.cancelled():
                    # /chat/cancel (UI stop button) stopped the graph run.
                    raise HTTPException(status_code=409, detail="request cancelled by user")
                # Client disconnected mid-run: the shield kept the graph run
                # alive — detach a watcher so it finishes and persists the
                # turn; the client recovers the answer from the history.
                logger.info(
                    "POST /chat client disconnected; finishing the run silently",
                    extra={"session_id": state.get("session_id", "")},
                )
                keep_registered = True
                asyncio.ensure_future(_drain_run(state.get("session_id", ""), run_task, ctx, user.user_id))
                raise
            finally:
                if not keep_registered:
                    await _unregister_run(state.get("session_id", ""), run_task, ctx)
            response.trace_id = trace_id
            if use_cache and is_cacheable(response.model_dump(mode="json"), settings):
                # Never persist the internal trace in the shared answer cache:
                # it is admin-only (spec §48) and stale for a cached replay.
                cache_payload = response.model_dump(mode="json")
                cache_payload["trace"] = []
                await answer_cache.set(payload.query, model_id, cache_payload)
            update_trace_output(trace, _trace_output_from_response(response), settings=settings)
    await _meter(
        ctx, user, llm, usage_before, query=payload.query, answer=response.answer.answer,
        by_model_before=by_model_before,
    )
    if not has_role(user.role, Role.ADMIN):
        # Internal chain-of-thought is exposed to administrators only (spec §48).
        response.trace = []
    return response


# Terminal nodes per route: citation_verification ends the retrieval route,
# response_generator ends the direct/general routes, refusal ends blocked runs.
# Terminal nodes per route: citation_verification ends the retrieval route,
# refusal ends blocked runs, and response_generator ends the direct/general
# routes (the pump checks the route emitted by query_router for that one).
_TERMINAL_GRAPH_NODES = frozenset({"citation_verification", "response_generator", "refusal"})


async def _pump_events(
    graph: Any,
    state: GraphState,
    config: Optional[dict[str, Any]],
    queue: "asyncio.Queue[tuple[str, Any]]",
    session_id: str,
) -> None:
    """Forward graph stream events into a queue; cancelled via /chat/cancel.

    Cancelling this task raises CancelledError inside the LangGraph stream,
    which stops the workflow for real, then reports "cancelled" to the
    consumer so the SSE stream can close cleanly without persisting anything.
    Terminal node updates complete the run without waiting for iterator cleanup.
    """
    from backend.workflows.graph import stream_query

    events = stream_query(graph, state, config=config)
    route = ""
    try:
        async for event in events:
            await queue.put(("update", event))
            update = event.get("update")
            if isinstance(update, dict) and isinstance(update.get("route"), str):
                route = update["route"]
            node = event.get("node")
            # response_generator is terminal only on the direct/general/clarify
            # routes; on the retrieval route the verification nodes still follow.
            if node in _TERMINAL_GRAPH_NODES and (
                node != "response_generator" or route in {"direct", "general", "clarify"}
            ):
                break
        await queue.put(("done", None))
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if current is not None and _is_timed_out(current):
            await queue.put(("error", TimeoutError("Le traitement a dépassé le délai maximal.")))
        else:
            await queue.put(("cancelled", None))
    except Exception as exc:  # surfaced to the consumer as an error frame
        await queue.put(("error", exc))
    finally:
        try:
            await events.aclose()
        except Exception:
            pass
        _RUN_PROGRESS.pop(session_id, None)


async def _forward_stream_queue(
    stream_queue: "asyncio.Queue[Any]", put: Any, *, live: Optional[dict[str, bool]] = None
) -> None:
    """Drain per-run token events (state["stream_queue"]) into the consumer.

    Nodes push ("reasoning_delta" | "delta" | "delta_reset", fields) tuples via
    emit_stream_event; `put` is the async consumer (SSE queue or WS sender).
    `live` tracks whether answer deltas are currently authoritative (a
    delta_reset after a corrective rewrite disables live playback).
    """
    try:
        while True:
            item = await stream_queue.get()
            if item is None:  # sentinel: run finished
                return
            kind, fields = item
            if live is not None:
                if kind == "delta":
                    live["active"] = True
                elif kind == "delta_reset":
                    live["active"] = False
            await put(kind, fields)
    except asyncio.CancelledError:
        pass


class _NodeStartHandler(AsyncCallbackHandler):
    """LangChain async callback: pushes a queue event when a graph node STARTS.

    LangGraph "updates" stream mode only fires AFTER each node completes, so
    without this the UI cannot show which node is currently running (or stuck).
    """

    def __init__(
        self,
        queue: "asyncio.Queue[tuple[str, Any]]",
        session_id: str,
        ctx: Any,
        run_id: str,
    ):
        super().__init__()
        self._queue = queue
        self._session_id = session_id
        self._ctx = ctx
        self._run_id = run_id
        self._last_node: Optional[str] = None

    async def on_chain_start(
        self,
        serialized: dict[str, Any],
        inputs: dict[str, Any],
        *,
        metadata: Optional[dict[str, Any]] = None,
        **kwargs: Any,
    ) -> None:
        node = (metadata or {}).get("langgraph_node")
        if node and node != self._last_node:
            self._last_node = node
            await _set_run_node(self._session_id, self._run_id, node, self._ctx)
            self._queue.put_nowait(("node_start", node))


# Final-answer streaming: the VERIFIED answer text (post claim/citation
# verification) is emitted as `delta` frames just ahead
# of the authoritative `final` frame, so the UI types the answer out
# progressively. Chunking is adaptive: about ANSWER_DELTA_TARGET_FRAMES frames
# whatever the answer length, keeping playback around ~2 s.
ANSWER_DELTA_MIN_CHARS = 12
ANSWER_DELTA_TARGET_FRAMES = 80
ANSWER_DELTA_DELAY_SECONDS = 0.025


async def _answer_deltas(text: str) -> AsyncIterator[str]:
    """Yield `text` in word-boundary chunks for SSE/WS typewriter playback."""
    if not text:
        return
    size = max(ANSWER_DELTA_MIN_CHARS, (len(text) + ANSWER_DELTA_TARGET_FRAMES - 1) // ANSWER_DELTA_TARGET_FRAMES)
    pos = 0
    while pos < len(text):
        end = min(pos + size, len(text))
        if end < len(text):
            # Cut right after the last space inside the window so a word is
            # never split (hard cut only for pathologically long words).
            space = text.rfind(" ", pos + 1, end + 1)
            if space > pos:
                end = space + 1
        yield text[pos:end]
        pos = end
        await asyncio.sleep(ANSWER_DELTA_DELAY_SECONDS)


async def _stream_events(
    graph: Any,
    state: GraphState,
    payload: ChatRequest,
    user: TokenPayload,
    settings: Settings,
    memory: Any = None,
    user_store: Any = None,
    meter_user_id: Optional[str] = None,
    usage_before: Optional[dict[str, int]] = None,
    by_model_before: Optional[dict[str, dict[str, int]]] = None,
    answer_cache: Optional[AnswerCache] = None,
    model_id: str = "",
    include_trace: bool = False,
    ctx: Any = None,
) -> AsyncIterator[str]:
    """Yield SSE frames: one per node update, then the final ChatResponse.

    The Langfuse trace is managed inside the generator so it spans the full
    streaming lifecycle. Once the stream finishes successfully (a final
    answer was produced), the turn is persisted exactly like `run_query`
    does for the REST endpoint, token usage is metered, and the answer is
    cached when eligible; failed/aborted streams persist nothing.
    """
    if ctx is None:
        from types import SimpleNamespace
        from backend.core.cache import InMemoryCache

        ctx = SimpleNamespace(settings=settings, cache=InMemoryCache())

    from backend.workflows.graph import stream_query

    async with traced_chat_run(
        payload.query,
        user_id=_prompt_user_id(user),
        session_id=payload.session_id,
        feature="chat-stream",
        settings=settings,
    ) as (trace_id, trace, handler):
        started = time.perf_counter()
        # Wall-clock time the question arrived: the persisted prompt is stamped
        # with it, the answer gets its own completion time (the turn is written
        # only after the run ends — possibly minutes later, after a drain).
        turn_started_at = datetime.now(timezone.utc)
        merged: dict[str, Any] = {}
        metrics.chat_requests_total.inc()

        # Fast path for greetings/thanks/meta questions: one LLM call, no graph.
        fast_response = await _direct_fast_path(
            ctx,
            state,
            payload,
            user,
            usage_before=usage_before,
            by_model_before=by_model_before,
            answer_cache=answer_cache,
            model_id=model_id,
        )
        if fast_response is not None:
            fast_response.trace_id = trace_id
            metrics.chat_latency_seconds.observe((time.perf_counter() - started) / 1000.0)
            update_trace_output(trace, _trace_output_from_response(fast_response), settings=settings)
            if not include_trace:
                fast_response.trace = []
            async for frame in _direct_stream_events(fast_response, include_trace):
                yield frame
            return

        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        session_id = state.get("session_id", "")
        run_id = uuid.uuid4().hex
        callbacks: list[Any] = [_NodeStartHandler(queue, session_id, ctx, run_id)]
        if handler is not None:
            callbacks.insert(0, handler)
        config = {"callbacks": callbacks}
        # Live token streaming: nodes push reasoning/answer deltas into this
        # per-run queue; the forwarder re-queues them for the consumer loop so
        # they interleave with node updates in emission order.
        stream_queue: asyncio.Queue[Any] = asyncio.Queue()
        state["stream_queue"] = stream_queue
        live: dict[str, bool] = {"active": False}
        forwarder = asyncio.create_task(
            _forward_stream_queue(stream_queue, lambda k, f: queue.put((k, f)), live=live)
        )
        pump = asyncio.create_task(_pump_events(graph, state, config, queue, session_id))
        await _register_run(session_id, pump, ctx, run_id)
        logger.info("chat stream started", extra={"session_id": session_id, "query": payload.query[:80]})
        cancelled = False
        # Set when the client connection dropped mid-run: the generator then
        # finishes the run silently (see the drain loop below) instead of
        # aborting it, so the answer still lands in the session history.
        disconnected = False
        try:
            deadline = started + settings.chat_run_timeout_seconds
            try:
                while True:
                    try:
                        kind, value = await asyncio.wait_for(
                            queue.get(), timeout=settings.chat_heartbeat_seconds
                        )
                    except asyncio.TimeoutError:
                        # Heartbeat: keeps proxies (nginx, next dev) and browsers
                        # from killing the idle SSE connection during long nodes.
                        if time.perf_counter() > deadline:
                            pump.cancel()
                            logger.warning("chat stream timed out", extra={"session_id": session_id})
                            yield f"data: {json.dumps({'type': 'error', 'detail': 'Le traitement a dépassé le délai maximal. Réessayez ou simplifiez la question.'}, ensure_ascii=False)}\n\n"
                            return
                        yield ": hb\n\n"
                        continue
                    if kind == "update":
                        update = value.get("update")
                        if isinstance(update, dict):
                            _merge_update(merged, update)
                        frame = _strip_trace_frame(value, include_trace)
                        yield f"data: {json.dumps({'type': 'update', **frame}, ensure_ascii=False, default=str)}\n\n"
                    elif kind == "reasoning_delta":
                        yield f"data: {json.dumps({'type': 'reasoning_delta', **value}, ensure_ascii=False)}\n\n"
                    elif kind == "delta":
                        yield f"data: {json.dumps({'type': 'delta', 'text': value.get('text', '')}, ensure_ascii=False)}\n\n"
                    elif kind == "delta_reset":
                        yield f"data: {json.dumps({'type': 'delta_reset'}, ensure_ascii=False)}\n\n"
                    elif kind == "node_start":
                        yield f"data: {json.dumps({'type': 'node_start', 'node': value}, ensure_ascii=False)}\n\n"
                    elif kind == "done":
                        break
                    elif kind == "cancelled":
                        cancelled = True
                        logger.info("chat stream cancelled by user", extra={"session_id": session_id})
                        yield f"data: {json.dumps({'type': 'cancelled'}, ensure_ascii=False)}\n\n"
                        break
                    else:  # "error"
                        raise value
            except (asyncio.CancelledError, GeneratorExit):
                # Client disconnected mid-run (mobile screen lock, network
                # drop, proxy cut): the server cancels this generator. Do NOT
                # abort the graph run with it — drain it to completion below
                # so the turn is still persisted; the client recovers the
                # answer by polling the session history.
                disconnected = True
            if disconnected and not cancelled:
                logger.info(
                    "chat stream client disconnected; finishing the run silently",
                    extra={"session_id": session_id},
                )
                # Set when the drained run can no longer complete (timeout or
                # error): the client is polling the history for an answer that
                # will never exist — persist an honest failure marker instead,
                # so recovery resolves immediately instead of polling in vain.
                drain_failed = False
                while True:
                    if pump.done() and queue.empty():
                        break
                    remaining = deadline - time.perf_counter()
                    if remaining <= 0:
                        pump.cancel()
                        drain_failed = True
                        break
                    try:
                        kind, value = await asyncio.wait_for(queue.get(), timeout=remaining)
                    except asyncio.TimeoutError:
                        pump.cancel()
                        drain_failed = True
                        logger.warning("chat stream timed out", extra={"session_id": session_id})
                        break
                    if kind == "update":
                        update = value.get("update")
                        if isinstance(update, dict):
                            _merge_update(merged, update)
                    elif kind == "done":
                        break
                    elif kind == "cancelled":
                        cancelled = True
                        break
                    elif kind in ("node_start", "reasoning_delta", "delta", "delta_reset"):
                        pass  # client is gone; token frames have nowhere to go
                    else:  # "error"
                        drain_failed = True
                        logger.warning(
                            "chat stream run failed after client disconnect: %s",
                            value,
                            extra={"session_id": session_id},
                        )
                        break
                if drain_failed and not cancelled:
                    if memory is not None:
                        await _persist_turn_with_retry(
                            memory,
                            state.get("session_id", ""),
                            state.get("user_id", "anonymous"),
                            [
                                ChatMessage(role="user", content=payload.query, created_at=turn_started_at),
                                ChatMessage(role="assistant", content=RUN_FAILURE_NOTE),
                            ],
                        )
                    return
            if cancelled:
                return
            response = _final_response(merged, state, started, trace_id=trace_id)
            if not include_trace:
                response.trace = []
            metrics.chat_latency_seconds.observe(response.latency_ms / 1000.0)
            update_trace_output(trace, _trace_output_from_response(response), settings=settings)
            answer_persisted = False
            if memory is not None and merged.get("final_answer") is not None:
                try:
                    answer_persisted = await _persist_turn_with_retry(
                        memory,
                        state.get("session_id", ""),
                        state.get("user_id", "anonymous"),
                        [
                            ChatMessage(role="user", content=payload.query, created_at=turn_started_at),
                            # Full FinalAnswer JSON, same convention as run_query.
                            ChatMessage(role="assistant", content=response.answer.model_dump_json()),
                        ],
                    )
                    # Same long-term-memory hook as run_query (see graph.py).
                    from backend.memory.summarizer import maybe_summarize

                    await maybe_summarize(
                        memory,
                        state.get("session_id", ""),
                        llm=state.get("llm"),
                        user_id=state.get("user_id", "anonymous"),
                    )
                    from backend.memory.personal_facts import extract_and_store_user_facts

                    await extract_and_store_user_facts(
                        memory,
                        state.get("llm"),
                        state.get("user_id", "anonymous"),
                        payload.query,
                        state.get("session_id", ""),
                    )
                    if state.get("case_id") and state.get("user_id", "anonymous") != "anonymous" and ctx is not None:
                        from backend.legal_intel.case_memory import absorb_chat_turn_into_case_memory

                        await absorb_chat_turn_into_case_memory(ctx, state["user_id"], state["case_id"], payload.query)
                except Exception:
                    pass  # memory persistence must never break the stream
                if user_store is not None and meter_user_id and usage_before is not None:
                    llm = state.get("llm")
                    if llm is not None:
                        await pricing.meter_request(
                            user_store,
                            user,
                            llm,
                            usage_before,
                            by_model_before,
                            settings=settings,
                            query=payload.query,
                            answer=response.answer.answer,
                        )
                if answer_cache is not None and is_cacheable(response.model_dump(mode="json"), settings):
                    # Cache without the internal trace (admin-only, spec §48).
                    cache_payload = response.model_dump(mode="json")
                    cache_payload["trace"] = []
                    await answer_cache.set(payload.query, model_id, cache_payload)
            if disconnected:
                # The run completed and was persisted after the client left;
                # nothing more can be sent on the dead stream. The suspended
                # client (locked phone) recovers the answer from the session
                # history on resume — the push is what tells it to look.
                logger.info(
                    "chat stream done after client disconnect",
                    extra={"session_id": session_id, "latency_ms": response.latency_ms},
                )
                if answer_persisted:
                    await _push_answer_ready(ctx, user.user_id, session_id)
                return
            # Verified-answer playback for runs that did NOT stream live
            # tokens (fallbacks, non-streaming path); when the answer already
            # streamed token-by-token, only the authoritative `final` remains.
            if not live["active"]:
                async for _delta in _answer_deltas(response.answer.answer):
                    yield f"data: {json.dumps({'type': 'delta', 'text': _delta}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'final', 'response': response.model_dump(mode='json')}, ensure_ascii=False)}\n\n"
            logger.info(
                "chat stream done",
                extra={"session_id": session_id, "latency_ms": response.latency_ms},
            )
        except Exception as exc:  # surface failures to the client instead of hanging
            logger.exception("chat stream failed", extra={"session_id": session_id})
            metrics.errors_total.labels(kind="chat_stream").inc()
            if not disconnected:
                yield f"data: {json.dumps({'type': 'error', 'detail': str(exc)}, ensure_ascii=False)}\n\n"
        finally:
            stream_queue.put_nowait(None)  # release the forwarder
            forwarder.cancel()
            await _unregister_run(session_id, pump, ctx)
            _RUN_PROGRESS.pop(session_id, None)
            if not pump.done():
                pump.cancel()


async def _cached_stream_events(response: ChatResponse, include_trace: bool) -> AsyncIterator[str]:
    """Synthetic SSE sequence for an answer-cache hit (update + deltas + final)."""
    update: dict[str, Any] = {"node": "answer_cache", "update": {}}
    if include_trace:
        update["update"] = {"trace": ["answer_cache: hit"]}
    yield f"data: {json.dumps({'type': 'update', **update}, ensure_ascii=False)}\n\n"
    async for _delta in _answer_deltas(response.answer.answer):
        yield f"data: {json.dumps({'type': 'delta', 'text': _delta}, ensure_ascii=False)}\n\n"
    yield f"data: {json.dumps({'type': 'final', 'response': response.model_dump(mode='json')}, ensure_ascii=False)}\n\n"


@router.get("/chat/stream")
async def chat_stream(
    request: Request,
    query: str = Query(..., min_length=1),
    session_id: Optional[str] = Query(None),
    language: Optional[str] = Query(None),
    model: Optional[str] = Query(None),
    scenario_date: Optional[date] = Query(None),
    attachments: Optional[str] = Query(None),
    folder_id: Optional[str] = Query(None),
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> StreamingResponse:
    """SSE: per-node updates followed by a final event with the ChatResponse."""
    payload = ChatRequest(
        query=query,
        session_id=session_id,
        language=language,
        model=model,
        scenario_date=scenario_date,
        attachment_ids=[a for a in (attachments or "").split(",") if a],
        folder_id=folder_id,
    )
    ctx = get_ctx(request)
    settings = ctx.settings
    chunks = await _attachment_chunks(ctx, payload, user, settings)
    state = _make_state(payload, _state_user_id(payload, user), chunks)
    if not await _session_allowed(ctx, payload, state["user_id"]):
        raise HTTPException(status_code=403, detail="Session inaccessible.")
    await _attach_case_context(ctx, payload, user, state)
    _enforce_word_limit(query, settings)
    await check_budget(ctx.user_store, user, settings)
    entry = resolve_model_entry(ctx, user, model, query=query)
    model_id = entry.id if entry is not None else ""
    llm = resolve_llm(ctx, user, model, query=query)
    state["llm"] = llm
    model_id = cache_identity(
        settings,
        model_id=model_id,
        language=payload.language,
        scenario_date=payload.scenario_date,
        user_id=_state_user_id(payload, user),
        tier=user.tier,
    )

    # Same cache rule as POST /chat: explicit session_id => mid-conversation,
    # bypass. A hit is replayed as a synthetic update+final event sequence.
    answer_cache = AnswerCache(ctx.cache, ctx.embedder, settings)
    use_cache = not session_id and not payload.folder_id
    include_trace = has_role(user.role, Role.ADMIN)
    if use_cache:
        cached = await answer_cache.get(query, model_id)
        if cached is not None:
            return StreamingResponse(
                _cached_stream_events(_cached_response(cached, state), include_trace),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

    usage_before = dict(llm.usage_totals)
    by_model_before = pricing.snapshot_usage_by_model(llm)
    if ctx.user_store is not None:
        asyncio.create_task(
            ctx.user_store.record_prompt(
                _prompt_user_id(user),
                query,
                source="chat_stream",
                session_id=session_id or "",
            )
        )
    return StreamingResponse(
        _stream_events(
            get_graph(request),
            state,
            payload,
            user,
            settings,
            memory=ctx.memory,
            user_store=ctx.user_store,
            meter_user_id=user.user_id,
            usage_before=usage_before,
            by_model_before=by_model_before,
            answer_cache=answer_cache if use_cache else None,
            model_id=model_id,
            include_trace=include_trace,
            ctx=ctx,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _ws_rate_allow(ctx: Any, settings: Settings, user: TokenPayload, ws: WebSocket) -> bool:
    """Fixed-window rate limit for WS chat (the HTTP middleware never sees WS).

    Keyed by user id when authenticated, by client IP otherwise. Uses the
    shared Redis window when available so the limit holds across workers;
    without Redis (dev) the limit is per-process and permissive by design.
    """
    if user.sub != "anonymous":
        identity = f"ws:user:{user.user_id or user.sub}"
    else:
        host = ws.client.host if ws.client else "unknown"
        identity = f"ws:ip:{host}"
    cache = getattr(ctx, "cache", None)
    from backend.core.cache import RedisCache

    if isinstance(cache, RedisCache):
        from backend.api.middleware import _allow_shared_window

        allowed, _ = await _allow_shared_window(
            cache, identity, settings.ws_rate_limit_per_minute, 60
        )
        return allowed
    return True


@router.websocket("/ws/chat")
async def ws_chat(ws: WebSocket) -> None:
    """WebSocket: receive one ChatRequest JSON, stream node updates, then the
    final ChatResponse, then close.

    Auth: the access token rides in the first message's ``token`` field
    (preferred — keeps credentials out of access logs) or the legacy
    ``?token=`` query param (deprecated, dropped once the mobile apps
    migrate). Outside development a valid token is REQUIRED: anonymous
    callers are rejected before any LLM work, and authenticated callers pass
    the same budget and rate-limit checks as the HTTP chat endpoints.
    """
    await ws.accept()
    try:
        ctx = get_ctx(ws)  # type: ignore[arg-type]
        settings: Settings = ctx.settings
        strict_auth = settings.env != "development"

        # First frame doubles as the auth envelope: ``{"token": ..., ...ChatRequest}``.
        try:
            data = await asyncio.wait_for(
                ws.receive_json(), timeout=settings.ws_auth_timeout_seconds
            )
        except (asyncio.TimeoutError, WebSocketDisconnect):
            await ws.close(code=4401)
            return
        if not isinstance(data, dict):
            await ws.send_json({"type": "error", "detail": "invalid payload"})
            await ws.close(code=4400)
            return
        token = ws.query_params.get("token")  # deprecated: credential in the URL/logs
        inline_token = data.pop("token", None)
        if isinstance(inline_token, str) and inline_token.strip():
            token = inline_token.strip()

        token_payload: Optional[TokenPayload] = None
        if token:
            try:
                from backend.security.jwt import decode_access_token

                decoded = decode_access_token(token, settings)
                if decoded.sub != "anonymous":
                    token_payload = decoded
            except Exception:
                token_payload = None
        if token_payload is None and strict_auth:
            await ws.close(code=4401)
            return

        # The decoded payload IS the user: DB ``user_id`` claim included, so
        # budget checks, attachments and history key exactly like the HTTP
        # endpoints (the old code keyed WS history by the email ``sub``).
        ws_user = token_payload or TokenPayload(
            sub="anonymous", role=Role.USER, exp=0, tier="gratuit"
        )
        include_trace = has_role(ws_user.role, Role.ADMIN)

        if not await _ws_rate_allow(ctx, settings, ws_user, ws):
            await ws.send_json({"type": "error", "detail": "rate limit exceeded"})
            await ws.close(code=4429)
            return

        try:
            payload = ChatRequest(**data)
        except ValidationError as exc:
            await ws.send_json({"type": "error", "detail": exc.errors()})
            await ws.close(code=4400)
            return
        try:
            _enforce_word_limit(payload.query, settings)
        except HTTPException as exc:
            await ws.send_json({"type": "error", "detail": exc.detail})
            await ws.close(code=4400)
            return
        try:
            await check_budget(ctx.user_store, ws_user, settings)
        except QuotaExceededError as exc:
            await ws.send_json({"type": "error", "detail": str(exc)})
            await ws.close(code=4429)
            return
        # Anonymous dev chats keep their ephemeral client-supplied id.
        user_sub = _state_user_id(payload, ws_user)
        if not await _session_allowed(ctx, payload, user_sub):
            await ws.send_json({"type": "error", "detail": "Session inaccessible."})
            await ws.close(code=4403)
            return

        if ctx.user_store is not None:
            asyncio.create_task(
                ctx.user_store.record_prompt(
                    _prompt_user_id(ws_user),
                    payload.query,
                    source="ws_chat",
                    session_id=payload.session_id or "",
                )
            )

        state = _make_state(
            payload, user_sub, await _attachment_chunks(ctx, payload, ws_user, settings)
        )
        try:
            await _attach_case_context(ctx, payload, ws_user, state)
        except HTTPException as exc:
            await ws.send_json({"type": "error", "detail": str(exc.detail)})
            await ws.close(code=4404 if exc.status_code == 404 else 4403)
            return

        from backend.workflows.graph import stream_query

        async with traced_chat_run(
            payload.query,
            user_id=user_sub,
            session_id=payload.session_id,
            feature="chat-ws",
            settings=settings,
        ) as (trace_id, trace, handler):
            started = time.perf_counter()
            merged: dict[str, Any] = {}
            config = _graph_config(handler)

            metrics.chat_requests_total.inc()

            # Fast path for greetings/thanks/meta questions: one LLM call, no graph.
            fast_response = await _direct_fast_path(
                ctx,
                state,
                payload,
                ws_user,
                usage_before=None,
                answer_cache=None,
                model_id="",
            )
            if fast_response is not None:
                fast_response.trace_id = trace_id
                update_trace_output(trace, _trace_output_from_response(fast_response), settings=settings)
                if not include_trace:
                    fast_response.trace = []
                await ws.send_json({"type": "update", "node": "direct_fast_path", "update": {}})
                async for _delta in _answer_deltas(fast_response.answer.answer):
                    await ws.send_json({"type": "delta", "text": _delta})
                await ws.send_json({"type": "final", "response": fast_response.model_dump(mode="json")})
                await ws.close()
                return

            try:
                # Same live token streaming as the SSE path.
                stream_queue: asyncio.Queue[Any] = asyncio.Queue()
                state["stream_queue"] = stream_queue
                live: dict[str, bool] = {"active": False}

                async def _ws_put(kind: str, fields: dict[str, Any]) -> None:
                    await ws.send_json({"type": kind, **fields})

                forwarder = asyncio.create_task(_forward_stream_queue(stream_queue, _ws_put, live=live))
                try:
                    async for event in stream_query(get_graph(ws), state, config=config):  # type: ignore[arg-type]
                        update = event.get("update")
                        if isinstance(update, dict):
                            _merge_update(merged, update)
                        await ws.send_json({"type": "update", **_strip_trace_frame(event, include_trace)})
                finally:
                    stream_queue.put_nowait(None)
                    forwarder.cancel()
                response = _final_response(merged, state, started, trace_id=trace_id)
                if not include_trace:
                    response.trace = []
                update_trace_output(trace, _trace_output_from_response(response), settings=settings)
                # Verified-answer playback only when nothing streamed live.
                if not live["active"]:
                    async for _delta in _answer_deltas(response.answer.answer):
                        await ws.send_json({"type": "delta", "text": _delta})
                await ws.send_json(
                    {"type": "final", "response": response.model_dump(mode="json")}
                )
                await ws.close()
            except WebSocketDisconnect:
                pass
            except Exception as exc:
                logger.exception("ws chat failed")
                metrics.errors_total.labels(kind="ws_chat").inc()
                try:
                    await ws.send_json({"type": "error", "detail": str(exc)})
                    await ws.close(code=1011)
                except Exception:
                    pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.exception("ws chat failed")
        try:
            await ws.send_json({"type": "error", "detail": str(exc)})
            await ws.close(code=1011)
        except Exception:
            pass


@router.post("/chat/feedback", status_code=202)
async def chat_feedback(
    payload: FeedbackPayload,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> dict[str, str]:
    """Record explicit user feedback (thumbs up/down) as a Langfuse score.

    Requires the ``trace_id`` returned by any of the chat endpoints. The score
    name is ``user-thumbs`` so it can be aggregated consistently across the app.
    """
    settings = get_ctx(request).settings
    value = 1 if payload.score == "thumbs-up" else 0
    if isinstance(payload.score, int):
        value = max(0, min(1, payload.score))
    create_feedback_score(
        payload.trace_id,
        "user-thumbs",
        value,
        comment=payload.comment,
        data_type="BOOLEAN",
        settings=settings,
    )
    return {"status": "recorded"}


# ---------------------------------------------------------------------------
# Chat history (per-user, Bearer required)
# ---------------------------------------------------------------------------


@router.get("/chat/sessions")
async def list_chat_sessions(
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """List the caller's chat sessions, most recently updated first.

    Scoping is by user_id — with today's 1:1 personal workspaces that *is*
    workspace isolation. Anonymous callers get a 401.
    """
    ctx = get_ctx(request)
    if ctx.memory is None:
        return {"sessions": []}
    sessions = await ctx.memory.list_sessions(user.user_id or user.sub)
    return {"sessions": sessions}


@router.get("/chat/sessions/{session_id}")
async def get_chat_session(
    session_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> dict[str, Any]:
    """Return one session's messages, oldest first.

    Assistant turns carry `answer`: the parsed FinalAnswer dict when the
    stored content is its JSON serialization, else null. Unknown sessions
    and sessions owned by another user both return 404 (no existence leak).
    """
    ctx = get_ctx(request)
    messages = (
        []
        if ctx.memory is None
        else await ctx.memory.get_session_messages(user.user_id or user.sub, session_id)
    )
    if not messages:
        raise HTTPException(status_code=404, detail="Session introuvable.")
    return {
        "session_id": session_id,
        "messages": [
            {
                # Simple per-session index (0, 1, 2, …) so clients can match a
                # prompt to its final answer without comparing text.
                "index": index,
                "role": m.role,
                "content": m.content,
                "answer": parse_answer_json(m.content) if m.role == "assistant" else None,
                "created_at": m.created_at.isoformat(),
            }
            for index, m in enumerate(messages)
        ],
    }


@router.delete("/chat/sessions/{session_id}", status_code=204, response_class=Response)
async def delete_chat_session(
    session_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> Response:
    """Delete one of the caller's chat sessions (all its messages).

    Owner-scoped like the read endpoints: deleting another user's session
    yields 404 (no existence leak). 204 with an empty body on success.
    """
    ctx = get_ctx(request)
    deleted = (
        0
        if ctx.memory is None
        else await ctx.memory.delete_session(user.user_id or user.sub, session_id)
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="Session introuvable.")
    return Response(status_code=204)
