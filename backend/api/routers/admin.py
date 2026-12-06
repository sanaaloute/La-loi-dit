"""Admin router: operational introspection endpoints (spec §49).

All endpoints require the ADMIN role. The read-only introspection endpoints
(audit log, ingestion status, evaluation report, retrieval analytics) are
offline: the audit log is the in-memory ring buffer filled by the middleware,
the ingestion status comes from ``versions.json`` and
``ingestion_results.json``, evaluation results from the JSON report written
by the offline evaluation runner, and retrieval analytics are aggregated from
the same audit log (Prometheus /metrics stays the cross-process source of
truth).

The dashboard endpoints add user/usage administration, provider
introspection (keys always masked) and legal-docs document management
(folders, metadata suggestion, upload, delete) on top of the same ctx.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel

from backend.api.deps import get_ctx
from backend.api.routers.mobile import (
    MobileReleaseOut,
    read_mobile_release,
    write_mobile_release,
)
from backend.core import catalog
from backend.core.models import (
    AuditLogEntry,
    AuditLogResponse,
    AuthorityLevel,
    DocumentIngestResult,
    DocumentType,
    EndpointStats,
    EvaluationLatestResponse,
    IngestionDocumentStatus,
    IngestionStatusResponse,
    RetrievalAnalyticsResponse,
    Role,
    UserPromptRecord,
    UserPromptsResponse,
    UserRequestStats,
)
from backend.security.jwt import TokenPayload
from backend.security.rbac import require_role
from backend.security.sessions import revoke_all_sessions

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)

_EVAL_REPORT = Path("eval") / "eval_report.json"


def _audit_entries(request: Request) -> list[dict[str, Any]]:
    buf = getattr(request.app.state, "audit_log", None)
    return list(buf) if buf is not None else []


@router.get("/audit-log", response_model=AuditLogResponse)
async def audit_log(
    request: Request,
    limit: int = Query(100, ge=1, le=1000),
) -> AuditLogResponse:
    """Return the most recent audit entries (newest first)."""
    buf = getattr(request.app.state, "audit_log", None)
    entries = list(buf) if buf is not None else []
    cap = int(getattr(buf, "maxlen", 0) or 0)
    recent = [AuditLogEntry(**e) for e in reversed(entries[-limit:])]
    return AuditLogResponse(entries=recent, count=len(recent), cap=cap)


@router.get("/ingestion/status", response_model=IngestionStatusResponse)
async def ingestion_status(request: Request) -> IngestionStatusResponse:
    """Per-document version/hash/article counts from the version store.

    Each row also carries the REAL chunk count from the vector store and the
    latest ingestion outcome (``last_status``/``last_error`` from
    ``ingestion_results.json``), so a document whose last ingest failed — or
    whose chunks were dropped before a failed re-chunk — is not displayed
    with stale, healthy-looking numbers.
    ``failed_documents`` is the same records list filtered to failures.
    """
    from backend.ingestion.pipeline import load_document_titles, load_ingestion_results
    from backend.ingestion.versioning import VersionStore

    ctx = get_ctx(request)
    store = VersionStore(ctx.settings.data_dir)
    state = store._load()
    results = load_ingestion_results(ctx.settings.data_dir)

    # Reverse lookup: document_id (sha256 of filename) -> human-readable title.
    # This covers documents that exist in the version store but whose
    # ingestion_results.json record was lost or never written.
    import hashlib

    id_to_title = {
        hashlib.sha256(fn.encode("utf-8")).hexdigest()[:16]: title
        for fn, title in load_document_titles().items()
    }

    async def _real_chunk_count(document_id: str) -> Optional[int]:
        if ctx.vector_store is None:
            return None
        try:
            return await ctx.vector_store.count_by_document_id(document_id)
        except Exception:
            return None  # a store outage must not break the status page

    documents: list[IngestionDocumentStatus] = []
    for document_id, entry in sorted(state.items()):
        latest = results.get(document_id) or {}
        display_name = str(latest.get("document_name", "") or "")
        if not display_name:
            display_name = id_to_title.get(document_id, "")
        documents.append(
            IngestionDocumentStatus(
                document_id=document_id,
                document_name=display_name,
                version=int(entry.get("version", 1)),
                content_hash=str(entry.get("hash", "")),
                article_count=len(entry.get("articles") or {}),
                chunk_count=await _real_chunk_count(document_id),
                last_status=str(latest.get("status", "")),
                last_error=str(latest.get("error", "") or latest.get("detail", "") or ""),
            )
        )
    failed = sorted(
        (
            record
            for record in results.values()
            if record.get("status") == "failed"
        ),
        key=lambda record: str(record.get("document_id", "")),
    )
    updated_at = None
    try:
        mtime = (Path(ctx.settings.data_dir) / "versions.json").stat().st_mtime
        updated_at = datetime.fromtimestamp(mtime, tz=timezone.utc)
    except OSError:
        pass
    return IngestionStatusResponse(
        documents=documents,
        total_documents=len(documents),
        store_updated_at=updated_at,
        failed_documents=failed,
    )


@router.get("/evaluation/latest", response_model=EvaluationLatestResponse)
async def evaluation_latest(request: Request) -> EvaluationLatestResponse:
    """Return the latest offline evaluation report (404 when none exists)."""
    ctx = get_ctx(request)
    path = Path(ctx.settings.data_dir) / _EVAL_REPORT
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise HTTPException(status_code=404, detail="no evaluation report found") from None
    except ValueError:
        raise HTTPException(status_code=500, detail=f"corrupt evaluation report: {path}") from None
    if not isinstance(report, dict):
        raise HTTPException(status_code=500, detail=f"corrupt evaluation report: {path}")
    return EvaluationLatestResponse(
        path=str(path),
        generated_at=report.get("generated_at"),
        dataset=report.get("dataset"),
        total_cases=report.get("total_cases"),
        pass_rate=report.get("pass_rate"),
        report=report,
    )


@router.get("/retrieval/analytics", response_model=RetrievalAnalyticsResponse)
async def retrieval_analytics(request: Request) -> RetrievalAnalyticsResponse:
    """Aggregate request counters from the in-memory audit log.

    Honest subset of "retrieval analytics": per-path request/error counts
    and average latency, plus per-user-subject counts. Role-level and
    cross-process numbers are not available from this source (see `note`).
    """
    entries = _audit_entries(request)
    paths: dict[str, dict[str, float]] = {}
    users: dict[str, int] = {}
    for e in entries:
        stat = paths.setdefault(e["path"], {"requests": 0, "errors": 0, "latency": 0.0})
        stat["requests"] += 1
        stat["errors"] += 1 if int(e["status"]) >= 500 else 0
        stat["latency"] += float(e["latency_ms"])
        users[e["user"]] = users.get(e["user"], 0) + 1
    by_path = [
        EndpointStats(
            path=path,
            requests=int(s["requests"]),
            errors=int(s["errors"]),
            avg_latency_ms=round(s["latency"] / s["requests"], 1),
        )
        for path, s in sorted(paths.items(), key=lambda kv: -kv[1]["requests"])
    ]
    display_names = await _user_display_map(request)
    by_user = [
        UserRequestStats(user=display_names.get(user, user), requests=count)
        for user, count in sorted(users.items(), key=lambda kv: -kv[1])
    ]
    return RetrievalAnalyticsResponse(
        total_requests=len(entries),
        by_path=by_path,
        by_user=by_user,
    )


@router.get("/prompts", response_model=UserPromptsResponse)
async def list_prompts(
    request: Request,
    q: str = Query("", description="Substring search on prompt text or email"),
    source: Optional[str] = Query(None, description="Filter by source: search, chat, chat_stream, ws_chat"),
    user_id: Optional[str] = Query(None, description="Filter by user id"),
    from_date: Optional[str] = Query(None, alias="from", description="ISO date lower bound (YYYY-MM-DD)"),
    to_date: Optional[str] = Query(None, alias="to", description="ISO date upper bound (YYYY-MM-DD)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> UserPromptsResponse:
    """Paginated audit trail of user prompts (search + chat). Admin only."""
    ctx = get_ctx(request)
    store = getattr(ctx, "user_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")
    data = await store.list_prompts(
        q=q,
        source=source,
        user_id=user_id,
        from_date=from_date,
        to_date=to_date,
        page=page,
        page_size=page_size,
    )
    data["prompts"] = [p.model_dump(mode="json") for p in data["prompts"]]
    return UserPromptsResponse(**data)


async def _user_display_map(request: Request) -> dict[str, str]:
    """Map audit-log subjects (token sub: email/phone/user id) to display names.

    Resolution order per account: name, then email, then phone. Subjects with
    no matching account ("anonymous", dev-store usernames) are left as-is —
    there is no identity to show for them.
    """
    ctx = get_ctx(request)
    user_store = getattr(ctx, "user_store", None)
    if user_store is None:
        return {}
    try:
        records = await user_store.list_users()
    except Exception:
        return {}
    mapping: dict[str, str] = {}
    for record in records:
        display = record.name or record.email or record.phone
        if not display:
            continue
        for key in (record.id, record.email, record.phone):
            if key:
                mapping.setdefault(key, display)
    return mapping


# ---------------------------------------------------------------------------
# Dashboard: users, usage, global daily budget, providers
# ---------------------------------------------------------------------------


class AdminUserEntry(BaseModel):
    """One account row for the admin users table."""

    id: str
    email: str
    name: str = ""
    role: str = ""
    tier: str = ""
    is_active: bool = True
    created_at: str = ""
    today_tokens_in: int = 0
    today_tokens_out: int = 0
    today_requests: int = 0


class AdminUsersResponse(BaseModel):
    users: list[AdminUserEntry]


class AdminUserPatch(BaseModel):
    """Editable account fields; legacy subscription tiers are not managed."""

    role: Optional[str] = None


class AdminUsageRow(BaseModel):
    user_id: str
    email: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    requests: int = 0


class AdminUsageResponse(BaseModel):
    per_user: list[AdminUsageRow]
    totals: dict[str, int]


class ProviderModelInfo(BaseModel):
    """One catalog model offered by a provider."""

    id: str
    label: str = ""
    tier_required: str = ""  # lowest tier unlocking it


class ProviderInfo(BaseModel):
    """One configured/configurable provider; keys are ALWAYS masked."""

    provider: str
    configured: bool
    api_base: str = ""
    key_suffix: Optional[str] = None  # "…" + last 4 chars, never the full key
    model: str = ""
    models: list[ProviderModelInfo] = []


class ProvidersResponse(BaseModel):
    providers: list[ProviderInfo]
    defaults: dict[str, str]  # tier -> default catalog model id
    infra: dict[str, Any]  # ctx.infra_status (same source as /ready)


def _user_store(request: Request) -> Any:
    store = getattr(get_ctx(request), "user_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="user store unavailable")
    return store


async def _user_entry(store: Any, record: Any) -> AdminUserEntry:
    today = await store.get_today_usage(record.id)
    return AdminUserEntry(
        id=record.id,
        email=record.email,
        name=record.name,
        role=record.role.value if isinstance(record.role, Role) else str(record.role),
        tier=record.tier,
        is_active=record.is_active,
        created_at=record.created_at,
        today_tokens_in=int(today.get("tokens_in", 0)),
        today_tokens_out=int(today.get("tokens_out", 0)),
        today_requests=int(today.get("requests", 0)),
    )


@router.get("/users", response_model=AdminUsersResponse)
async def list_users(request: Request) -> AdminUsersResponse:
    """All accounts with today's token consumption (newest first)."""
    store = _user_store(request)
    records = await store.list_users()
    return AdminUsersResponse(users=[await _user_entry(store, r) for r in records])


