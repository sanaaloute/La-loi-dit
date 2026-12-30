"""Async retrieval helpers shared by citator and case-preparation workflows."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from backend.core.constants import AUTHORITY_WEIGHTS
from backend.core.models import EvidenceChunk, SearchKind, SearchTask

logger = logging.getLogger(__name__)


def chunk_authority_dict(chunk: EvidenceChunk, index: Optional[int] = None) -> dict[str, Any]:
    d: dict[str, Any] = {
        "chunk_id": chunk.chunk_id,
        "label": chunk.citation_label(),
        "document_name": chunk.document_name,
        "article": chunk.article,
        "law_number": chunk.law_number,
        "url": chunk.url,
        "authority": chunk.authority.value if hasattr(chunk.authority, "value") else str(chunk.authority),
        "status": chunk.status,
        "publication_date": chunk.publication_date.isoformat() if chunk.publication_date else None,
        "excerpt": " ".join(chunk.content.split())[:420],
    }
    if index is not None:
        d["index"] = index
    return d


def _dedup_chunks(chunks: list[EvidenceChunk], max_total: int) -> list[EvidenceChunk]:
    by_id: dict[str, EvidenceChunk] = {}
    seen_sig: set[tuple] = set()
    for c in chunks:
        if c.chunk_id in by_id:
            continue
        sig = (c.document_id or c.document_name, c.article or "", " ".join(c.content.split())[:100])
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        by_id[c.chunk_id] = c
    return list(by_id.values())[:max_total]


async def collect_legal_evidence(
    ctx: Any,
    queries: list[str],
    *,
    per_query_k: int = 5,
    max_total: int = 18,
    include_case_law: bool = False,
    scenario_date: Any = None,
    case_law_timeout: float = 10.0,
) -> list[EvidenceChunk]:
    """Retrieve corpus evidence (vector + keyword) and optional case-law sources.

    Local corpus retrieval runs first and is never blocked by external court
    portals; ``include_case_law`` adds official case-law web workers under a
    bounded timeout. Returns a deduplicated list ordered by authority/relevance.
    """
    retriever = getattr(ctx, "retriever", None)
    clean_queries = []
    for q in queries:
        q = " ".join((q or "").split()).strip()
        if q and q not in clean_queries:
            clean_queries.append(q)
    clean_queries = clean_queries[:6]

    if retriever is None or not clean_queries:
        return []

    local_tasks: list[SearchTask] = []
    for q in clean_queries:
        local_tasks.append(SearchTask(kind=SearchKind.VECTOR, query=q, top_k=per_query_k, filters={}))
        local_tasks.append(SearchTask(kind=SearchKind.KEYWORD, query=q, top_k=per_query_k, filters={}))

    local_chunks: list[EvidenceChunk] = []
    try:
        local_chunks = await asyncio.wait_for(
            retriever.retrieve(local_tasks, scenario_date=scenario_date), timeout=45.0
        )
    except Exception as exc:
        logger.warning("local corpus retrieval for legal-intel failed: %s", exc)

    case_chunks: list[EvidenceChunk] = []
    if include_case_law:
        cl_tasks = [
            SearchTask(kind=SearchKind.CASE_LAW, query=q, top_k=3, filters={})
            for q in clean_queries[:3]
        ]
        try:
            case_chunks = await asyncio.wait_for(
                retriever.retrieve(cl_tasks, scenario_date=scenario_date),
                timeout=case_law_timeout,
            )
        except Exception as exc:
            logger.info("case-law web retrieval skipped (timeout/error): %s", exc)

    merged = _dedup_chunks(list(case_chunks) + list(local_chunks), max_total * 2)
    # Stable sort putting higher-authority sources first without losing relevance tiers.
    def _rank(c: EvidenceChunk) -> tuple[float, float]:
        auth = AUTHORITY_WEIGHTS.get(c.authority, 0.4)
        rel = max(c.rerank_score, c.retrieval_score)
        return (round(rel, 2) + 0.15 * auth, auth)

    merged.sort(key=_rank, reverse=True)
    return merged[:max_total]


async def retrieve_case_law_only(ctx: Any, query: str, *, limit: int = 6) -> list[EvidenceChunk]:
    """Jurisprudence lookup: indexed case-law chunks + official court sources."""
    out: list[EvidenceChunk] = []
    retriever = getattr(ctx, "retriever", None)
    if retriever is None or not query.strip():
        return out
    try:
        from backend.core.models import AuthorityLevel

        local = await collect_legal_evidence(ctx, [query], per_query_k=8, max_total=30)
        for c in local:
            auth = c.authority.value if hasattr(c.authority, "value") else str(c.authority)
            if auth == AuthorityLevel.CASE_LAW.value or "arrêt" in (c.document_name or "").lower() or "cassation" in (c.document_name or "").lower():
                out.append(c)
    except Exception:
        pass
    try:
        web = await asyncio.wait_for(
            retriever.retrieve([SearchTask(kind=SearchKind.CASE_LAW, query=query, top_k=limit, filters={})]),
            timeout=10.0,
        )
        out.extend(web or [])
    except Exception:
        pass
    return _dedup_chunks(out, limit)
