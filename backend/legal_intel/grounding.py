"""Deterministic grounding primitives shared by every legal-intelligence feature.

Everything in this module is pure stdlib code: quote verification against source
text, French date extraction, deadline extraction and deterministic calendar
computation, cross-document contradiction hints, and document categorisation.
No LLM output is ever trusted as a fact here — facts and deadlines enter the
system only with a verbatim quote found in a real document.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Optional

from backend.tools.date_tool import parse_fr_date
from backend.tools.legal_calculations import DurationUnit, compute_deadline

_FR_MONTHS_RE = (
    r"janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|"
    r"septembre|octobre|novembre|décembre|decembre"
)

_DATE_PATTERNS = [
    re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{2,4})\b"),
    re.compile(rf"\b(\d{{1,2}})(?:er)?\s+({_FR_MONTHS_RE})\s+(\d{{4}})\b", re.IGNORECASE),
    re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b"),
]

_AMOUNT_RE = re.compile(
    r"\b(\d[\d\s]{1,14}(?:[.,]\d{1,2})?)\s*(?:FCFA|F\s*CFA|CFA|francs?\s*CFA)\b",
    re.IGNORECASE,
)


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def normalize_text(text: str) -> str:
    """Case/accent-folded alphanumeric token string for overlap scoring."""
    decomposed = strip_accents(unicodedata.normalize("NFKC", text or "").casefold())
    tokens = re.findall(r"[a-z0-9]+", decomposed)
    stop = {
        "le", "la", "les", "un", "une", "des", "de", "du", "d", "l", "et", "ou",
        "en", "dans", "pour", "sur", "avec", "au", "aux", "a", "est", "sont",
        "que", "qui", "qu", "ce", "cette", "ces", "son", "sa", "ses", "par",
        "ne", "pas", "plus", "se", "je", "il", "elle", "on", "nous", "vous",
        "leur", "leurs", "tout", "toute", "tous", "très", "tres", "the", "of",
    }
    return " ".join(t for t in tokens if t not in stop and len(t) > 1)


def content_tokens(text: str) -> set[str]:
    return set(normalize_text(text).split())


def normalize_for_quote(text: str) -> str:
    """Normalisation preserving meaning for verbatim-quote verification.

    Repairs PDF hyphenation across line breaks, unifies typographic apostrophes,
    quotes and dashes, collapses whitespace, and casefolds (case differences do
    not change the wording of a legal citation).
    """
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"([A-Za-zÀ-ÿ])[-\u00ad][ \t]*\n[ \t]*([A-Za-zÀ-ÿ])", r"\1\2", s)
    s = re.sub(r"\n[ \t]*", " ", s)
    s = s.replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    s = s.replace("«", " ").replace("»", " ").replace("“", '"').replace("”", '"')
    s = re.sub(r"[–—]", "-", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().casefold()


@dataclass
class QuoteMatch:
    found: bool
    exact: bool
    ratio: float
    closest_passage: str


def verify_quote(quote: str, source_text: str) -> QuoteMatch:
    """Verify that ``quote`` appears verbatim in ``source_text``.

    Falls back to a word-window similarity ratio so near-quotes (minor wording
    edits) are distinguished from invented quotes, and always returns the
    closest real passage of the source so callers can show the true text.
    """
    cleaned_quote = (quote or "").strip().strip("«»\"'“” ").strip()
    if not cleaned_quote or not source_text:
        return QuoteMatch(False, False, 0.0, "")

    raw_source = re.sub(r"\s+", " ", source_text).strip()
    q_norm = normalize_for_quote(cleaned_quote)
    s_norm = normalize_for_quote(source_text)
    if len(q_norm) < 4:
        return QuoteMatch(False, False, 0.0, "")
    pos = s_norm.find(q_norm)
    if pos >= 0:
        end_pos = pos + len(q_norm)
        start_ratio = pos / max(1, len(s_norm))
        end_ratio = end_pos / max(1, len(s_norm))
        s_start = int(start_ratio * len(raw_source))
        s_end = min(len(raw_source), int(end_ratio * len(raw_source)) + 40)
        return QuoteMatch(True, True, 1.0, raw_source[s_start:s_end].strip())

    q_words = q_norm.split()
    if len(q_words) < 3:
        return QuoteMatch(q_norm in s_norm, q_norm in s_norm, 1.0 if q_norm in s_norm else 0.0, "")

    s_words = s_norm.split()
    target = len(q_words)
    if len(s_words) <= target:
        ratio = difflib.SequenceMatcher(None, q_words, s_words).ratio()
        return QuoteMatch(ratio >= 0.9, False, round(ratio, 3), raw_source[:600])

    # Anchor on distinctive early/late words to narrow candidate windows.
    anchor_words = list(dict.fromkeys(q_words[:4] + q_words[-4:]))
    positions: set[int] = set()
    for aw in anchor_words:
        for m in re.finditer(rf"(?:^|\s){re.escape(aw)}(?:\s|$)", s_norm):
            approx_word_idx = s_norm.count(" ", 0, m.start())
            positions.add(approx_word_idx)
    candidate_starts = {0, max(0, len(s_words) - target)}
    for p in positions:
        for offset in range(-target, 2):
            st = p + offset
            if 0 <= st <= len(s_words) - target:
                candidate_starts.add(st)
                break

    best_ratio = 0.0
    best_start = 0
    for st in sorted(candidate_starts):
        window = s_words[st : st + target]
        r = difflib.SequenceMatcher(None, q_words, window, autojunk=False).ratio()
        if r > best_ratio:
            best_ratio = r
            best_start = st

    best_raw_start = 0
    best_raw_end = len(raw_source)
    w_iter = 0
    start_char = 0
    end_char = len(raw_source)
    for m in re.finditer(r"\S+", raw_source):
        if w_iter == best_start:
            start_char = m.start()
        if w_iter == best_start + target:
            end_char = m.start()
            break
        w_iter += 1
    else:
        end_char = len(raw_source)
    best_raw_start, best_raw_end = start_char, end_char
    passage = raw_source[max(0, best_raw_start - 20) : min(len(raw_source), best_raw_end + 20)].strip()
    found = best_ratio >= 0.9
    return QuoteMatch(found, False, round(best_ratio, 3), passage)


def split_sentences(text: str, max_len: int = 420) -> list[str]:
    """Split text into sentence-like segments with clean whitespace."""
    if not text:
        return []
    cleaned = re.sub(r"[ \t]+", " ", text.replace("\r", "\n"))
    raw_parts = re.split(r"(?<=[.!?…])\s+|\n{1,}", cleaned)
    out: list[str] = []
    for part in raw_parts:
        p = " ".join(part.split()).strip(" -•\t")
        if not p:
            continue
        if len(p) > max_len:
            sub = re.split(r"(?<=,)\s+|(?<=;)\s+", p)
            buf = ""
            for chunk in sub:
                if buf and len(buf) + len(chunk) + 1 > max_len:
                    out.append(buf.strip())
                    buf = chunk
                else:
                    buf = f"{buf} {chunk}".strip()
            if buf.strip():
                out.append(buf.strip())
        else:
            out.append(p)
    return out


def _valid_date(y: int, m: int, d: int) -> Optional[date]:
    if y < 100:
        y += 2000 if y < 30 else 1900
    try:
        return date(y, m, d)
    except ValueError:
        return None


def extract_dates(text: str) -> list[tuple[str, str, int, int]]:
    """Return ``(iso_date, matched_label, start, end)`` sorted by position."""
    found: list[tuple[str, str, int, int]] = []
    for idx, pat in enumerate(_DATE_PATTERNS):
        for m in pat.finditer(text or ""):
            try:
                if idx == 0:
                    d = _valid_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                elif idx == 1:
                    iso_m = {
                        "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4,
                        "mai": 5, "juin": 6, "juillet": 7, "août": 8, "aout": 8,
                        "septembre": 9, "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
                    }[m.group(2).lower()]
                    d = _valid_date(int(m.group(3)), iso_m, int(m.group(1)))
                else:
                    d = _valid_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except Exception:
                d = None
            if d is not None:
                found.append((d.isoformat(), m.group(0), m.start(), m.end()))
    found.sort(key=lambda t: t[2])
    deduped: list[tuple[str, str, int, int]] = []
    for item in found:
        if any(abs(item[2] - prev[2]) < 3 for prev in deduped):
            continue
        deduped.append(item)
    return deduped


def parse_iso_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date()
    except Exception:
        try:
            return parse_fr_date(value)
        except Exception:
            return None


def compute_urgency(due_date_iso: Optional[str], today: Optional[date] = None) -> tuple[str, Optional[int]]:
    """Deadline urgency bucket computed deterministically against ``today``."""
    d = parse_iso_date(due_date_iso)
    if d is None:
        return "date_depart_a_confirmer", None
    ref = today or date.today()
    days = (d - ref).days
    if days < 0:
        return "depasse", days
    if days <= 7:
        return "urgent", days
    if days <= 30:
        return "proche", days
    return "a_venir", days


_DURATION_UNIT_MAP = {
    "jour": "days",
    "jours": "days",
    "jour ouvrable": "days",
    "jours ouvrables": "days",
    "semaine": "weeks",
    "semaines": "weeks",
    "mois": "months",
}

_DURATION_RE = re.compile(
    r"(?:délai\s+(?:de|d['’]\s*(?:au\s+moins\s+)?)\s*|dans\s+(?:un\s+délai\s+de\s+|les\s+)?|d['’]ici\s+)"
    r"(\d{1,3})\s*(jours?(?:\s+ouvrables?)?|semaines?|mois)\b",
    re.IGNORECASE,
)
_AT_LATEST_RE = re.compile(
    r"(?:au\s+plus\s+tard\s+(?:le\s+)?|avant\s+le\s+|à\s+la\s+date\s+du\s+)"
    r"((?:\d{1,2}[/.]\d{1,2}[/.]\d{2,4})|(?:\d{1,2}(?:er)?\s+(?:" + _FR_MONTHS_RE + r")\s+\d{4}))",
    re.IGNORECASE,
)


def _extractive_context_sentence(text: str, span_start: int, span_end: int) -> str:
    left = max(text.rfind(".", 0, span_start), text.rfind("\n", 0, span_start))
    start = max(0, left + 1)
    right_candidates = [i for i in (text.find(".", span_end), text.find("\n", span_end)) if i != -1]
    end = min(right_candidates) + 1 if right_candidates else min(len(text), span_end + 300)
    snippet = " ".join(text[start:end].split()).strip()
    if len(snippet) > 480:
        snippet = snippet[:477].rsplit(" ", 1)[0].rstrip(" ,;:")
    return snippet or " ".join(text[span_start:span_end].split())


def extract_deadline_candidates(
    text: str,
    *,
    doc_id: str = "",
    doc_name: str = "",
    today: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Deterministic extraction of explicit deadline clauses with verbatim quotes.

    Never guesses a due date: a relative duration only produces a calendar due
    date when an explicit start date is present in the same sentence; otherwise
    ``due_date`` is None and status is ``date_depart_a_confirmer``.
    """
    results: list[dict[str, Any]] = []
    seen_keys: set[tuple] = set()

    def _add(label: str, due_iso: Optional[str], start_iso: Optional[str], value: Optional[int], unit: Optional[str], quote: str, is_fixed: bool) -> None:
        status, days_left = compute_urgency(due_iso, today)
        key = (label.strip().lower()[:60], due_iso, value, unit)
        if key in seen_keys:
            return
        seen_keys.add(key)
        if due_iso:
            method = "date_fixe" if is_fixed else "calculee"
        else:
            method = "date_depart_manquante"
        results.append(
            {
                "id": "",
                "label": label[:220],
                "due_date": due_iso,
                "start_date": start_iso,
                "duration_value": value,
                "duration_unit": unit,
                "source_text": quote,
                "source_doc_id": doc_id,
                "source_doc_name": doc_name,
                "source_quote": quote,
                "status": status,
                "days_left": days_left,
                "method": method,
                "notes": (
                    "Calcul calendaire à partir de la date indiquée dans le document. Vérifiez le point de départ légal et le mode de compte (jours francs / ouvrables / prorogation si jour férié) dans le texte applicable."
                    if due_iso and not is_fixed
                    else (
                        "Échéance exprimée explicitement par une date dans le document. Vérifiez la date de notification / signification sur l'original."
                        if is_fixed
                        else "Le texte fixe une durée mais ne précise pas la date de départ dans la phrase : confirmez la date de notification ou de réception pour calculer l'échéance exacte."
                    )
                ),
            }
        )

    for m in _AT_LATEST_RE.finditer(text or ""):
        dates = extract_dates(m.group(1))
        if not dates:
            continue
        due_iso = dates[0][0]
        quote = _extractive_context_sentence(text, m.start(), m.end())
        label = f"Échéance fixée au {dates[0][1]}"
        _add(label, due_iso, None, None, None, quote, True)

    for m in _DURATION_RE.finditer(text or ""):
        value = int(m.group(1))
        raw_unit = strip_accents(m.group(2).lower().strip())
        ouvrable = "ouvrable" in raw_unit
        if raw_unit.startswith("jour"):
            unit = "days"
            unit_fr = f"jours{' ouvrables' if ouvrable else ''}"
        elif raw_unit.startswith("semaine"):
            unit = "weeks"
            unit_fr = "semaines"
        elif raw_unit.startswith("mois"):
            unit = "months"
            unit_fr = "mois"
        else:
            continue

        quote = _extractive_context_sentence(text, m.start(), m.end())
        seg_start = max(text.rfind(".", 0, m.start()), text.rfind("\n", 0, m.start())) + 1
        norm_offset = max(0, m.start() - seg_start)
        sentence_dates = extract_dates(quote)
        start_iso: Optional[str] = None
        due_iso: Optional[str] = None
        if sentence_dates:
            following_dates = [d for d in sentence_dates if d[2] > norm_offset]
            chosen = following_dates[0] if following_dates else sentence_dates[-1]
            start_iso = chosen[0]
            try:
                res = compute_deadline(start_iso, value, unit)  # type: ignore[arg-type]
                due_iso = str(res.value)
            except Exception:
                due_iso = None
        _add(f"Délai de {value} {unit_fr}", due_iso, start_iso, value, unit, quote, False)
    return results[:30]


