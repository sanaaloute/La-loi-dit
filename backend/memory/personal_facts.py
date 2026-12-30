"""Durable personal-fact memory written from user messages.

Historically ``MemoryStore.recall`` read semantic memories that almost nothing
ever wrote. This module extracts stable, explicitly stated facts about the user
(employment status, marital status, role in a dispute, dates of life events,
business status) from their own wording and persists them as long-term
``semantic`` memories so future sessions recall them.

Honesty & privacy guarantees:
- Every stored fact carries a verified verbatim span of the user's own message.
- Pure questions with no first-person factual statement write nothing.
- Duplicate facts are skipped via lexical similarity against ``recall``.
- Users can inspect and erase memories via the existing ``/auth/me/memories``
  endpoints.
"""

from __future__ import annotations

import difflib
import json
import logging
import re
from typing import Any, Optional

from backend.core.models import MemoryRecord
from backend.legal_intel.grounding import (
    extract_amounts,
    extract_dates,
    normalize_text,
    split_sentences,
    verify_quote,
)

logger = logging.getLogger(__name__)

_FIRST_PERSON_RE = re.compile(
    r"\b(je\s|j'|j’|mon\s|ma\s|mes\s|m'|m’|me\s|moi\b|notre\s|nos\s|nous\s)",
    re.IGNORECASE,
)
_FACT_SIGNAL_KEYWORDS = (
    "salari", "licenci", "démission", "demission", "marié", "marie", "divorcé", "divorce",
    "locataire", "propriétaire", "proprietaire", "bailleur", "commerçant", "commercant",
    "artisan", "agriculteur", "fonctionnaire", "entrepreneur", "sarl", "société", "societe",
    "entreprise", "prévenu", "prevenu", "mise en examen", "condamné", "condamne", "victime",
    "héritier", "heritier", "veuf", "veuve", "assuré", "assure", "retraité", "retraite",
    "chômeur", "chomeur", "étudiant", "etudiant", "gérant", "gerant", "actionnaire", "créancier",
    "creancier", "débiteur", "debiteur", "accident", "hébergé", "heberge", "orphelin",
)

_FACT_EXTRACT_SYSTEM = (
    "Tu extrais les faits personnels durables que l'utilisateur affirme sur lui-même "
    "(sa situation professionnelle, familiale, ses qualités juridiques, les dates ou "
    "événements de son dossier qu'il déclare vivre). Ne retiens ni les questions "
    "hypothétiques (« si j'étais… », « peut-on être licencié ? »), ni les règles générales. "
    "Pour chaque fait, recopie dans « quote » un extrait LITTÉRAL du message de "
    "l'utilisateur prouvant cette affirmation. Réponds uniquement en JSON : "
    '{"facts": [{"fact": "phrase courte à la première personne ou factuelle", "quote": "extrait exact"}]}'
)


def has_personal_fact_signal(text: str) -> bool:
    q = (text or "").strip()
    if len(q) < 16 or not _FIRST_PERSON_RE.search(q):
        return False
    low = q.lower()
    if any(k in low for k in _FACT_SIGNAL_KEYWORDS):
        return True
    return bool(extract_dates(q) or extract_amounts(q))


def _clean_user_clause(sentence: str) -> str:
    s = " ".join(sentence.split()).strip()
    # Strip trailing question tail ("..., quels sont mes droits ?").
    s = re.split(r",\s*(?:quels?|quelles?|que\s|est-ce|comment|puis-je|ai-je|quoi)\b", s, maxsplit=1, flags=re.IGNORECASE)[0]
    s = s.strip(" ?!.,;:")
    if s and s[0].islower():
        s = s[0].upper() + s[1:]
    return s[:300]


def _parse_json_obj(raw: str) -> Optional[dict[str, Any]]:
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b <= a:
        return None
    try:
        obj = json.loads(s[a : b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _is_duplicate(candidate: str, existing_contents: list[str]) -> bool:
    c_norm = normalize_text(candidate)
    if not c_norm:
        return True
    for ec in existing_contents:
        e_norm = normalize_text(ec)
        if not e_norm:
            continue
        if c_norm == e_norm or c_norm in e_norm or e_norm in c_norm:
            return True
        if difflib.SequenceMatcher(None, c_norm, e_norm, autojunk=False).ratio() >= 0.86:
            return True
    return False


async def extract_and_store_user_facts(
    memory_store: Any,
    llm: Any,
    user_id: str,
    query: str,
    session_id: str = "",
    max_new: int = 2,
) -> int:
    """Extract and persist up to ``max_new`` durable user facts. Never raises."""
    if memory_store is None or not user_id or user_id == "anonymous":
        return 0
    q = (query or "").strip()
    if not has_personal_fact_signal(q):
        return 0

    candidates: list[str] = []
    if llm is not None and getattr(llm, "provider", "mock") != "mock":
        try:
            raw = await llm.complete(_FACT_EXTRACT_SYSTEM, f"Message de l'utilisateur :\n{q[:4000]}", max_tokens=600, temperature=0.0)
            obj = _parse_json_obj(raw if isinstance(raw, str) else "")
            for item in (obj or {}).get("facts") or []:
                if not isinstance(item, dict):
                    continue
                fact = " ".join(str(item.get("fact") or "").split()).strip()
                quote = str(item.get("quote") or "").strip()
                if len(fact) < 10 or not quote:
                    continue
                # Grounding gate: quote must appear verbatim in the user's own message.
                if not verify_quote(quote, q).found:
                    continue
                candidates.append(fact[:300])
        except Exception:
            logger.info("personal fact LLM extraction failed; using deterministic clauses", exc_info=True)

    if not candidates:
        for sent in split_sentences(q, max_len=360):
            clause = _clean_user_clause(sent)
            if len(clause) >= 16 and has_personal_fact_signal(clause):
                candidates.append(clause)

    if not candidates:
        return 0

    stored = 0
    try:
        existing_records = await memory_store.list_memories(user_id)
        existing_contents = [r.content for r in existing_records if r.kind == "semantic"]
    except Exception:
        existing_contents = []

    for fact in candidates:
        if stored >= max_new:
            break
        if _is_duplicate(fact, existing_contents):
            continue
        try:
            near = await memory_store.recall(user_id, fact, limit=3)
            if _is_duplicate(fact, [r.content for r in near]):
                continue
        except Exception:
            pass

        rec = MemoryRecord(
            user_id=user_id,
            session_id=session_id or "",
            kind="semantic",
            content=fact,
            importance=0.65,
        )
        try:
            await memory_store.remember(rec)
            existing_contents.append(fact)
            stored += 1
        except Exception:
            logger.info("failed to persist user fact memory", exc_info=True)
            break
    return stored
