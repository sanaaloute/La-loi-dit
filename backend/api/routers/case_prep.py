"""Case-prep & legal-intelligence endpoints.

Exposes:
- Persistent case memory per case folder (load, refresh with quote-verified LLM
  enrichment, user edits, manual facts/deadlines with deterministic calendar math).
- Lawyer case-prep: adversarial argument tree (moyens, contre-arguments,
  réfutations, qualitative risk) and evidence matrix (verbatim proof mapping).
- Citizen defense tools: plain-language hearing kit, document triage ("j'ai reçu
  un acte"), interactive hearing / cross-examination simulator.
- Citator / Brief Cite Check: verification of articles, law numbers, quotes,
  repeal/amendment graph edges, and authority treatment (Shepard's-like signals
  adapted to Burkina Faso / OHADA sources).

Heavy LLM endpoints follow the proven ``.../jobs`` background pattern so web
clients never hit the 100 s tunnel timeout (524); they reuse the polling GET at
``/dossiers/folders/{folder_id}/analyze/jobs/{job_id}`` because they write job
state under the same ``analysis_job:`` cache namespace with owner scoping.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.deps import get_ctx, require_user
from backend.api.routers.dossiers import (
    AnalysisJobOut,
    _dossier_text,
    _job_save,
    _owned_dossier,
    _owned_folder,
    _record_metering,
    _user_store,
)
from backend.core.model_router import check_budget, resolve_llm
from backend.core.models import Role
from backend.legal_intel.case_memory import (
    _ALLOWED_PERSPECTIVES,
    _PERSPECTIVE_LABELS_FR,
    build_or_refresh_case_memory,
    document_fingerprint,
    load_case_memory,
    save_case_memory,
)
from backend.legal_intel.case_prep import (
    continue_simulation,
    generate_argument_tree,
    generate_evidence_matrix,
    generate_hearing_kit,
    start_simulation,
    triage_document,
)
from backend.legal_intel.citator import authority_treatment, check_brief_citations
from backend.legal_intel.grounding import compute_urgency, verify_quote
from backend.legal_intel.schemas import (
    ArgumentTreeResult,
    AuthorityTreatmentReport,
    CaseDeadline,
    CaseFact,
    CaseIssue,
    CaseMemory,
    CaseParty,
    CiteCheckReport,
    DocumentTriage,
    EvidenceMatrixResult,
    HearingKit,
    SimulationTurnResult,
    TimelineEvent,
)
from backend.security.jwt import TokenPayload
from backend.security.rbac import require_role
from backend.tools.legal_calculations import compute_deadline

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/dossiers", tags=["case-prep"])
global_router = APIRouter(prefix="/legal-intel", tags=["legal-intel"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _require_registered(user: TokenPayload) -> str:
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    return user.user_id


async def _folder_material(ctx: Any, user: TokenPayload, folder_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """Owned folder + ready documents and non-empty texts (empty list allowed)."""
    folder = await _owned_folder(ctx, user, folder_id)
    store = _user_store(ctx)
    all_docs = await store.list_dossiers(user.user_id, folder_id)
    docs: list[dict[str, Any]] = []
    texts: dict[str, str] = {}
    for d in all_docs:
        if d.get("status") != "ready":
            continue
        t = _dossier_text(ctx, user.user_id, d["id"])
        if t.strip():
            docs.append(d)
            texts[d["id"]] = t
    return folder, docs, texts


async def _ensure_current_memory(ctx: Any, user_id: str, folder: dict[str, Any], docs: list[dict[str, Any]], texts: dict[str, str]) -> CaseMemory:
    memory = await load_case_memory(ctx, user_id, folder["id"], folder.get("name", ""))
    current_fp = document_fingerprint(docs)
    if not memory.extraction_stats.get("completed") or memory.document_fingerprint != current_fp:
        memory = await build_or_refresh_case_memory(ctx, user_id, folder, docs, texts, llm=None, force=True)
    return memory


async def _run_case_job(
    ctx: Any,
    user: TokenPayload,
    folder: dict[str, Any],
    job_id: str,
    coro_factory: Any,
    meter_query: str,
) -> None:
    """Shared background runner mirroring ``dossiers._run_folder_analysis_job``."""
    try:
        usage_before = dict(ctx.llm.usage_totals)
        from backend.core import pricing

        by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
        out = await coro_factory()
        answer_text = out.answer if hasattr(out, "answer") and isinstance(out.answer, str) else out.model_dump_json()[:4000]
        await _record_metering(
            ctx, user, usage_before, query=meter_query, answer=answer_text,
            source="case_prep", by_model_before=by_model_before,
        )
        payload = {"status": "done", "user_id": user.user_id, "result": out.model_dump(mode="json")}
    except HTTPException as exc:
        payload = {"status": "failed", "user_id": user.user_id, "error": str(exc.detail)}
    except Exception:
        logger.exception("case-prep background job failed", extra={"job_id": job_id})
        payload = {"status": "failed", "user_id": user.user_id, "error": "L'analyse a échoué. Réessayez dans quelques instants."}
    await _job_save(ctx, job_id, payload)


async def _record_metering_safe(ctx: Any, user: TokenPayload, usage_before: dict[str, int], by_model_before: Any, query: str, answer: str) -> None:
    try:
        await _record_metering(
            ctx, user, usage_before, query=query, answer=answer, source="case_prep",
            by_model_before=by_model_before,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Case memory: load / refresh / manual edits
# ---------------------------------------------------------------------------


@router.get("/folders/{folder_id}/memory", response_model=CaseMemory)
async def get_folder_memory(
    folder_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> CaseMemory:
    """Current persistent case memory (auto-extracts deterministically if stale)."""
    _require_registered(user)
    ctx = get_ctx(request)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    return await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)


@router.post("/folders/{folder_id}/memory/refresh", response_model=CaseMemory)
async def refresh_folder_memory(
    folder_id: str,
    request: Request,
    enrich: bool = True,
    user: TokenPayload = Depends(require_user),
) -> CaseMemory:
    """Rebuild case memory from folder documents with quote-verified extraction."""
    _require_registered(user)
    ctx = get_ctx(request)
    if enrich:
        await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    llm = resolve_llm(ctx, user, None, query=folder.get("name", "")) if enrich else None
    from backend.core import pricing

    usage_before = dict(ctx.llm.usage_totals)
    by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
    memory = await build_or_refresh_case_memory(ctx, user.user_id, folder, docs, texts, llm=llm, force=True)
    if enrich:
        await _record_metering_safe(ctx, user, usage_before, by_model_before, f"mémoire dossier {folder['name']}", memory.model_dump_json()[:3000])
    return memory


@router.post("/folders/{folder_id}/memory/refresh/jobs", response_model=AnalysisJobOut, status_code=202)
async def start_refresh_memory_job(
    folder_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> AnalysisJobOut:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    job_id = uuid.uuid4().hex
    await _job_save(ctx, job_id, {"status": "running", "user_id": user.user_id})

    async def _factory() -> CaseMemory:
        llm = resolve_llm(ctx, user, None, query=folder.get("name", ""))
        return await build_or_refresh_case_memory(ctx, user.user_id, folder, docs, texts, llm=llm, force=True)

    asyncio.create_task(_run_case_job(ctx, user, folder, job_id, _factory, f"mémoire dossier {folder['name']}"))
    return AnalysisJobOut(job_id=job_id)


class MemoryPatchIn(BaseModel):
    perspective: Optional[str] = Field(default=None, max_length=40)
    strategy_notes: Optional[list[str]] = None
    open_questions: Optional[list[str]] = None


@router.patch("/folders/{folder_id}/memory", response_model=CaseMemory)
async def patch_folder_memory(
    folder_id: str,
    payload: MemoryPatchIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> CaseMemory:
    _require_registered(user)
    ctx = get_ctx(request)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    if payload.perspective is not None:
        p = payload.perspective.strip().lower()
        if p not in _ALLOWED_PERSPECTIVES:
            raise HTTPException(status_code=422, detail=f"Position invalide. Valeurs acceptées : {', '.join(sorted(_ALLOWED_PERSPECTIVES))}")
        memory.perspective = p
    if payload.strategy_notes is not None:
        memory.strategy_notes = [s.strip()[:500] for s in payload.strategy_notes if s and s.strip()][:30]
    if payload.open_questions is not None:
        memory.open_questions = [s.strip()[:300] for s in payload.open_questions if s and s.strip()][:20]
    return await save_case_memory(ctx, memory)


class MemoryItemIn(BaseModel):
    kind: Literal["fact", "chronology", "deadline", "issue", "party"]
    text: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[str] = Field(default=None, max_length=20)
    source_doc_id: Optional[str] = Field(default=None, max_length=64)
    source_quote: Optional[str] = Field(default=None, max_length=600)
    date_iso: Optional[str] = Field(default=None, max_length=10)
    date_label: Optional[str] = Field(default=None, max_length=60)
    description: Optional[str] = Field(default=None, max_length=400)
    label: Optional[str] = Field(default=None, max_length=220)
    due_date: Optional[str] = Field(default=None, max_length=10)
    start_date: Optional[str] = Field(default=None, max_length=10)
    duration_value: Optional[int] = Field(default=None, ge=0, le=3650)
    duration_unit: Optional[str] = Field(default=None, max_length=20)
    title: Optional[str] = Field(default=None, max_length=200)
    our_position: Optional[str] = Field(default=None, max_length=600)
    opposing_position: Optional[str] = Field(default=None, max_length=600)
    legal_basis: Optional[list[str]] = None
    name: Optional[str] = Field(default=None, max_length=160)
    role: Optional[str] = Field(default=None, max_length=120)
    notes: Optional[str] = Field(default=None, max_length=400)


@router.post("/folders/{folder_id}/memory/items", response_model=CaseMemory)
async def add_memory_item(
    folder_id: str,
    payload: MemoryItemIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> CaseMemory:
    _require_registered(user)
    ctx = get_ctx(request)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)

    doc_id = payload.source_doc_id or ""
    doc_name = ""
    verbatim_quote = (payload.source_quote or "").strip()
    if doc_id:
        match_doc = next((d for d in docs if d["id"] == doc_id), None)
        if match_doc is None:
            # Allow referencing another owned doc of this user (even unfiled), verified by owner scope.
            owned_doc = await _owned_dossier(ctx, user, doc_id)
            match_doc = owned_doc
        doc_name = match_doc["name"]
        doc_text = texts.get(doc_id) if doc_id in texts else _dossier_text(ctx, user.user_id, doc_id)
        if verbatim_quote:
            qm = verify_quote(verbatim_quote, doc_text)
            if not qm.found:
                raise HTTPException(status_code=422, detail="La citation source ne figure pas dans ce document. Vérifiez le texte cité.")
            if not qm.exact and qm.closest_passage:
                verbatim_quote = qm.closest_passage

    if payload.kind == "fact":
        txt = (payload.text or "").strip()
        if len(txt) < 3:
            raise HTTPException(status_code=422, detail="Le fait à ajouter est trop court.")
        st = payload.status if payload.status in ("etabli", "allegue", "conteste", "hypothese") else ("etabli" if verbatim_quote and doc_id else "allegue")
        memory.facts.insert(0, CaseFact(text=txt[:400], status=st, origin="user", source_doc_id=doc_id, source_doc_name=doc_name, source_quote=verbatim_quote))

    elif payload.kind == "chronology":
        desc = (payload.description or payload.text or "").strip()
        if not desc:
            raise HTTPException(status_code=422, detail="La description de l'événement est requise.")
        memory.chronology.append(
            TimelineEvent(
                date_iso=(payload.date_iso or None),
                date_label=payload.date_label or payload.date_iso or "",
                description=desc[:350],
                source_doc_id=doc_id,
                source_doc_name=doc_name,
                source_quote=verbatim_quote,
                status="etabli" if (payload.status or "etabli") == "etabli" else payload.status,  # type: ignore[arg-type]
                origin="user",
                significance=payload.notes or "",
            )
        )

    elif payload.kind == "deadline":
        label = (payload.label or payload.title or "").strip()
        if not label:
            raise HTTPException(status_code=422, detail="L'intitulé du délai est requis.")
        due_iso = (payload.due_date or "").strip() or None
        start_iso = (payload.start_date or "").strip() or None
        dur_val = payload.duration_value
        dur_unit = payload.duration_unit
        method = "manuel"
        if due_iso:
            try:
                date.fromisoformat(due_iso)
            except Exception:
                raise HTTPException(status_code=422, detail="La date d'échéance doit être au format AAAA-MM-JJ.")
        elif start_iso and dur_val is not None:
            if dur_unit not in ("days", "weeks", "months"):
                raise HTTPException(status_code=422, detail="Unité de durée invalide (days, weeks ou months).")
            try:
                res = compute_deadline(start_iso, dur_val, dur_unit)
                due_iso = str(res.value)
                method = "calculee"
            except Exception:
                raise HTTPException(status_code=422, detail="Date de départ ou durée invalide (format AAAA-MM-JJ attendu pour la date).")
        status_val, days_left = compute_urgency(due_iso)
        memory.deadlines.insert(
            0,
            CaseDeadline(
                label=label,
                due_date=due_iso,
                start_date=start_iso,
                duration_value=dur_val,
                duration_unit=dur_unit,
                source_doc_id=doc_id,
                source_doc_name=doc_name,
                source_quote=verbatim_quote,
                status=status_val,
                days_left=days_left,
                method=method if due_iso else "date_depart_manquante",
                origin="user",
                notes=payload.notes or "Échéance ajoutée par l'utilisateur — confirmez le point de départ légal et le mode de compte (jours francs / ouvrables) dans le texte applicable.",
            ),
        )

    elif payload.kind == "issue":
        title = (payload.title or payload.text or "").strip()
        if not title:
            raise HTTPException(status_code=422, detail="L'intitulé du point juridique est requis.")
        memory.issues.append(
            CaseIssue(
                title=title[:200],
                our_position=payload.our_position or "",
                opposing_position=payload.opposing_position or "",
                legal_basis=[str(b)[:160] for b in (payload.legal_basis or [])][:8],
            )
        )

    elif payload.kind == "party":
        name = (payload.name or payload.text or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="Le nom de la partie est requis.")
        memory.parties.append(CaseParty(name=name[:160], role=payload.role or "", notes=payload.notes or ""))

    return await save_case_memory(ctx, memory)


@router.delete("/folders/{folder_id}/memory/items/{kind}/{item_id}", response_model=CaseMemory)
async def delete_memory_item(
    folder_id: str,
    kind: Literal["fact", "chronology", "deadline", "issue", "party"],
    item_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> CaseMemory:
    _require_registered(user)
    ctx = get_ctx(request)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    attr_map = {
        "fact": "facts",
        "chronology": "chronology",
        "deadline": "deadlines",
        "issue": "issues",
        "party": "parties",
    }
    attr = attr_map[kind]
    items = getattr(memory, attr)
    removed = [x for x in items if x.id == item_id]
    if not removed:
        raise HTTPException(status_code=404, detail="Élément introuvable dans la mémoire de ce dossier.")
    setattr(memory, attr, [x for x in items if x.id != item_id])

    # Suppress auto/LLM-deleted items on subsequent document refreshes.
    stats = dict(memory.extraction_stats or {})
    suppressed = list(stats.get("suppressed_keys") or [])
    from backend.legal_intel.grounding import normalize_text

    for r in removed:
        origin = getattr(r, "origin", "user")
        if origin in ("auto", "llm"):
            if kind == "fact":
                key = f"fact:{normalize_text(r.text)[:95]}"
            elif kind == "chronology":
                key = f"ev:{r.date_iso}|{normalize_text(r.description)[:55]}"
            elif kind == "deadline":
                key = f"dl:{r.label.lower()}|{r.due_date or ''}|{r.duration_value or ''}"
            else:
                key = ""
            if key and key not in suppressed:
                suppressed.append(key)
    stats["suppressed_keys"] = suppressed[-200:]
    memory.extraction_stats = stats
    return await save_case_memory(ctx, memory)


# ---------------------------------------------------------------------------
# Strategy (argument tree) + evidence matrix
# ---------------------------------------------------------------------------


class StrategyIn(BaseModel):
    perspective: Optional[str] = Field(default=None, max_length=40)


@router.post("/folders/{folder_id}/strategy", response_model=ArgumentTreeResult)
async def folder_strategy(
    folder_id: str,
    payload: StrategyIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> ArgumentTreeResult:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    usage_before = dict(ctx.llm.usage_totals)
    from backend.core import pricing

    by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
    llm = resolve_llm(ctx, user, None, query=payload.perspective or folder.get("name", ""))
    out = await generate_argument_tree(ctx, folder, memory, docs, texts, llm, perspective=payload.perspective)
    await _record_metering_safe(ctx, user, usage_before, by_model_before, f"stratégie {folder['name']} {payload.perspective or ''}", out.strategy_summary)
    return out


@router.post("/folders/{folder_id}/strategy/jobs", response_model=AnalysisJobOut, status_code=202)
async def start_strategy_job(
    folder_id: str,
    payload: StrategyIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> AnalysisJobOut:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    job_id = uuid.uuid4().hex
    await _job_save(ctx, job_id, {"status": "running", "user_id": user.user_id})

    async def _factory() -> ArgumentTreeResult:
        memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
        llm = resolve_llm(ctx, user, None, query=payload.perspective or folder.get("name", ""))
        return await generate_argument_tree(ctx, folder, memory, docs, texts, llm, perspective=payload.perspective)

    asyncio.create_task(_run_case_job(ctx, user, folder, job_id, _factory, f"stratégie {folder['name']}"))
    return AnalysisJobOut(job_id=job_id)


@router.post("/folders/{folder_id}/evidence-matrix", response_model=EvidenceMatrixResult)
async def folder_evidence_matrix(
    folder_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> EvidenceMatrixResult:
    """Deterministic evidence matrix built from verbatim document sentences."""
    _require_registered(user)
    ctx = get_ctx(request)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    return generate_evidence_matrix(folder, memory, docs, texts)


# ---------------------------------------------------------------------------
# Hearing kit & document triage
# ---------------------------------------------------------------------------


@router.post("/folders/{folder_id}/hearing-kit", response_model=HearingKit)
async def folder_hearing_kit(
    folder_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> HearingKit:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    usage_before = dict(ctx.llm.usage_totals)
    from backend.core import pricing

    by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
    llm = resolve_llm(ctx, user, None, query=folder.get("name", ""))
    out = await generate_hearing_kit(ctx, folder, memory, docs, texts, llm)
    await _record_metering_safe(ctx, user, usage_before, by_model_before, f"kit audience {folder['name']}", out.in_plain_words)
    return out


@router.post("/folders/{folder_id}/hearing-kit/jobs", response_model=AnalysisJobOut, status_code=202)
async def start_hearing_kit_job(
    folder_id: str,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> AnalysisJobOut:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    job_id = uuid.uuid4().hex
    await _job_save(ctx, job_id, {"status": "running", "user_id": user.user_id})

    async def _factory() -> HearingKit:
        memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
        llm = resolve_llm(ctx, user, None, query=folder.get("name", ""))
        return await generate_hearing_kit(ctx, folder, memory, docs, texts, llm)

    asyncio.create_task(_run_case_job(ctx, user, folder, job_id, _factory, f"kit audience {folder['name']}"))
    return AnalysisJobOut(job_id=job_id)


class FolderTriageIn(BaseModel):
    dossier_id: Optional[str] = Field(default=None, max_length=64)
    text: Optional[str] = Field(default=None, max_length=200_000)
    doc_name: Optional[str] = Field(default=None, max_length=300)


async def _run_folder_triage(ctx: Any, user: TokenPayload, payload: FolderTriageIn, default_doc_id: str = "") -> DocumentTriage:
    body = ""
    doc_name = payload.doc_name or "Document"
    doc_id = payload.dossier_id or default_doc_id
    if payload.dossier_id:
        dossier = await _owned_dossier(ctx, user, payload.dossier_id)
        if dossier["status"] != "ready":
            raise HTTPException(status_code=422, detail=dossier.get("error") or "Le texte de ce document n'est pas disponible.")
        body = _dossier_text(ctx, user.user_id, dossier["id"])
        doc_name = dossier["name"]
        doc_id = dossier["id"]
    elif payload.text and payload.text.strip():
        body = payload.text.strip()
    if not body.strip():
        raise HTTPException(status_code=422, detail="Indiquez un document du dossier (dossier_id) ou collez le texte de l'acte à analyser.")
    await check_budget(ctx.user_store, user, ctx.settings)
    usage_before = dict(ctx.llm.usage_totals)
    from backend.core import pricing

    by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
    llm = resolve_llm(ctx, user, None, query=doc_name)
    out = await triage_document(ctx, doc_name, body, llm, doc_id=doc_id or "")
    await _record_metering_safe(ctx, user, usage_before, by_model_before, f"analyse acte {doc_name}", out.what_it_means)
    return out


@router.post("/folders/{folder_id}/triage", response_model=DocumentTriage)
async def folder_triage(
    folder_id: str,
    payload: FolderTriageIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> DocumentTriage:
    _require_registered(user)
    ctx = get_ctx(request)
    await _owned_folder(ctx, user, folder_id)
    return await _run_folder_triage(ctx, user, payload)


@router.post("/folders/{folder_id}/triage/jobs", response_model=AnalysisJobOut, status_code=202)
async def start_folder_triage_job(
    folder_id: str,
    payload: FolderTriageIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> AnalysisJobOut:
    _require_registered(user)
    ctx = get_ctx(request)
    await _owned_folder(ctx, user, folder_id)
    # Validate inputs synchronously so invalid requests fail before polling starts.
    if not payload.dossier_id and not (payload.text and payload.text.strip()):
        raise HTTPException(status_code=422, detail="Indiquez un document ou collez un texte à analyser.")
    await check_budget(ctx.user_store, user, ctx.settings)
    job_id = uuid.uuid4().hex
    await _job_save(ctx, job_id, {"status": "running", "user_id": user.user_id})

    async def _factory() -> DocumentTriage:
        return await _run_folder_triage(ctx, user, payload)

    asyncio.create_task(_run_case_job(ctx, user, {"id": folder_id}, job_id, _factory, "triage acte"))
    return AnalysisJobOut(job_id=job_id)


@router.post("/folders/{folder_id}/cite-check", response_model=CiteCheckReport)
async def folder_cite_check(
    folder_id: str,
    payload: "BriefCheckIn",
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> CiteCheckReport:
    _require_registered(user)
    ctx = get_ctx(request)
    await _owned_folder(ctx, user, folder_id)
    return await check_brief_citations(ctx, payload.text, scenario_date=payload.scenario_date)


# ---------------------------------------------------------------------------
# Hearing simulator (juge / partie adverse)
# ---------------------------------------------------------------------------


class SimStartIn(BaseModel):
    role: Literal["juge", "partie_adverse"] = "juge"


class SimTurnIn(BaseModel):
    session_id: str = Field(min_length=4, max_length=64)
    answer: str = Field(min_length=1, max_length=8000)


@router.post("/folders/{folder_id}/simulation/start", response_model=SimulationTurnResult)
async def simulation_start(
    folder_id: str,
    payload: SimStartIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> SimulationTurnResult:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    llm = resolve_llm(ctx, user, None, query=folder.get("name", ""))
    return await start_simulation(ctx, user.user_id, folder, memory, docs, texts, llm, role=payload.role)


@router.post("/folders/{folder_id}/simulation/turn", response_model=SimulationTurnResult)
async def simulation_turn(
    folder_id: str,
    payload: SimTurnIn,
    request: Request,
    user: TokenPayload = Depends(require_user),
) -> SimulationTurnResult:
    _require_registered(user)
    ctx = get_ctx(request)
    await check_budget(ctx.user_store, user, ctx.settings)
    folder, docs, texts = await _folder_material(ctx, user, folder_id)
    memory = await _ensure_current_memory(ctx, user.user_id, folder, docs, texts)
    llm = resolve_llm(ctx, user, None, query=folder.get("name", ""))
    from backend.core import pricing

    usage_before = dict(ctx.llm.usage_totals)
    by_model_before = pricing.snapshot_usage_by_model(ctx.llm)
    try:
        out = await continue_simulation(
            ctx, user.user_id, folder_id, folder, memory, docs, texts, llm,
            session_id=payload.session_id, answer=payload.answer,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    await _record_metering_safe(ctx, user, usage_before, by_model_before, f"simulation {folder['name']}", payload.answer)
    return out


# ---------------------------------------------------------------------------
# Global legal-intelligence endpoints (no folder required)
# ---------------------------------------------------------------------------


class BriefCheckIn(BaseModel):
    text: str = Field(min_length=3, max_length=200_000)
    scenario_date: Optional[date] = None


class CitatorIn(BaseModel):
    reference: str = Field(min_length=2, max_length=300)
    article: Optional[str] = Field(default=None, max_length=30)


class GlobalTriageIn(BaseModel):
    text: str = Field(min_length=20, max_length=200_000)
    doc_name: str = Field(default="Document reçu", max_length=300)


class DeadlineCalcIn(BaseModel):
    start_date: str = Field(min_length=4, max_length=40)
    duration: int = Field(ge=0, le=3650)
    unit: Literal["days", "weeks", "months"] = "days"


@global_router.post("/cite-check", response_model=CiteCheckReport)
async def global_cite_check(
    payload: BriefCheckIn,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> CiteCheckReport:
    ctx = get_ctx(request)
    return await check_brief_citations(ctx, payload.text, scenario_date=payload.scenario_date)


@global_router.post("/citator", response_model=AuthorityTreatmentReport)
async def global_citator(
    payload: CitatorIn,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> AuthorityTreatmentReport:
    ctx = get_ctx(request)
    return await authority_treatment(ctx, payload.reference, article=payload.article)


@global_router.post("/triage", response_model=DocumentTriage)
async def global_triage(
    payload: GlobalTriageIn,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> DocumentTriage:
    ctx = get_ctx(request)
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    return await _run_folder_triage(ctx, user, FolderTriageIn(text=payload.text, doc_name=payload.doc_name))


@global_router.post("/deadlines/calculate")
async def global_deadline_calculate(
    payload: DeadlineCalcIn,
    request: Request,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> dict[str, Any]:
    try:
        res = compute_deadline(payload.start_date, payload.duration, payload.unit)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Paramètres invalides : {exc}") from exc
    return res.model_dump(mode="json")


@global_router.get("/perspectives")
async def list_perspectives(
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> dict[str, str]:
    return dict(_PERSPECTIVE_LABELS_FR)