def extract_amounts(text: str) -> list[float]:
    amounts: list[float] = []
    for m in _AMOUNT_RE.finditer(text or ""):
        raw = re.sub(r"\s+", "", m.group(1)).replace(",", ".")
        try:
            amounts.append(float(raw))
        except ValueError:
            continue
    return amounts


_DOC_CATEGORY_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("assignation", "Assignation en justice", ("assignation", "assigné", "huissier", "tribunal de", "à comparaître", "comparaître")),
    ("convocation", "Convocation / citation à audience", ("convocation", "convoqué", "citation directe", "audience du", "se présenter")),
    ("jugement_decision", "Jugement / décision de justice", ("jugement", "arrêt", "ordonnance", "par ces motifs", "le tribunal", "condamne")),
    ("licenciement_travail", "Licenciement / rupture du contrat de travail", ("licenciement", "licencié", "rupture du contrat de travail", "lettre de licenciement", "préavis")),
    ("mise_en_demeure", "Mise en demeure / sommation", ("mise en demeure", "sommation", "somme de", "mise en demeure de payer")),
    ("requisitoire_poursuites", "Acte du parquet / procédure pénale", ("réquisitoire", "procureur du faso", "parquet", "juge d'instruction", "mise en examen")),
    ("contrat", "Contrat / convention", ("contrat", "convention", "les parties", "article 1")),
    ("bail", "Bail / location", ("bail", "loyer", "bailleur", "locataire", "précaire")),
    ("courrier_correspondance", "Courrier / correspondance", ("objet :", "madame, monsieur", "veuillez agréer", "courrier")),
    ("facture_financier", "Facture / justificatif financier", ("facture", "montant ttc", "montant ht", "reçu", "quittance")),
]


def guess_doc_category(name: str, text_sample: str) -> tuple[str, str]:
    haystack = f"{name}\n{(text_sample or '')[:4000]}".lower()
    best = ("autre", "Pièce / document du dossier", 0)
    for slug, label, keywords in _DOC_CATEGORY_RULES:
        score = sum(2 if kw in (name or "").lower() else 1 for kw in keywords if kw in haystack)
        if score > best[2]:
            best = (slug, label, score)
    return best[0], best[1]


def dedup_by_norm(items: list[Any], key_fn) -> list[Any]:
    seen: set[str] = set()
    out: list[Any] = []
    for item in items:
        k = normalize_text(key_fn(item))[:120]
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(item)
    return out


__all__ = [
    "QuoteMatch",
    "strip_accents",
    "normalize_text",
    "content_tokens",
    "normalize_for_quote",
    "verify_quote",
    "split_sentences",
    "extract_dates",
    "parse_iso_date",
    "compute_urgency",
    "extract_deadline_candidates",
    "extract_amounts",
    "guess_doc_category",
    "dedup_by_norm",
    "DurationUnit",
]