@router.patch("/users/{user_id}", response_model=AdminUserEntry)
async def patch_user(
    user_id: str,
    payload: AdminUserPatch,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.ADMIN)),
) -> AdminUserEntry:
    """Update a user's role, with self-lockout and single-admin protection."""
    if payload.role is None:
        raise HTTPException(status_code=400, detail="nothing to update: provide role")
    try:
        Role(payload.role)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"unknown role: {payload.role}") from None
    if user_id in {user.user_id, user.sub}:
        raise HTTPException(status_code=400, detail="an admin cannot change their own role")

    store = _user_store(request)
    record = await store.get_by_id(user_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown user: {user_id}")

    # Enforce exactly one admin account.
    if payload.role == Role.ADMIN.value and record.role != Role.ADMIN:
        if await store.has_admin():
            raise HTTPException(status_code=400, detail="an admin account already exists")

    if not await store.set_role(user_id, payload.role):
        raise HTTPException(status_code=400, detail=f"unknown role: {payload.role}")
    updated = await store.get_by_id(user_id)
    return await _user_entry(store, updated)


async def _lifecycle_target(store: Any, user_id: str, user: TokenPayload) -> Any:
    if user_id in {user.user_id, user.sub}:
        raise HTTPException(status_code=400, detail="an admin cannot suspend or delete themselves")
    record = await store.get_by_id(user_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown user: {user_id}")
    if record.role == Role.ADMIN and await store.count_admins() <= 1:
        raise HTTPException(status_code=400, detail="the last active admin cannot be suspended or deleted")
    return record


@router.post("/users/{user_id}/suspend", response_model=AdminUserEntry)
async def suspend_user(
    user_id: str,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.ADMIN)),
) -> AdminUserEntry:
    store = _user_store(request)
    record = await _lifecycle_target(store, user_id, user)
    if not await store.set_active(record.id, False):
        raise HTTPException(status_code=500, detail="account suspension failed")
    await revoke_all_sessions(record.id, getattr(get_ctx(request), "cache", None))
    updated = await store.get_by_id(record.id)
    return await _user_entry(store, updated)


