"""Citation citator & brief cite-check for Burkina Faso / OHADA law.

Inspired by Shepard's / KeyCite treatment signals and Harvey's Brief Cite Check,
adapted to Yawoto's corpus and reliability contract:

- Every reference is resolved against the legal knowledge graph AND retrieved
  full-text chunks — never against LLM memory.
- Lifecycle metadata (active / repealed / amended / future, valid_from,
  valid_until) and incoming ``repeals`` / ``amends`` graph edges drive validity
  signals.
- Quoted passages (« ... ») are compared character-by-character (modulo PDF
  hyphenation/whitespace/case) to the source text; mismatches display the true
  passage from the source.
- Absence from the indexed corpus is reported as a corpus limitation (amber),
  NEVER as proof that a text does not exist — except when the instrument itself
  IS indexed with articles and the specific article number is absent (red).
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date
from typing import Any, Optional

from backend.core.models import EvidenceChunk, SearchKind, SearchTask
from backend.knowledge.store import graph_store_for
from backend.legal_intel.grounding import (
    content_tokens,
    extract_dates,
    strip_accents,
    verify_quote,
)
from backend.legal_intel.retrieval_utils import chunk_authority_dict, retrieve_case_law_only
from backend.legal_intel.schemas import (
    AuthorityTreatmentReport,
    CiteCheckItem,
    CiteCheckReport,
)

logger = logging.getLogger(__name__)

_ART_RE = re.compile(
    r"\b(?:articles?|art\.)\s+([0-9]{1,4}(?:\s*-\s*[0-9]{1,4})?(?:\s+(?:bis|ter|quater))?)",
    re.IGNORECASE,
)
_LAW_NUM_RE = re.compile(
    r"(?:loi\s+n[°oº]?\s*)?\b(\d{2,4}\s*-\s*\d{2,4}\s*/\s*(?:AN|ALT|ALP|AN-CM|CM))\b",
    re.IGNORECASE,
)
_INSTRUMENT_RE = re.compile(
    r"\b((?:Code|Décret|Decret|Ordonnance|Loi)\s+(?:n[°o]\s*[\d\-]+\s*/\s*\w+\s+)?"
    r"(?:[A-Za-zÀ-ÿ'’\-]+\s+){0,7}[A-Za-zÀ-ÿ'’\-]+)\b"
)
_ACTE_RE = re.compile(r"\b(Actes?\s+uniformes?\b[^.;:\n]{0,110})", re.IGNORECASE)
_CONSTITUTION_RE = re.compile(r"\b(Constitution(?:\s+du\s+Burkina\s+Faso)?)\b", re.IGNORECASE)
_DECISION_RE = re.compile(
    r"\b((?:arrêt|arret|décision)\s+n[°oº]?\s*[0-9]{1,4}(?:\s*[-/]\s*[0-9]{2,4})?(?:\s+du\s+\d{1,2}\s+\w+\s+\d{4})?)",
    re.IGNORECASE,
)
_QUOTE_RE = re.compile(r"«([^«»]{15,1200})»|\"([^\"\n]{15,1200})\"")
_FR_JURISDICTION_RE = re.compile(
    r"\b(droit\s+français|droit\s+francais|Code\s+civil\s+français|Code\s+civil\s+francais|"
    r"Code\s+de\s+procédure\s+(?:civile|pénale)\s+français|juridiction\s+française)\b",
    re.IGNORECASE,
)
_HINT_FR_RE = re.compile(r"français|francais", re.IGNORECASE)


def _detect_hors_juridiction(hint: str, body: str, start: int, end: int) -> bool:
    """True only when THIS citation's instrument or tight phrase names French law.

    Never flags a Burkinabè citation merely because a different citation further
    down the paragraph mentions « droit français ».
    """
    if hint and _HINT_FR_RE.search(hint):
        return True
    tight = body[max(0, start - 35) : min(len(body), end + 35)]
    return bool(_FR_JURISDICTION_RE.search(tight)) and "burkina" not in tight.lower()

_GENERIC_HINT_TOKENS = {
    "code", "loi", "decret", "ordonnance", "article", "articles", "art", "acte", "actes",
    "uniforme", "uniformes", "portant", "relatif", "relative", "relatives", "relatifs",
    "burkina", "faso", "matiere", "dispositions", "nouveau", "nouvelle", "fixant",
    "constitution", "numerique", "gouvernance",
}

_CUT_WORDS_RE = re.compile(
    r"\b(?:qui|que|dont|dispose|disposent|prévoit|prevoit|prévoient|stipule|énonce|enonce|"
    r"dit|dise|indique|indiquent|affirme|précise|precise|impose|exige|autorise|interdit|établit|etablit|permet|"
    r"selon|conformément|conformement|applicable|applicables|en\s+vigueur|a\s+modifié|a\s+modifie)\b",
    re.IGNORECASE,
)

_STATUS_REPEALED = {"repealed", "repealed_by_law", "abrogated", "abroge", "abrogé", "annule", "annulé", "caduc"}
_STATUS_AMENDED = {"amended", "modifie", "modifié"}


def _norm_article(value: Optional[str]) -> str:
    if not value:
        return ""
    s = strip_accents(value.lower())
    s = re.sub(r"\b(?:articles?|art\.?)\s*", "", s)
    s = s.replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", "", s)


def _clean_hint(raw: str) -> str:
    s = " ".join((raw or "").split()).strip(" ,;:.()«»")
    m = _CUT_WORDS_RE.search(s)
    if m and m.start() > 8:
        s = s[: m.start()].strip()
    s = re.sub(r"\s+(?:au|du)\s+Burkina\s+Faso$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"(?:\s+(?:de|du|des|et|la|le|les|au|aux|d['’]))+$", "", s, flags=re.IGNORECASE)
    return s.rstrip(" ,;:.-")


def _distinctive_tokens(hint: str) -> set[str]:
    return {t for t in content_tokens(hint) if t not in _GENERIC_HINT_TOKENS and len(t) > 2}


def _hint_matches_name(hint_tokens: set[str], name: str, law_number: str = "", target_law_number: str = "") -> bool:
    if target_law_number and law_number:
        a = re.sub(r"\s+", "", target_law_number.lower())
        b = re.sub(r"\s+", "", law_number.lower())
        if a == b:
            return True
    norm_name = strip_accents((name or "").lower().replace("_", " ").replace("-", " "))
    norm_name = " ".join(norm_name.split())
    if not hint_tokens:
        return False
    return any(tok in norm_name.split() or tok in norm_name for tok in hint_tokens)


def _find_document_hint(window: str, mention_start_rel: int, mention_end_rel: int) -> str:
    candidates: list[tuple[int, str]] = []
    mid = (mention_start_rel + mention_end_rel) // 2
    for pat in (_ACTE_RE, _CONSTITUTION_RE):
        for m in pat.finditer(window):
            h = _clean_hint(m.group(1))
            if h:
                candidates.append((abs(m.start() - mid) + (0 if m.end() <= mention_start_rel else 5), h))
    for m in _INSTRUMENT_RE.finditer(window):
        raw = m.group(1).strip()
        if _LAW_NUM_RE.fullmatch(raw):
            continue
        h = _clean_hint(raw)
        if h and len(h) >= 5:
            after_penalty = 0 if m.start() >= mention_end_rel else (5 if m.start() < mention_start_rel else 0)
            # French "article 12 du Code du travail": instrument right after mention preferred.
            candidates.append((abs(m.start() - mid) + after_penalty, h))
    if not candidates:
        return ""
    candidates.sort(key=lambda x: x[0])
    return candidates[0][1]


def _find_nearby_quote(text: str, start: int, end: int, radius: int = 260) -> Optional[str]:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    window = text[lo:hi]
    best: tuple[int, str] | None = None
    for m in _QUOTE_RE.finditer(window):
        q = (m.group(1) or m.group(2) or "").strip()
        if len(q) < 15:
            continue
        q_lo, q_hi = lo + m.start(), lo + m.end()
        # Distance between intervals (0 when mention lies inside/adjacent).
        if q_hi < start:
            dist = start - q_hi
        elif q_lo > end:
            dist = q_lo - end
        else:
            dist = 0
        if best is None or dist < best[0]:
            best = (dist, q)
    return best[1] if best else None


def _format_source_label(doc_name: str, law_number: Optional[str] = None, pub: Optional[str] = None) -> str:
    label = doc_name or "Texte inconnu"
    if law_number and law_number not in label:
        label += f" (loi n°{law_number})"
    if pub:
        label += f" du {pub}"
    return label


async def _retrieve_article_chunks(ctx: Any, query: str, article: Optional[str], hint_tokens: set[str], law_number: str, limit: int = 12) -> list[EvidenceChunk]:
    retriever = getattr(ctx, "retriever", None)
    if retriever is None or not query.strip():
        return []
    tasks = [
        SearchTask(kind=SearchKind.VECTOR, query=query, top_k=limit, filters={}),
        SearchTask(kind=SearchKind.KEYWORD, query=query, top_k=limit, filters={}),
    ]
    try:
        chunks = await asyncio.wait_for(retriever.retrieve(tasks), timeout=30.0)
    except Exception as exc:
        logger.info("cite-check retrieval failed: %s", exc)
        return []

    out: list[EvidenceChunk] = []
    for c in chunks:
        if law_number and c.law_number and re.sub(r"\s+", "", law_number.lower()) == re.sub(r"\s+", "", c.law_number.lower()):
            if article is None or _norm_article(c.article) == _norm_article(article):
                out.append(c)
                continue
        if article is not None and _norm_article(c.article) != _norm_article(article):
            continue
        if _hint_matches_name(hint_tokens, c.document_name, c.law_number or "", law_number):
            out.append(c)
    # De-duplicate by chunk_id while preserving retrieval order.
    seen: set[str] = set()
    uniq: list[EvidenceChunk] = []
    for c in out:
        if c.chunk_id not in seen:
            seen.add(c.chunk_id)
            uniq.append(c)
    return uniq


async def _resolve_graph_candidates(ctx: Any, hint: str, law_number: str, article: Optional[str]) -> list[tuple[Any, Any]]:
    """Return ``(document_record, article_record_or_None)`` candidates from graph."""
    graph = graph_store_for(ctx)
    if graph is None:
        return []
    hint_tokens = _distinctive_tokens(hint)
    docs = []
    law_matched_docs = False
    try:
        if law_number:
            docs = await graph.find_documents(law_number=law_number)
            law_matched_docs = bool(docs)
        if not docs and hint:
            docs = await graph.find_documents(name_hint=hint)
        if hint_tokens and not law_matched_docs:
            threshold = min(len(hint_tokens), 2)
            filtered = [
                d for d in docs
                if len(hint_tokens & _distinctive_tokens(d.name)) >= threshold
            ]
            if not filtered and not law_number:
                all_docs = await graph.find_documents()
                scored = sorted(
                    ((len(hint_tokens & _distinctive_tokens(d.name)), d) for d in all_docs),
                    key=lambda x: x[0],
                    reverse=True,
                )
                filtered = [d for s, d in scored if s >= max(1, threshold - 1)][:4]
            docs = filtered
    except Exception as exc:
        logger.info("graph find_documents failed: %s", exc)
        docs = []

    # Sort candidate documents: active first, then most recent publication date.
    docs.sort(
        key=lambda d: (1 if (d.status or "").lower() in ("active", "en_vigueur", "") else 0, d.publication_date or ""),
        reverse=True,
    )
    pairs: list[tuple[Any, Any]] = []
    for d in docs[:4]:
        if article:
            arts = await graph.articles_of(d.document_id, article)
            if arts:
                for a in arts:
                    pairs.append((d, a))
            else:
                all_arts = await graph.articles_of(d.document_id, None)
                if all_arts:
                    # Instrument indexed, article number absent from it: keep marker (d, None) once.
                    pairs.append((d, None))
                else:
                    pairs.append((d, None))
        else:
            pairs.append((d, None))
        if len(pairs) >= 5:
            break
    return pairs


async def _graph_edges_info(ctx: Any, doc: Any, article: Optional[str], ref_date: Optional[str]) -> tuple[list[dict[str, str]], bool, bool]:
    """Incoming graph relationships; returns (instruments, has_repeal, has_amend)."""
    graph = graph_store_for(ctx)
    instruments: list[dict[str, str]] = []
    has_repeal = False
    has_amend = False
    if graph is None or doc is None:
        return instruments, has_repeal, has_amend
    try:
        edges = await graph.relationships_for(doc.document_id, article)
        doc_edges = await graph.relationships_for(doc.document_id, None)
        all_edges = list(edges) + list(doc_edges)
        seen_ids: set[int] = set()
        for e in all_edges:
            key = e.id or hash((e.src_document, e.relation.value, e.dst_article, e.dst_free_text))
            if key in seen_ids:
                continue
            seen_ids.add(key)
            rel_val = e.relation.value if hasattr(e.relation, "value") else str(e.relation)
            if rel_val not in ("repeals", "amends", "references"):
                continue
            if rel_val in ("repeals", "amends"):
                # Only incoming modifying/abrogating acts apply to this text.
                if e.dst_document != doc.document_id:
                    continue
                if e.dst_article and article and _norm_article(e.dst_article) != _norm_article(article):
                    continue
                src = await graph.get_document(e.src_document) if e.src_document else None
                src_pub = src.publication_date if src else None
                if src_pub and ref_date and src_pub > ref_date:
                    # Modifying instrument published after the scenario date.
                    continue
                if src_pub and doc.publication_date and src_pub < doc.publication_date:
                    continue  # historical edge from an older instrument on a newer consolidated text
                label = _format_source_label(
                    src.name if src else (e.src_document or e.dst_free_text or "Instrument modificateur"),
                    src.law_number if src else None,
                    src_pub,
                )
                instruments.append(
                    {
                        "kind": "Abrogation" if rel_val == "repeals" else "Modification",
                        "label": label,
                        "law_number": (src.law_number or "") if src else "",
                        "date": src_pub or "",
                        "url": (src.source_url or "") if src else "",
                        "relation": rel_val,
                    }
                )
                if rel_val == "repeals":
                    has_repeal = True
                elif rel_val == "amends":
                    has_amend = True
            elif rel_val == "references":
                # Outgoing cross-reference recorded on this article (context only).
                if e.src_document == doc.document_id and (e.src_article is None or not article or _norm_article(e.src_article) == _norm_article(article)):
                    instruments.append(
                        {
                            "kind": "Renvoi légal",
                            "label": e.dst_free_text or e.dst_document or "",
                            "law_number": "",
                            "date": "",
                            "url": "",
                            "relation": "references",
                        }
                    )
    except Exception as exc:
        logger.info("graph relationships_for failed: %s", exc)
    return instruments[:8], has_repeal, has_amend


def _best_chunk_for_doc(chunks: list[EvidenceChunk], doc: Any, law_number: str, hint_tokens: set[str]) -> list[EvidenceChunk]:
    matched = []
    for c in chunks:
        if doc is not None:
            if c.document_id == doc.document_id:
                matched.append(c)
                continue
            if doc.law_number and c.law_number and re.sub(r"\s+", "", doc.law_number.lower()) == re.sub(r"\s+", "", c.law_number.lower()):
                matched.append(c)
                continue
        if _hint_matches_name(hint_tokens, c.document_name, c.law_number or "", law_number):
            matched.append(c)
    return matched


def _truncate(text: str, max_chars: int = 700) -> str:
    t = " ".join((text or "").split()).strip()
    if len(t) <= max_chars:
        return t
    cut = t[:max_chars].rsplit(" ", 1)[0]
    return cut + " […]"


async def check_brief_citations(
    ctx: Any,
    text: str,
    *,
    scenario_date: Optional[date] = None,
    max_items: int = 40,
) -> CiteCheckReport:
    """Check every article/law/decision citation and quoted passage in ``text``."""
    report = CiteCheckReport()
    body = text or ""
    if not body.strip():
        report.overall_summary = "Le texte à vérifier est vide."
        return report

    raw_mentions: list[dict[str, Any]] = []
    seen_spans: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= ps or s >= pe) for ps, pe in seen_spans)

    for m in _LAW_NUM_RE.finditer(body):
        s, e = m.start(), m.end()
        law_num = re.sub(r"\s+", "", m.group(1).upper())
        ctx_win = body[max(0, s - 120) : min(len(body), e + 200)]
        art_in_near = _ART_RE.search(ctx_win)
        article = None
        if art_in_near:
            # Only attach article if it sits right next to the law mention.
            rel_start = max(0, s - 120)
            abs_art_pos = rel_start + art_in_near.start()
            if abs_art_pos < e or abs_art_pos < e + 90:
                article = re.sub(r"\s+", "", art_in_near.group(1))
                article_end = abs_art_pos + len(art_in_near.group(0))
                s2, e2 = min(s, abs_art_pos), max(e, article_end)
                if not _overlaps(s2, e2):
                    seen_spans.append((s2, e2))
                    q = _find_nearby_quote(body, s2, e2)
                    raw_mentions.append(
                        {
                            "start": s2,
                            "end": e2,
                            "raw": body[s2:e2],
                            "hint": _find_document_hint(ctx_win, abs_art_pos - (s - 120), abs_art_pos - (s - 120) + len(art_in_near.group(0))),
                            "article": article,
                            "law_number": law_num,
                            "quote": q,
                            "hors_juridiction": _detect_hors_juridiction(
                                _find_document_hint(ctx_win, abs_art_pos - (s - 120), abs_art_pos - (s - 120) + len(art_in_near.group(0))),
                                body,
                                s2,
                                e2,
                            ),
                            "is_decision": False,
                        }
                    )
            else:
                if not _overlaps(s, e):
                    seen_spans.append((s, e))
                    raw_mentions.append(
                        {
                            "start": s, "end": e, "raw": m.group(0), "hint": f"loi n°{law_num}",
                            "article": None, "law_number": law_num,
                            "quote": _find_nearby_quote(body, s, e),
                            "hors_juridiction": False, "is_decision": False,
                        }
                    )

    for m in _ART_RE.finditer(body):
        s, e = m.start(), m.end()
        if _overlaps(s, e):
            continue
        article = re.sub(r"\s+", "", m.group(1))
        lo = max(0, s - 170)
        hi = min(len(body), e + 170)
        window = body[lo:hi]
        law_m = _LAW_NUM_RE.search(window)
        law_num = re.sub(r"\s+", "", law_m.group(1).upper()) if law_m else ""
        hint = _find_document_hint(window, s - lo, e - lo)
        if law_num and not hint:
            hint = f"loi n°{law_num}"
        seen_spans.append((s, e))
        raw_mentions.append(
            {
                "start": s,
                "end": e,
                "raw": m.group(0) + (f" du {hint}" if hint and hint not in body[max(s, e - 1) : hi] else ""),
                "hint": hint,
                "article": article,
                "law_number": law_num,
                "quote": _find_nearby_quote(body, s, e),
                "hors_juridiction": _detect_hors_juridiction(hint, body, s, e),
                "is_decision": False,
            }
        )

    for m in _DECISION_RE.finditer(body):
        s, e = m.start(), m.end()
        if _overlaps(s, e):
            continue
        lo = max(0, s - 120)
        hi = min(len(body), e + 120)
        window = body[lo:hi]
        seen_spans.append((s, e))
        raw_mentions.append(
            {
                "start": s,
                "end": e,
                "raw": m.group(1),
                "hint": window,
                "article": None,
                "law_number": "",
                "quote": _find_nearby_quote(body, s, e),
                "hors_juridiction": False,
                "is_decision": True,
            }
        )

    raw_mentions.sort(key=lambda d: d["start"])
    truncated = len(raw_mentions) > max_items
    raw_mentions = raw_mentions[:max_items]

    for rm in raw_mentions:
        item = await _check_single_mention(ctx, rm, scenario_date=scenario_date)
        report.items.append(item)

    counts = {"green": 0, "amber": 0, "red": 0}
    for it in report.items:
        counts[it.signal] = counts.get(it.signal, 0) + 1
    report.total = len(report.items)
    report.counts = counts
    if counts["red"]:
        report.overall_signal = "red"
        report.overall_summary = (
            f"{counts['red']} référence(s) à risque élevé (abrogée, citation erronée ou article introuvable) "
            f"et {counts['amber']} point(s) de vigilance sur {report.total} référence(s). Corrigez avant tout dépôt."
        )
    elif counts["amber"]:
        report.overall_signal = "amber"
        report.overall_summary = (
            f"{counts['amber']} référence(s) demandent une vérification manuelle (modification, texte non indexé ou nuance de citation) "
            f"et {counts['green']} vérifiée(s)."
        )
    elif report.total:
        report.overall_signal = "green"
        report.overall_summary = f"Toutes les {report.total} références vérifiées sont conformes aux sources indexées."
    else:
        report.overall_signal = "amber"
        report.overall_summary = (
            "Aucune référence explicite (article, loi numérotée ou arrêt numéroté) n'a été détectée dans le texte."
            + (" Des références pourraient être sous une forme non standard." if truncated else "")
        )
    if truncated:
        report.overall_summary += f" (Vérification limitée aux {max_items} premières références.)"
    return report


async def _check_single_mention(ctx: Any, rm: dict[str, Any], scenario_date: Optional[date]) -> CiteCheckItem:
    hint = rm["hint"]
    article = rm["article"]
    law_number = rm["law_number"]
    quote = rm["quote"]
    ref_text = rm["raw"]
    if article and hint and strip_accents(hint.lower()) not in strip_accents(ref_text.lower()):
        ref_text = f"Article {article} — {hint}"
    elif article and article not in ref_text:
        ref_text = f"{article} — {ref_text}"
    item = CiteCheckItem(
        raw_mention=rm["raw"][:180],
        reference_text=ref_text[:220],
        document_hint=hint,
        article=article,
        law_number=law_number or None,
        quoted_text=quote[:800] if quote else None,
        verdict="not_found",
        signal="amber",
        severity="warning",
        summary="",
    )
    ref_iso = scenario_date.isoformat() if scenario_date else None

    if rm["hors_juridiction"]:
        item.verdict = "hors_juridiction"
        item.signal = "amber"
        item.severity = "warning"
        item.summary = "Référence rattachée au droit français — hors du champ juridique Burkina Faso / OHADA."
        item.details.append(
            "Ce passage vise une règle française, alors que le corpus de Yawoto indexe le droit burkinabè et OHADA. "
            "Ne présentez pas un texte français comme applicable à une juridiction du Burkina Faso sans convention de conflit de lois vérifiée."
        )
        return item

    hint_tokens = _distinctive_tokens(hint)
    if article and not hint and not law_number:
        # Bare "article N": check how many indexed instruments carry it.
        graph = graph_store_for(ctx)
        ambiguous_docs: list[str] = []
        if graph is not None:
            recs = await graph.find_articles(article, limit=6)
            seen_doc: set[str] = set()
            for r in recs:
                if r.document_id in seen_doc:
                    continue
                seen_doc.add(r.document_id)
                d = await graph.get_document(r.document_id)
                if d:
                    ambiguous_docs.append(d.name)
        query = f"article {article}"
        chunks = await _retrieve_article_chunks(ctx, query, article, set(), "", limit=8)
        if len(ambiguous_docs) > 1 or len({c.document_name for c in chunks}) > 1:
            item.verdict = "ambiguous"
            item.signal = "amber"
            item.severity = "warning"
            names = list(dict.fromkeys([*ambiguous_docs, *[c.document_name for c in chunks]]))[:5]
            item.summary = f"Numéro d'article ambigu : « {article} » figure dans plusieurs textes indexés."
            item.details.append("Précisez le code ou la loi pour lever l'ambiguïté : " + " ; ".join(names))
            for c in chunks[:3]:
                item.related_instruments.append({"kind": "Occurrence", "label": c.citation_label(), "url": c.url or ""})
            if chunks:
                item.source_excerpt = _truncate(chunks[0].content)
                item.source_url = chunks[0].url
            return item

    search_query = f"{hint} article {article}" if article else (hint or law_number or ref_text)
    if rm["is_decision"]:
        case_hits = await retrieve_case_law_only(ctx, rm["raw"] or search_query, limit=6)
        if case_hits:
            item.verdict = "verified"
            item.signal = "amber"
            item.severity = "warning"
            item.summary = f"Décision/jurisprudence trouvée dans les sources : {len(case_hits)} résultat(s) proche(s) — vérifiez le numéro exact sur le texte intégral."
            item.source_excerpt = _truncate(case_hits[0].content)
            item.source_url = case_hits[0].url
            item.resolved_document_name = case_hits[0].document_name
            for c in case_hits:
                item.related_instruments.append({"kind": "Jurisprudence", "label": c.citation_label(), "url": c.url or ""})
        else:
            item.verdict = "not_found"
            item.signal = "amber"
            item.summary = "Aucune décision correspondant à cette référence n'a été retrouvée dans les sources jurisprudentielles indexées/interrogées."
            item.details.append("Vérifiez le numéro de l'arrêt, la date et la juridiction auprès du greffe ou sur la source officielle avant de le citer à l'audience.")
        return item

    pairs = await _resolve_graph_candidates(ctx, hint, law_number, article)
    chunks = await _retrieve_article_chunks(ctx, search_query, article, hint_tokens, law_number, limit=14)

    chosen_doc = None
    chosen_art = None
    doc_has_no_such_article = False
    for d, a in pairs:
        if a is not None:
            chosen_doc, chosen_art = d, a
            break
        if chosen_doc is None:
            chosen_doc = d
    if chosen_doc is not None and chosen_art is None and article is not None:
        graph = graph_store_for(ctx)
        if graph is not None:
            all_arts = await graph.articles_of(chosen_doc.document_id, None)
            if all_arts:
                doc_has_no_such_article = True
                item.details.append(
                    f"« {chosen_doc.name} » est bien indexé ({len(all_arts)} articles référencés dans le graphe juridique), mais aucun article « {article} » n'y figure."
                )

    doc_chunks = _best_chunk_for_doc(chunks, chosen_doc, law_number, hint_tokens if hint else set())

    def _doc_from_chunk(c0: EvidenceChunk) -> Any:
        return type(
            "DocView",
            (),
            {
                "document_id": c0.document_id,
                "name": c0.document_name,
                "law_number": c0.law_number,
                "status": c0.status,
                "publication_date": c0.publication_date.isoformat() if c0.publication_date else None,
                "effective_date": c0.effective_date.isoformat() if c0.effective_date else None,
                "source_url": c0.url,
            },
        )()

    if chosen_doc is None and doc_chunks:
        chosen_doc = _doc_from_chunk(doc_chunks[0])

    if chosen_doc is None and not doc_chunks and not law_number and hint:
        extra_chunks = await _retrieve_article_chunks(ctx, search_query, article, set(), "", limit=8)
        if extra_chunks:
            if hint_tokens:
                filtered = [
                    c for c in extra_chunks
                    if any(tok in strip_accents(c.document_name.lower()) for tok in hint_tokens)
                ]
                if filtered:
                    doc_chunks = filtered
            else:
                doc_chunks = extra_chunks
            if doc_chunks:
                chosen_doc = _doc_from_chunk(doc_chunks[0])

    if chosen_doc is not None and doc_chunks:
        # Prefer chunks belonging to the same instrument version (law_number/date).
        exact_version = [
            c for c in doc_chunks
            if (getattr(chosen_doc, "law_number", None) and c.law_number and re.sub(r"\s+", "", c.law_number.lower()) == re.sub(r"\s+", "", chosen_doc.law_number.lower()))
        ]
        if exact_version:
            doc_chunks = exact_version

    source_parts: list[str] = []
    if chosen_art is not None and getattr(chosen_art, "text_preview", ""):
        source_parts.append(chosen_art.text_preview)
    for c in doc_chunks:
        if c.content and c.content not in source_parts:
            source_parts.append(c.content)
    source_text = "\n".join(source_parts)

    if chosen_doc is not None:
        item.resolved_document_name = getattr(chosen_doc, "name", "") or ""
        item.resolved_law_number = getattr(chosen_doc, "law_number", None) or ""
        item.source_status = getattr(chosen_doc, "status", "") or "unknown"
        item.source_url = getattr(chosen_doc, "source_url", None) or (doc_chunks[0].url if doc_chunks else None)
        item.publication_date = getattr(chosen_doc, "publication_date", None)

    art_status = (getattr(chosen_art, "status", "") or item.source_status or "unknown").lower()
    art_valid_from = getattr(chosen_art, "valid_from", None) or getattr(chosen_doc, "effective_date", None)
    art_valid_until = getattr(chosen_art, "valid_until", None)
    check_date = ref_iso or date.today().isoformat()

    related, has_repeal_graph, has_amend_graph = await _graph_edges_info(ctx, chosen_doc, article, check_date)
    item.related_instruments = [r for r in related if r["kind"] in ("Abrogation", "Modification")]

    if doc_chunks:
        best = max(doc_chunks, key=lambda c: max(c.rerank_score, c.retrieval_score))
        item.source_excerpt = _truncate(best.content, 800)
        if not item.source_url and best.url:
            item.source_url = best.url
        # Surface non-active status recorded on retrieved chunks too.
        if (best.status or "").lower() in _STATUS_REPEALED:
            art_status = "repealed"
        elif (best.status or "").lower() in _STATUS_AMENDED and art_status not in _STATUS_REPEALED:
            art_status = "amended"

    if chosen_doc is None and not source_text:
        item.verdict = "not_found"
        item.signal = "amber"
        item.severity = "warning"
        item.summary = (
            f"Référence « {ref_text[:100]} » non retrouvée dans les sources indexées (Burkina Faso / OHADA)."
        )
        item.details.append(
            "Cela peut signaler soit une erreur dans la référence (mauvais numéro d'article, mauvaise loi), soit un texte non couvert par le corpus actuel. "
            "Ne l'utilisez dans un acte de procédure qu'après vérification sur le Journal Officiel ou une base officielle."
        )
        return item

    # Repeal / lifecycle checks first — a verbatim quote of an abrogated article is still dangerous!
    if art_status in _STATUS_REPEALED or has_repeal_graph or (art_valid_until and art_valid_until < check_date):
        item.verdict = "repealed" if (art_status in _STATUS_REPEALED or has_repeal_graph) else "expired"
        item.signal = "red"
        item.severity = "error"
        item.summary = f"Attention : ce texte est indiqué comme abrogé / non en vigueur (statut : {art_status})."
        if item.related_instruments:
            abrogeants = [r["label"] for r in item.related_instruments if r["kind"] == "Abrogation"]
            if abrogeants:
                item.summary = "Texte abrogé — abrogation signalée par : " + " ; ".join(abrogeants[:2]) + "."
        if art_valid_until:
            item.details.append(f"Fin de validité enregistrée : {art_valid_until}.")
        item.details.append("Ne fondez aucun moyen sur une disposition abrogée ; cherchez le texte qui la remplace.")
        return item

    if art_valid_from and art_valid_from > check_date:
        item.verdict = "not_yet_in_force"
        item.signal = "amber"
        item.severity = "warning"
        item.summary = f"Ce texte n'est pas encore en vigueur à la date de référence {check_date} (entrée en vigueur : {art_valid_from})."
        return item

    if quote and not doc_has_no_such_article and source_text:
        qm = verify_quote(quote, source_text)
        item.quote_match_ratio = qm.ratio
        if qm.exact or (qm.found and qm.ratio >= 0.97):
            if art_status in _STATUS_AMENDED or has_amend_graph:
                item.verdict = "amended"
                item.signal = "amber"
                item.severity = "warning"
                item.summary = "Citation conforme au texte retrouvé, mais ce texte fait l'objet d'une modification signalée — vérifiez la version consolidée."
                _add_amend_details(item)
                return item
            item.verdict = "verified"
            item.signal = "green"
            item.severity = "ok"
            item.summary = "Citation vérifiée : le passage cité figure dans le texte officiel retrouvé et la disposition est en vigueur (selon les métadonnées indexées)."
            if item.source_status in ("unknown", ""):
                item.details.append("Le statut juridique exact (en vigueur / modifié) n'est pas renseigné dans les métadonnées : vérifiez l'état actuel du texte au Journal Officiel.")
            return item
        if qm.ratio >= 0.78:
            item.verdict = "quote_minor_diff" if not (art_status in _STATUS_AMENDED or has_amend_graph) else "amended"
            item.signal = "amber"
            item.severity = "warning"
            item.summary = "La citation présente des écarts de formulation avec le texte officiel (mots ajoutés, omis ou modifiés)."
            item.details.append("Passage le plus proche dans le texte officiel : « " + _truncate(qm.closest_passage, 500) + " »")
            _add_amend_details(item)
            return item
        item.verdict = "quote_mismatch"
        item.signal = "red"
        item.severity = "error"
        item.summary = "Le passage entre guillemets ne correspond PAS au contenu de cet article dans la source retrouvée."
        if qm.closest_passage:
            item.details.append("Contenu réel retrouvé pour cet article : « " + _truncate(qm.closest_passage, 600) + " »")
        elif item.source_excerpt:
            item.details.append("Extrait de la source retrouvée : « " + item.source_excerpt + " »")
        return item

    if doc_has_no_such_article and not doc_chunks:
        item.verdict = "not_found"
        item.signal = "red"
        item.severity = "error"
        item.summary = f"Article « {article} » introuvable dans « {item.resolved_document_name} » (texte bien indexé, mais ce numéro d'article n'y existe pas)."
        item.details.append("C'est un indice classique de référence inventée ou d'un numéro d'article d'un autre code. Vérifiez le numéro exact dans la table des matières du code.")
        return item

    if art_status in _STATUS_AMENDED or has_amend_graph:
        item.verdict = "amended"
        item.signal = "amber"
        item.severity = "warning"
        item.summary = "Article retrouvé dans le corpus, mais modifié par un texte ultérieur selon le graphe juridique : vérifiez la version en vigueur."
        _add_amend_details(item)
        return item

    item.verdict = "verified"
    item.signal = "green"
    item.severity = "ok"
    item.summary = f"Article retrouvé dans « {item.resolved_document_name or item.resolved_law_number} » (statut indexé : {art_status or 'non précisé'})."
    if item.source_status in ("unknown", ""):
        item.details.append("Statut de validité non renseigné dans les métadonnées — vérifiez l'absence d'abrogation récente au Journal Officiel avant dépôt.")
    if not quote:
        item.details.append("Aucun passage entre « … » associé à cette référence : seule l'existence et le statut de l'article ont été vérifiés, pas une citation littérale.")
    return item


def _add_amend_details(item: CiteCheckItem) -> None:
    mods = [r["label"] for r in item.related_instruments if r["kind"] == "Modification"]
    if mods:
        item.details.append("Texte(s) modificatif(s) référencé(s) : " + " ; ".join(mods[:3]))


async def authority_treatment(ctx: Any, reference: str, article: Optional[str] = None) -> AuthorityTreatmentReport:
    """Citator view of an instrument or article: validity, amendments, versions, case law."""
    ref = (reference or "").strip()
    m_art = _ART_RE.search(ref)
    if article is None and m_art:
        article = re.sub(r"\s+", "", m_art.group(1))
        ref_name = (ref[: m_art.start()] + " " + ref[m_art.end() :]).strip(" ,;")
        ref_name = re.sub(r"\b(?:du|de la|de l['’]|des|d['’])\s*$", "", ref_name, flags=re.IGNORECASE)
    else:
        ref_name = ref

    law_m = _LAW_NUM_RE.search(ref_name)
    law_number = re.sub(r"\s+", "", law_m.group(1).upper()) if law_m else ""
    hint = _clean_hint(ref_name.replace(law_m.group(0), "") if law_m else ref_name) or ref_name

    report = AuthorityTreatmentReport(reference=ref, article=article)
    graph = graph_store_for(ctx)
    docs = []
    if graph is not None:
        if law_number:
            docs = await graph.find_documents(law_number=law_number)
        if not docs and hint:
            docs = await graph.find_documents(name_hint=hint)
        if not docs and hint:
            all_docs = await graph.find_documents()
            ht = _distinctive_tokens(hint)
            docs = [d for d in all_docs if ht and ht <= _distinctive_tokens(d.name)] or [
                d for d in all_docs if ht and (ht & _distinctive_tokens(d.name))
            ]

    doc_chunks = await _retrieve_article_chunks(ctx, hint, article, _distinctive_tokens(hint), law_number, limit=16)
    primary = docs[0] if docs else None
    if primary is None and doc_chunks:
        c0 = doc_chunks[0]
        report.found = True
        report.document_name = c0.document_name
        report.law_number = c0.law_number or ""
        report.status = c0.status or "unknown"
        report.publication_date = c0.publication_date.isoformat() if c0.publication_date else None
        report.effective_date = c0.effective_date.isoformat() if c0.effective_date else None
        report.source_url = c0.url
        related, _, _ = await _graph_edges_info(ctx, type("DV", (), {"document_id": c0.document_id, "name": c0.document_name, "publication_date": report.publication_date})(), article, date.today().isoformat())
    else:
        related = []

    if primary is not None:
        report.found = True
        report.document_name = primary.name
        report.law_number = primary.law_number or ""
        report.status = primary.status or "unknown"
        report.publication_date = primary.publication_date
        report.effective_date = primary.effective_date
        report.source_url = primary.source_url
        related, has_repeal, has_amend = await _graph_edges_info(ctx, primary, article, date.today().isoformat())
        for r in related:
            if r["kind"] == "Abrogation":
                report.repealing_instruments.append(r)
            elif r["kind"] == "Modification":
                report.amending_instruments.append(r)

        if graph is not None:
            ht = _distinctive_tokens(primary.name)
            all_docs = await graph.find_documents()
            versions = []
            for d in all_docs:
                if d.document_id == primary.document_id:
                    continue
                dt = _distinctive_tokens(d.name)
                if (ht and ht & dt and len(ht & dt) >= max(1, len(ht) - 1)) or (primary.law_number and d.law_number == primary.law_number):
                    versions.append(
                        {
                            "document_id": d.document_id,
                            "name": d.name,
                            "law_number": d.law_number,
                            "status": d.status,
                            "publication_date": d.publication_date,
                            "effective_date": d.effective_date,
                            "source_url": d.source_url,
                        }
                    )
            versions.sort(key=lambda v: v.get("publication_date") or "", reverse=True)
            report.related_versions = versions[:8]

    if article and primary is not None:
        # Cross-referencing provisions from other instruments in retrieved chunks.
        for c in doc_chunks:
            if c.document_id != primary.document_id:
                report.related_provisions.append(chunk_authority_dict(c))

    case_q = f"jurisprudence {report.document_name or hint}" + (f" article {article}" if article else "")
    case_hits = await retrieve_case_law_only(ctx, case_q, limit=6)
    report.related_case_law = [chunk_authority_dict(c) for c in case_hits]

    if not report.found:
        report.summary = "Instrument non retrouvé dans le graphe juridique ni dans les extraits indexés. Vérifiez l'intitulé officiel ou le numéro de loi."
    elif report.repealing_instruments or report.status.lower() in _STATUS_REPEALED:
        report.summary = "Statut : ABROGÉ / rapporté. Ne l'utilisez pas comme fondement actuel sans texte transitoire expressément applicable."
    elif report.amending_instruments or report.status.lower() in _STATUS_AMENDED:
        report.summary = (
            f"Statut indexé : {report.status}. {len(report.amending_instruments)} texte(s) modificatif(s) référencé(s) — "
            "consultez la version consolidée en vigueur avant de citer un article."
        )
    else:
        report.summary = (
            f"Statut indexé : {report.status or 'non renseigné'}. Aucune abrogation directe n'est enregistrée dans le graphe juridique. "
            "Pour une plaidoirie, confirmez toujours la version en vigueur à la date des faits."
        )
    return report