@router.post("/users/{user_id}/reactivate", response_model=AdminUserEntry)
async def reactivate_user(
    user_id: str,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.ADMIN)),
) -> AdminUserEntry:
    store = _user_store(request)
    record = await store.get_by_id(user_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown user: {user_id}")
    if not await store.set_active(record.id, True):
        raise HTTPException(status_code=500, detail="account reactivation failed")
    updated = await store.get_by_id(record.id)
    return await _user_entry(store, updated)


@router.delete("/users/{user_id}", status_code=204, response_class=Response)
async def delete_user(
    user_id: str,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.ADMIN)),
) -> Response:
    store = _user_store(request)
    record = await _lifecycle_target(store, user_id, user)
    if not await store.delete_user(record.id):
        raise HTTPException(status_code=500, detail="account deletion failed")
    ctx = get_ctx(request)
    await revoke_all_sessions(record.id, getattr(ctx, "cache", None))
    memory = getattr(ctx, "memory", None)
    if memory is not None:
        try:
            for entry in await memory.list_sessions(record.id):
                await memory.delete_session(record.id, entry["session_id"])
            memories = await memory.list_memories(record.id)
            await memory.delete_memories([m.id for m in memories])
        except Exception:
            logger.warning("memory purge failed for deleted account", extra={"user_id": record.id})
    return Response(status_code=204)


@router.get("/usage", response_model=AdminUsageResponse)
async def usage_overview(
    request: Request,
    days: int = Query(30, ge=1, le=365),
) -> AdminUsageResponse:
    """Per-user token consumption aggregated over the trailing window."""
    store = _user_store(request)
    rows = await store.list_usage(days=days)
    per_user: dict[str, AdminUsageRow] = {}
    for row in rows:
        entry = per_user.setdefault(
            row["user_id"], AdminUsageRow(user_id=row["user_id"], email=row["email"])
        )
        entry.tokens_in += row["tokens_in"]
        entry.tokens_out += row["tokens_out"]
        entry.requests += row["requests"]
    users = sorted(per_user.values(), key=lambda r: -(r.tokens_in + r.tokens_out))
    totals = {
        "tokens_in": sum(r.tokens_in for r in users),
        "tokens_out": sum(r.tokens_out for r in users),
        "requests": sum(r.requests for r in users),
    }
    return AdminUsageResponse(per_user=users, totals=totals)


@router.get("/providers", response_model=ProvidersResponse)
async def providers_overview(request: Request) -> ProvidersResponse:
    """Provider configuration status; API keys are NEVER exposed in full."""
    from backend.core.llm import default_llm_api_base

    ctx = get_ctx(request)
    settings = ctx.settings

    # Catalog models grouped per provider (first tier unlocking each model).
    models_by_provider: dict[str, list[ProviderModelInfo]] = {}
    seen: set[str] = set()
    for tier in catalog.TIER_ORDER:
        for entry in catalog.get_tier(tier, settings=settings).get("models", []):
            if entry["id"] in seen:
                continue
            seen.add(entry["id"])
            models_by_provider.setdefault(entry.get("provider", ""), []).append(
                ProviderModelInfo(
                    id=entry["id"],
                    label=entry.get("label", ""),
                    tier_required=tier,
                )
            )

    providers: list[ProviderInfo] = []
    afrikia_key = settings.llm_api_key or settings.afrikia_api_key
    for provider in catalog._ALL_PROVIDERS:
        providers.append(
            ProviderInfo(
                provider=provider,
                configured=True,
                api_base=settings.llm_api_base or default_llm_api_base(),
                key_suffix=afrikia_key[-4:] if afrikia_key else None,
                models=models_by_provider.get(provider, []),
            )
        )
    # Active embedding configuration as a separate entry. Local keyless
    # endpoints are valid configuration and must not appear unconfigured.
    providers.append(
        ProviderInfo(
            provider="embedding",
            configured=bool(settings.embedding_model),
            api_base=settings.embedding_api_base or settings.llm_api_base,
            model=settings.embedding_model,
        )
    )
    defaults = {tier: catalog.default_model(tier, settings=settings) for tier in catalog.TIER_ORDER}
    return ProvidersResponse(
        providers=providers,
        defaults=defaults,
        infra=dict(ctx.infra_status or {}),
    )


# ---------------------------------------------------------------------------
# Dashboard: mobile app release announcement
# ---------------------------------------------------------------------------


class AppReleaseUpdate(BaseModel):
    """Editable fields of ``data/mobile_release.json``.

    An empty ``latest_version`` disables the update prompt (kill switch).
    Empty store URLs fall back to the defaults on read, so they are omitted
    from the written file.
    """

    latest_version: str = ""
    release_notes: str = ""
    store_url_ios: str = ""
    store_url_android: str = ""


_RELEASE_VERSION_RE = re.compile(r"^\d+(\.\d+){0,3}$")
_RELEASE_NOTES_MAX = 2000


def _release_write_payload(payload: AppReleaseUpdate) -> dict[str, Any]:
    version = payload.latest_version.strip()
    if version and not _RELEASE_VERSION_RE.match(version):
        raise HTTPException(
            status_code=400,
            detail=f"invalid version: {payload.latest_version!r} (expected e.g. 1.2.1)",
        )
    notes = payload.release_notes.strip()
    if len(notes) > _RELEASE_NOTES_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"release notes too long (max {_RELEASE_NOTES_MAX} chars)",
        )
    data: dict[str, Any] = {"latest_version": version, "release_notes": notes}
    for field in ("store_url_ios", "store_url_android"):
        url = getattr(payload, field).strip()
        if not url:
            continue
        if not url.startswith("https://"):
            raise HTTPException(status_code=400, detail=f"{field} must be an https:// URL")
        data[field] = url
    return data


@router.get("/app-release", response_model=MobileReleaseOut)
async def get_app_release(request: Request) -> MobileReleaseOut:
    """Exactly what the mobile apps currently see at ``GET /app/version``."""
    ctx = get_ctx(request)
    return MobileReleaseOut(**read_mobile_release(ctx.settings.data_dir))


@router.put("/app-release", response_model=MobileReleaseOut)
async def put_app_release(payload: AppReleaseUpdate, request: Request) -> MobileReleaseOut:
    """Publish (or silence) the store release announced to the mobile apps.

    Only announce a version once the stores actually serve it: the apps
    prompt on every cold start while behind, with a link to the listing.
    """
    ctx = get_ctx(request)
    data = _release_write_payload(payload)
    write_mobile_release(ctx.settings.data_dir, data)
    logger.info(
        "mobile release updated",
        extra={"latest_version": data["latest_version"]},
    )
    return MobileReleaseOut(**data)


# ---------------------------------------------------------------------------
# Dashboard: legal-docs document management
# ---------------------------------------------------------------------------


class FolderInfo(BaseModel):
    name: str
    files: int


class FoldersResponse(BaseModel):
    folders: list[FolderInfo]


class FolderCreateRequest(BaseModel):
    name: str


class FolderCreateResponse(BaseModel):
    name: str  # domain slug actually created
    created: bool  # False when the folder already existed


class MetadataSuggestionResponse(BaseModel):
    suggestion: dict[str, Any]
    available_domains: list[str]
    domain_labels: dict[str, str]  # slug -> French display label


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")

#: Headroom for multipart framing (boundaries, part headers) when the early
#: Content-Length check compares the whole request body to the file cap.
_MULTIPART_OVERHEAD_BYTES = 64 * 1024


def _legal_docs_dir(request: Request) -> Path:
    """``<data_dir>/legal_docs``, created on demand.

    Raises a clear HTTP 500 when the directory cannot be created or read so
    that permission/volume problems are visible in the admin UI.
    """
    ctx = get_ctx(request)
    data_dir = ctx.settings.ensure_data_dir()
    root = data_dir / "legal_docs"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.error(
            "cannot create legal_docs directory",
            extra={"data_dir": str(data_dir), "legal_docs": str(root), "error": str(exc)},
        )
        raise HTTPException(
            status_code=500,
            detail=f"cannot create legal_docs directory: {exc}",
        ) from exc
    if not root.is_dir():
        detail = f"legal_docs path is not a directory: {root}"
        logger.error(detail, extra={"data_dir": str(data_dir)})
        raise HTTPException(status_code=500, detail=detail)
    return root


def _resolve_folder(root: Path, folder: str) -> Path:
    """Resolve `folder` inside `root`, rejecting traversal and unknown folders."""
    candidate = (root / folder).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"invalid folder: {folder}") from None
    if not candidate.is_dir():
        raise HTTPException(status_code=400, detail=f"unknown folder: {folder}")
    return candidate


@router.get("/documents/folders", response_model=FoldersResponse)
async def list_folders(request: Request) -> FoldersResponse:
    """Subfolders of ``legal_docs`` with their supported-file counts."""
    from backend.ingestion.pipeline import SUPPORTED_EXTENSIONS

    root = _legal_docs_dir(request)
    try:
        entries = sorted(root.iterdir())
    except OSError as exc:
        logger.error(
            "cannot read legal_docs directory",
            extra={"legal_docs": str(root), "error": str(exc)},
        )
        raise HTTPException(
            status_code=500,
            detail=f"cannot read legal_docs directory: {exc}",
        ) from exc

    folders: list[FolderInfo] = []
    for entry in entries:
        if not entry.is_dir():
            continue
        try:
            file_count = sum(
                1
                for p in entry.iterdir()
                if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
            )
        except OSError:
            # A single unreadable subfolder should not break the whole listing.
            file_count = 0
        folders.append(FolderInfo(name=entry.name, files=file_count))
    return FoldersResponse(folders=folders)


@router.post("/documents/folders", response_model=FolderCreateResponse)
async def create_folder(
    payload: FolderCreateRequest,
    request: Request,
) -> FolderCreateResponse:
    """Create a legal-docs subfolder named by the domain slug of `name`."""
    from backend.ingestion.classification import domain_slug

    raw = payload.name.strip()
    slug = domain_slug(raw)
    # Reject names that slug away to nothing or carry path semantics: the
    # folder name must be exactly the slug, never a path fragment.
    if not slug or "/" in raw or "\\" in raw or ".." in raw:
        raise HTTPException(status_code=400, detail=f"invalid folder name: {payload.name!r}")
    root = _legal_docs_dir(request)
    target = root / slug
    created = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    return FolderCreateResponse(name=slug, created=created)


# ---------------------------------------------------------------------------
# Dashboard: legal-domain taxonomy management
# ---------------------------------------------------------------------------


class DomainInfo(BaseModel):
    """One legal-domain taxonomy entry (slug, French label, keyword stems)."""

    slug: str
    label: str
    keywords: list[str]


class DomainsResponse(BaseModel):
    domains: list[DomainInfo]


class DomainCreateRequest(BaseModel):
    slug: str
    label: str
    keywords: list[str] = []


_DOMAIN_SLUG_RE = re.compile(r"^[a-z0-9_]+$")


def _list_domains() -> list[DomainInfo]:
    """Effective taxonomy (file or embedded fallback), sorted by slug."""
    from backend.ingestion.classification import load_domain_keywords, load_domain_labels

    keywords = load_domain_keywords()
    labels = load_domain_labels()
    return [
        DomainInfo(slug=slug, label=labels.get(slug, slug), keywords=kws)
        for slug, kws in sorted(keywords.items())
    ]


def _read_domains_file(path: Path) -> dict[str, Any]:
    """Raw ``domains`` object of the taxonomy file, for rewriting.

    A missing/corrupt file seeds from the effective taxonomy (embedded
    fallback included) so a write never silently drops the active domains.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = data.get("domains") if isinstance(data, dict) else None
        if isinstance(raw, dict):
            return dict(raw)
    except Exception:  # missing/corrupt: fall through to the effective taxonomy
        pass
    return {
        info.slug: {"label": info.label, "keywords": info.keywords} for info in _list_domains()
    }


def _write_domains_file(path: Path, domains: dict[str, Any]) -> None:
    """Persist the taxonomy atomically (temp file + replace), then invalidate."""
    from backend.ingestion.classification import invalidate_domain_cache

    payload = json.dumps({"version": 1, "domains": domains}, ensure_ascii=False, indent=1) + "\n"
    tmp_name = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.stem, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, path)
    except OSError as exc:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        logger.error(
            "cannot write legal domains file",
            extra={"path": str(path), "error": str(exc)},
        )
        raise HTTPException(
            status_code=500, detail=f"cannot write legal domains file: {exc}"
        ) from exc
    invalidate_domain_cache()


def _domains_write_path(request: Request) -> Path:
    """The file ``load_domain_keywords`` resolves for this app's settings."""
    from backend.ingestion.classification import resolve_domains_path

    return resolve_domains_path(getattr(get_ctx(request).settings, "legal_domains_path", None))


@router.get("/domains", response_model=DomainsResponse)
async def list_domains() -> DomainsResponse:
    """Legal-domain taxonomy (slug, French label, keywords), sorted by slug."""
    return DomainsResponse(domains=_list_domains())


@router.post("/domains", response_model=DomainInfo)
async def create_domain(payload: DomainCreateRequest, request: Request) -> DomainInfo:
    """Add a legal domain to the taxonomy (persisted, cache invalidated)."""
    slug = payload.slug.strip()
    label = payload.label.strip()
    if not _DOMAIN_SLUG_RE.match(slug):
        raise HTTPException(status_code=400, detail=f"invalid domain slug: {payload.slug!r}")
    if not label:
        raise HTTPException(status_code=400, detail="label is required")
    keywords = [str(kw).strip() for kw in payload.keywords if str(kw).strip()]

    path = _domains_write_path(request)
    domains = _read_domains_file(path)
    if slug in domains:
        raise HTTPException(status_code=409, detail=f"domain already exists: {slug}")
    domains[slug] = {"label": label, "keywords": keywords}
    _write_domains_file(path, domains)
    return DomainInfo(slug=slug, label=label, keywords=keywords)


@router.delete("/domains/{slug}", response_model=DomainsResponse)
async def delete_domain(slug: str, request: Request) -> DomainsResponse:
    """Remove a legal domain; refused while a legal_docs folder with that name
    still holds documents."""
    from backend.ingestion.pipeline import SUPPORTED_EXTENSIONS

    path = _domains_write_path(request)
    domains = _read_domains_file(path)
    if slug not in domains:
        raise HTTPException(status_code=404, detail=f"unknown domain: {slug}")

    folder = get_ctx(request).settings.ensure_data_dir() / "legal_docs" / slug
    try:
        has_documents = folder.is_dir() and any(
            p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS for p in folder.iterdir()
        )
    except OSError:
        has_documents = False
    if has_documents:
        raise HTTPException(
            status_code=409,
            detail=f"domain '{slug}' still has documents in legal_docs/{slug}",
        )

    del domains[slug]
    _write_domains_file(path, domains)
    return DomainsResponse(domains=_list_domains())


@router.post("/documents/metadata-suggestion", response_model=MetadataSuggestionResponse)
async def metadata_suggestion(
    request: Request,
    file: UploadFile = File(...),
) -> MetadataSuggestionResponse:
    """Suggest ingestion metadata for an uploaded file (heuristics + LLM).

    The file is written to a temporary location, the first pages are
    extracted, heuristic classification is merged with the pipeline's
    last-resort LLM classification, and the temp file is ALWAYS deleted.
    Nothing is ingested. An LLM failure degrades to the heuristics-only
    suggestion (still a 200).
    """
    from backend.ingestion.classification import (
        extract_law_number,
        infer_authority,
        infer_document_type,
        infer_legal_domains,
        load_domain_keywords,
        load_domain_labels,
    )
    from backend.ingestion.loaders import ExtractedDocument, load_any
    from backend.ingestion.pipeline import SUPPORTED_EXTENSIONS, IngestionPipeline, _coerce_authority
    from backend.core.upload_security import (
        UploadRejectedError,
        UploadScannerUnavailableError,
        UploadTooLargeError,
        read_capped,
        validate_upload,
    )

    ctx = get_ctx(request)
    extension = Path(file.filename or "document.txt").suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=415,
            detail=f"Format non pris en charge ({extension or 'inconnu'}). "
            f"Formats acceptés : {sorted(SUPPORTED_EXTENSIONS)}.",
        )
    try:
        content = await read_capped(file, ctx.settings.max_upload_bytes_admin)
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    try:
        await validate_upload(content, extension, ctx.settings)
    except UploadRejectedError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UploadScannerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    tmp_dir = ctx.settings.ensure_data_dir() / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    original_name = Path(file.filename or "document.txt").name
    fd, tmp_name = tempfile.mkstemp(dir=str(tmp_dir), suffix=Path(original_name).suffix)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
        doc = await load_any(tmp_path)
        pages = doc.pages[:3]
        sample_text = "\n\n".join(pages) if pages else doc.text
        sample = ExtractedDocument(
            name=original_name,
            text=sample_text[:6000],
            pages=pages,
            metadata=doc.metadata,
        )
        metadata: dict[str, Any] = {
            "document_name": "",
            "authority": infer_authority(original_name),
            "document_type": infer_document_type(original_name, sample.text),
            "law_number": extract_law_number(original_name),
            "legal_domains": infer_legal_domains(original_name, sample.text),
        }
        # The pipeline's last-resort LLM classification fills the still-empty
        # fields; it swallows LLM/parse failures and returns the heuristics.
        pipeline = IngestionPipeline(ctx)
        enriched = await pipeline._llm_classify_metadata(metadata, sample)

        authority = _coerce_authority(enriched.get("authority"))
        doc_type = enriched.get("document_type")
        if doc_type is not None and not isinstance(doc_type, DocumentType):
            try:
                doc_type = DocumentType(str(doc_type))
            except ValueError:
                doc_type = None
        suggestion = {
            "document_name": enriched.get("document_name") or original_name,
            "authority": "" if authority is AuthorityLevel.UNKNOWN else authority.value,
            "document_type": doc_type.value if isinstance(doc_type, DocumentType) else "",
            "law_number": enriched.get("law_number") or "",
            "legal_domains": [str(d) for d in enriched.get("legal_domains") or []],
            "publication_date": "",
            "effective_date": "",
            "government_body": "",
            "url": "",
        }
        return MetadataSuggestionResponse(
            suggestion=suggestion,
            available_domains=sorted(load_domain_keywords().keys()),
            domain_labels=load_domain_labels(),
        )
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


@router.post("/documents/upload", response_model=DocumentIngestResult)
async def admin_upload_document(
    request: Request,
    file: UploadFile = File(...),
    folder: str = Form(""),
    metadata: str = Form(""),
) -> DocumentIngestResult:
    """Persist an upload under ``legal_docs/<folder>/`` and ingest it.

    ``metadata`` is an optional JSON object of ingestion metadata (dates and
    authority are coerced like the pipeline's external metadata). On ingest
    failure the written file is removed again.
    """
    from backend.ingestion.pipeline import IngestionPipeline, _coerce_authority, _coerce_date

    ctx = get_ctx(request)
    max_bytes = ctx.settings.max_upload_bytes_admin
    too_large = f"Fichier trop volumineux (max {max_bytes // (1024 * 1024)} Mo)"
    # Cheap early reject: the multipart body is already over the cap. Allow a
    # small overhead for the multipart framing itself (boundaries, headers);
    # the post-read check on the actual file bytes below stays exact.
    content_length = request.headers.get("content-length")
    if (
        content_length
        and content_length.isdigit()
        and int(content_length) > max_bytes + _MULTIPART_OVERHEAD_BYTES
    ):
        raise HTTPException(status_code=413, detail=too_large)

    root = _legal_docs_dir(request)
    folder = folder.strip().strip("/")
    target_dir = _resolve_folder(root, folder) if folder else root

    safe_name = _SAFE_NAME.sub("_", Path(file.filename or "document").name).lstrip(".")
    if not safe_name or safe_name == "..":
        raise HTTPException(status_code=400, detail=f"invalid filename: {file.filename!r}")

    try:
        meta = json.loads(metadata) if metadata.strip() else {}
    except ValueError:
        raise HTTPException(status_code=400, detail="metadata must be a JSON object") from None
    if not isinstance(meta, dict):
        raise HTTPException(status_code=400, detail="metadata must be a JSON object")
    for key in ("publication_date", "effective_date"):
        if key in meta:
            meta[key] = _coerce_date(meta[key])
    if "authority" in meta:
        meta["authority"] = _coerce_authority(meta["authority"])

    dest = target_dir / safe_name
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
    extension = Path(safe_name).suffix.lower()
    try:
        await validate_upload(content, extension, ctx.settings)
    except UploadRejectedError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except UploadScannerUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    dest.write_bytes(content)
    logger.info(
        "admin document uploaded",
        extra={"path": str(dest), "bytes": dest.stat().st_size},
    )

    pipeline = IngestionPipeline(ctx)
    try:
        return await pipeline.ingest_path(dest, **meta)
    except Exception as exc:
        logger.exception(
            "admin ingestion failed",
            extra={"path": str(dest), "metadata": meta},
        )
        try:
            dest.unlink()
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=f"ingestion failed: {exc}") from exc


@router.delete("/documents/{document_id}", response_model=DocumentIngestResult)
async def admin_delete_document(document_id: str, request: Request) -> DocumentIngestResult:
    """Remove a document from the vector store, keyword index and registry."""
    from backend.ingestion.pipeline import IngestionPipeline

    pipeline = IngestionPipeline(get_ctx(request))
    return await pipeline.delete_document(document_id)
