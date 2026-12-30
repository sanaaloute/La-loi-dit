"""Persistent, verifiable case memory ("mémoire d'affaire").

Unlike conversational summaries that fade or drift, case memory is a durable,
structured record tied to ONE case folder and ONE owner:

- Every fact, timeline event and deadline extracted from documents carries the
  ``doc_id``, document name and a VERBATIM quote verified to exist in that
  document's extracted text. LLM-proposed items whose quote cannot be found in
  the document are dropped (counted in ``extraction_stats["dropped_ungrounded"]``).
- Dates and calendar due dates are computed by deterministic code from dates
  actually present in the verified quote — never by LLM arithmetic.
- Distinction juridique fondamentale : ce qu'une pièce atteste matériellement
  (date de signature, clause, montant d'une quittance) vs ce qu'une partie
  allègue dans un courrier ou une lettre de licenciement (``status="allegue"``).
  Les déclarations faites par l'utilisateur dans le chat sont marquées
  ``status="allegue"`` et ``origin="chat"``.
- User-entered facts, deadlines, strategy notes and perspective survive every
  automatic refresh (``origin="user"`` is never wiped by extraction).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Optional

from backend.legal_intel.grounding import (
    compute_urgency,
    content_tokens,
    dedup_by_norm,
    extract_amounts,
    extract_dates,
    extract_deadline_candidates,
    guess_doc_category,
    normalize_for_quote,
    normalize_text,
    split_sentences,
    verify_quote,
)
from backend.legal_intel.schemas import (
    CaseConflict,
    CaseDeadline,
    CaseFact,
    CaseIssue,
    CaseMemory,
    CaseParty,
    EvidenceInventoryItem,
    TimelineEvent,
)
from backend.tools.legal_calculations import compute_deadline

logger = logging.getLogger(__name__)

_MIRROR_KEY = "case_memory_mirror"

_ALLOWED_PERSPECTIVES = {
    "indetermine",
    "demandeur",
    "defendeur",
    "salarie",
    "employeur",
    "prevenu",
    "partie_civile",
    "creancier",
    "debiteur",
    "bailleur",
    "locataire",
}

_PERSPECTIVE_LABELS_FR = {
    "indetermine": "Non précisé",
    "demandeur": "Demandeur (celui qui saisit le juge)",
    "defendeur": "Défendeur (celui que l'on poursuit)",
    "salarie": "Salarié(e)",
    "employeur": "Employeur",
    "prevenu": "Prévenu(e) (personne poursuivie pénalement)",
    "partie_civile": "Partie civile (victime qui se constitue partie civile)",
    "creancier": "Créancier (à qui l'on doit)",
    "debiteur": "Débiteur (celui qui doit)",
    "bailleur": "Bailleur (propriétaire loueur)",
    "locataire": "Locataire (preneur à bail)",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_id(*parts: Any) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _mirror(ctx: Any) -> dict[str, dict[str, Any]]:
    extras = getattr(ctx, "extras", None)
    if extras is None:
        return {}
    return extras.setdefault(_MIRROR_KEY, {})


def _mirror_key(user_id: str, folder_id: str) -> str:
    return f"{user_id}:{folder_id}"


def _refresh_dynamic(memory: CaseMemory) -> CaseMemory:
    """Recompute time-dependent fields (urgency) and stable ordering."""
    for d in memory.deadlines:
        d.status, d.days_left = compute_urgency(d.due_date)
    urgency_rank = {"depasse": 0, "urgent": 1, "proche": 2, "a_venir": 3, "date_depart_a_confirmer": 4}
    memory.deadlines.sort(key=lambda d: (urgency_rank.get(d.status, 5), d.due_date or "9999", d.label))
    memory.chronology.sort(key=lambda e: (e.date_iso is None, e.date_iso or "", e.date_label))
    return memory


async def load_case_memory(ctx: Any, user_id: str, folder_id: str, title: str = "") -> CaseMemory:
    """Load stored case memory (never raises; returns an empty memory if none)."""
    data: Optional[dict[str, Any]] = None
    store = getattr(ctx, "user_store", None)
    if store is not None and hasattr(store, "get_case_memory"):
        try:
            row = await store.get_case_memory(user_id, folder_id)
            if isinstance(row, dict) and isinstance(row.get("data"), dict):
                data = row["data"]
            elif isinstance(row, dict) and "folder_id" in row:
                data = row
        except Exception:
            logger.info("user_store case memory load failed; trying mirror", exc_info=True)
    if data is None:
        data = _mirror(ctx).get(_mirror_key(user_id, folder_id))
    if data:
        try:
            m = CaseMemory(**data)
            m.user_id = user_id
            m.folder_id = folder_id
            if title and not m.title:
                m.title = title
            return _refresh_dynamic(m)
        except Exception:
            logger.warning("stored case memory invalid; rebuilding", exc_info=True)
    return CaseMemory(folder_id=folder_id, user_id=user_id, title=title)


async def save_case_memory(ctx: Any, memory: CaseMemory) -> CaseMemory:
    memory.updated_at = _now_iso()
    memory.version = int(memory.version or 0) + 1
    payload = memory.model_dump(mode="json")
    _mirror(ctx)[_mirror_key(memory.user_id, memory.folder_id)] = payload
    store = getattr(ctx, "user_store", None)
    if store is not None and hasattr(store, "save_case_memory"):
        try:
            await store.save_case_memory(memory.user_id, memory.folder_id, payload)
        except Exception:
            logger.warning("user_store case memory save failed (mirror kept)", exc_info=True)
    return memory


def document_fingerprint(docs: list[dict[str, Any]]) -> str:
    raw = json.dumps(
        sorted((d.get("id", ""), int(d.get("char_count", 0)), int(d.get("size_bytes", 0))) for d in docs),
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def _event_significance(sentence: str) -> str:
    s = strip_accents_lower(sentence)
    if any(k in s for k in ("notification", "signification", "reception", "recu le", "a recu")):
        return "Point de départ possible d'un délai de recours ou de préavis — à confirmer par l'acte de notification."
    if any(k in s for k in ("licenci", "demission", "rupture", "preavis")):
        return "Rupture ou modification du contrat de travail."
    if any(k in s for k in ("audience", "comparaitre", "convocation", "assignation")):
        return "Acte ou audience de procédure."
    if any(k in s for k in ("jugement", "arret", "ordonnance", "condamne")):
        return "Décision juridictionnelle ou mesure contentieuse."
    if any(k in s for k in ("contrat", "bail", "signe", "convention")):
        return "Formation ou exécution d'un engagement contractuel."
    if any(k in s for k in ("paiement", "verse", "verser", "paye", "quittance", "fcfa", "cfa")):
        return "Fait financier (montant, paiement ou créance)."
    return ""


def strip_accents_lower(s: str) -> str:
    from backend.legal_intel.grounding import strip_accents

    return strip_accents(s.lower())


def _is_law_publication_date(sentence: str, date_start_rel: int) -> bool:
    s_low = sentence.lower()
    m = re.search(r"(?:loi|décret|decret|ordonnance)\s+n", s_low)
    if not m:
        return False
    du_match = re.search(r"\bdu\s+", s_low[m.end() :])
    if du_match:
        du_abs = m.end() + du_match.end()
        if abs(date_start_rel - du_abs) < 35:
            return True
    return False


def _what_doc_can_prove(category: str) -> str:
    return {
        "assignation": "Établit l'acte d'assignation, la date de signification et les prétentions adverses (vérifier l'original et le dossier d'huissier).",
        "convocation": "Établit la date, l'heure et le lieu de l'audience ou de la convocation (à confirmer sur l'acte original).",
        "jugement_decision": "Établit le contenu, la date et le dispositif de la décision juridictionnelle.",
        "licenciement_travail": "Établit la notification écrite de la rupture, sa date et les motifs allégués par l'employeur (ne prouve pas la vérité des motifs).",
        "mise_en_demeure": "Établit l'envoi d'une sommation de payer ou d'exécuter, sa date et le délai annoncé (vérifier la preuve de réception).",
        "requisitoire_poursuites": "Établit la teneur d'un acte de la procédure pénale ou du parquet.",
        "contrat": "Établit le texte des clauses, la date de conclusion et les signatures figurant sur le contrat.",
        "bail": "Établit les termes du bail, le montant du loyer, la durée et les conditions de résiliation.",
        "courrier_correspondance": "Établit ce qui a été écrit dans ce courrier à sa date (à corroborer par une preuve d'envoi/réception).",
        "facture_financier": "Établit le montant facturé ou payé mentionné sur le document.",
    }.get(category, "Contenu documentaire du dossier — force probante à apprécier par le juge.")


_FACT_INDICATORS = (
    "fcfa", "cfa", "francs", "salaire", "loyer", "contrat", "bail", "licenci", "demission",
    "preavis", "doit", "s'engage", "s’engage", "devra", "versera", "verse", "paye", "paiement",
    "reception", "reçu", "recu", "signe", "résiliation", "resiliation", "resilie", "mise en demeure",
    "convention", "clause", "livraison", "remboursement", "montant", "le ", "la ",
)


def _deterministic_extract(
    folder: dict[str, Any],
    docs: list[dict[str, Any]],
    texts: dict[str, str],
) -> tuple[list[CaseFact], list[TimelineEvent], list[CaseDeadline], list[EvidenceInventoryItem], list[CaseConflict], list[str]]:
    facts: list[CaseFact] = []
    events: list[TimelineEvent] = []
    deadlines: list[CaseDeadline] = []
    inventory: list[EvidenceInventoryItem] = []
    open_qs: list[str] = []

    scored_facts: list[tuple[float, CaseFact]] = []
    for d in docs:
        did = d["id"]
        dname = d["name"]
        text = (texts.get(did) or "").strip()
        if not text:
            continue
        cat, cat_label = guess_doc_category(dname, text)
        all_dates = extract_dates(text)
        date_range_label = ""
        if all_dates:
            iso_dates = sorted({x[0] for x in all_dates})
            date_range_label = iso_dates[0] if len(iso_dates) == 1 else f"{iso_dates[0]} → {iso_dates[-1]}"
        inventory.append(
            EvidenceInventoryItem(
                doc_id=did,
                name=dname,
                category=cat,
                category_label=cat_label,
                char_count=len(text),
                date_range_label=date_range_label,
                what_it_may_prove=_what_doc_can_prove(cat),
            )
        )

        sentences = split_sentences(text, max_len=380)
        # Facts with concrete legal/financial content, verbatim from the document.
        doc_facts_added = 0
        _assertion_markers = (
            " est ", " sont ", " montant", "fcfa", "cfa", "payable", "doit", "devra", "versé", "verse",
            "signé", "signe", "fixé", "fixe", "notif", "délai", "délais", "prévoit", "prevoit", "s'élève",
            "atteste", "dispose", "libérer", "contester",
        )
        for sent in sentences:
            if len(sent) < 55 or doc_facts_added >= 6:
                continue
            low = " " + sent.lower() + " "
            amounts = extract_amounts(sent)
            dates = extract_dates(sent)
            has_indicator = any(k in low for k in _FACT_INDICATORS[:-3])
            if not (amounts or dates or has_indicator) or not any(m in low for m in _assertion_markers):
                continue
            score = (3.0 if amounts else 0.0) + (2.0 if dates else 0.0) + (1.5 if any(w in low for w in ("doit", "s'engage", "devra", "clause", "article")) else 0.0)
            if not (45 <= len(sent) <= 340):
                score -= 0.5
            fid = _stable_id("fact", did, normalize_text(sent)[:120])
            status = "allegue" if cat in ("licenciement_travail", "mise_en_demeure") and any(w in low for w in ("faute", "incompétence", "incompetence", "abandon", "refus", "non-respect", "manquement")) else "etabli"
            scored_facts.append(
                (
                    score,
                    CaseFact(
                        id=fid,
                        text=sent[:340],
                        status=status,
                        origin="auto",
                        source_doc_id=did,
                        source_doc_name=dname,
                        source_quote=sent[:420],
                        created_at=_now_iso(),
                    ),
                )
            )
            doc_facts_added += 1

        # Chronology from dated sentences (excluding bare promulgation dates of cited laws).
        seen_doc_dates: set[tuple[str, str]] = set()
        for sent in sentences:
            if len(sent) < 18:
                continue
            s_dates = extract_dates(sent)
            if not s_dates:
                continue
            for iso, label, ds, _de in s_dates:
                if _is_law_publication_date(sent, ds) and len(s_dates) == 1:
                    continue
                dedup_k = (iso, normalize_text(sent)[:60])
                if dedup_k in seen_doc_dates:
                    continue
                seen_doc_dates.add(dedup_k)
                desc = sent[:240].rstrip()
                events.append(
                    TimelineEvent(
                        id=_stable_id("ev", did, iso, normalize_text(sent)[:70]),
                        date_iso=iso,
                        date_label=label,
                        description=desc,
                        source_doc_id=did,
                        source_doc_name=dname,
                        source_quote=sent[:450],
                        status="etabli",
                        origin="auto",
                        significance=_event_significance(sent),
                    )
                )
                if len(events) >= 120:
                    break
            if len(events) >= 120:
                break

        # Explicit deadline clauses.
        for cand in extract_deadline_candidates(text, doc_id=did, doc_name=dname):
            cid = _stable_id("dl", did, cand["label"], cand.get("due_date"), cand.get("duration_value"), cand["source_quote"][:70])
            deadlines.append(CaseDeadline(id=cid, origin="auto", **{k: v for k, v in cand.items() if k != "id"}))

    # Cross-document contradiction hints: same subject matter, incompatible FCFA
    # amounts (never compare a loyer amount to a deposit amount on the same day).
    conflicts: list[CaseConflict] = []
    amount_clauses: list[tuple[str, str, str, set[float], set[str], list[str]]] = []
    _SUBJ_STOP = {
        "montant", "montants", "somme", "fcfa", "francs", "cfa", "payable", "payer",
        "paye", "paiement", "verse", "verser", "versement", "fixe", "fixé", "fixée",
        "regle", "règle", "chaque", "mois", "mensuel", "date", "contrat",
    }
    for did, dname in ((d["id"], d["name"]) for d in docs):
        t = (texts.get(did) or "").strip()
        if not t:
            continue
        for sent in split_sentences(t, max_len=380):
            am = set(extract_amounts(sent))
            if not am or len(sent) < 20:
                continue
            subj_tokens = {
                w for w in normalize_text(sent).split()
                if len(w) >= 4 and w not in _SUBJ_STOP and not w.isdigit()
            }
            if not subj_tokens:
                continue
            s_dates = [d[0] for d in extract_dates(sent)]
            amount_clauses.append((did, dname, sent, am, subj_tokens, s_dates))

    seen_conflict_keys: set[tuple] = set()
    for i in range(len(amount_clauses)):
        if len(conflicts) >= 12:
            break
        did_a, name_a, qa, am_a, subj_a, dates_a = amount_clauses[i]
        for j in range(i + 1, len(amount_clauses)):
            did_b, name_b, qb, am_b, subj_b, dates_b = amount_clauses[j]
            if did_a == did_b:
                continue
            shared_subj = subj_a & subj_b
            if not shared_subj:
                continue
            shared_dates = set(dates_a) & set(dates_b)
            # Same explicit date OR strong subject overlap (loyer, salaire, préavis…).
            if not shared_dates and len(shared_subj) < 1:
                continue
            if am_a & am_b:
                continue
            ck = tuple(sorted((f"{did_a}|{qa[:60]}", f"{did_b}|{qb[:60]}")))
            if ck in seen_conflict_keys:
                continue
            seen_conflict_keys.add(ck)
            topic_words = ", ".join(sorted(shared_subj)[:3])
            when = f" pour la même date ({sorted(shared_dates)[0]})" if shared_dates else ""
            conflicts.append(
                CaseConflict(
                    topic=f"Montants différents concernant « {topic_words} »{when}",
                    doc_a_name=name_a,
                    quote_a=qa[:260],
                    doc_b_name=name_b,
                    quote_b=qb[:260],
                    note="Deux pièces distinctes mentionnent des montants différents sur un même objet. Vérifiez laquelle est l'original / le reçu probant avant de l'affirmer en audience.",
                )
            )

    deadlines = dedup_by_norm(deadlines, lambda x: f"{x.label}|{x.due_date}|{x.source_doc_id}|{x.duration_value}")
    for dl in deadlines:
        if dl.status == "date_depart_a_confirmer" and dl.duration_value:
            open_qs.append(
                f"Pour le délai « {dl.label} » mentionné dans « {dl.source_doc_name} », quelle est la date exacte de notification ou de réception de l'acte ?"
            )
    facts = [f for _s, f in sorted(scored_facts, key=lambda t: t[0], reverse=True)[:60]]
    return facts, events[:80], deadlines[:40], inventory, conflicts, open_qs[:6]


# ---------------------------------------------------------------------------
# LLM enrichment — every factual output is quote-verified before admission
# ---------------------------------------------------------------------------

_CASE_MEMORY_SYSTEM = """Tu es un juriste senior de procédure (Burkina Faso / OHADA) chargé de constituer la mémoire factuelle d'un dossier contentieux.

RÈGLES ABSOLUES — ZÉRO INVENTION :
- Tu ne rapportes QUE ce qui est explicitement écrit dans les pièces fournies.
- Pour CHAQUE fait, événement daté ou délai, tu copies dans "source_quote" un extrait LITTÉRAL de la pièce (20 à 380 caractères, sans aucun mot modifié, sans guillemets ajoutés, sans « ... »). Si tu ne peux pas citer un passage exact, n'inclus pas l'élément.
- "doc_id" doit être l'identifiant exact de la pièce fournie après PIÈCE id=.
- Pour une date : "date_iso" au format AAAA-MM-JJ correspond à une date réellement présente dans "source_quote".
- Pour un délai relatif (ex. « délai de 15 jours à compter de la notification ») : si la date de départ n'est pas écrite dans le passage, laisse "start_date" et "due_date" à null. Ne calcule JAMAIS une date de ton propre chef.
- ÉPISTÉMOLOGIE JURIDIQUE : une lettre de licenciement, une mise en demeure ou un courrier de partie adverse expose les ALLÉGATIONS de son auteur. Un grief allégué (« vous avez abandonné votre poste ») n'est PAS un fait établi : marque status="allegue". Marque status="etabli" uniquement pour ce que le document atteste matériellement (ex. date d'envoi, clause écrite, montant d'une facture/quittance, dispositif d'un jugement) ou pour un fait confirmé sans contestation par la pièce officielle.
- "perspective" : position probable du propriétaire du dossier si elle ressort clairement des pièces ("demandeur", "defendeur", "salarie", "employeur", "prevenu", "partie_civile", "creancier", "debiteur", "bailleur", "locataire", ou "indetermine" si incertain).
- "open_questions" : questions concrètes et ciblées à poser à l'utilisateur pour combler les manques du dossier (ex. date de notification manquante, pièce justificative absente, origine d'une différence entre deux pièces).
- "issues" : points juridiques / moyens en débat qui ressortent des pièces (3 à 6 maximum), avec la position favorable du dossier et la position adverse probable.
- Écris tous les textes libres en français clair. Réponds UNIQUEMENT par un objet JSON valide (sans balises markdown) de la forme :
{
  "perspective": "salarie",
  "parties": [{"name": "...", "role": "...", "notes": ""}],
  "facts": [{"text": "...", "status": "etabli|allegue", "doc_id": "...", "source_quote": "..."}],
  "chronology": [{"date_iso": "AAAA-MM-JJ", "description": "...", "significance": "", "doc_id": "...", "source_quote": "..."}],
  "deadlines": [{"label": "...", "duration_value": 15, "duration_unit": "days", "start_date": "AAAA-MM-JJ ou null", "doc_id": "...", "source_quote": "..."}],
  "issues": [{"title": "...", "our_position": "...", "opposing_position": "...", "legal_basis": ["..."]}],
  "open_questions": ["..."]
}"""


def _parse_json_obj(raw: str) -> Optional[dict[str, Any]]:
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        obj = json.loads(s[start : end + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _locate_quote(doc_id: str, quote: str, doc_texts: dict[str, str], doc_names: dict[str, str]) -> Optional[tuple[str, str, str]]:
    """Find which document actually contains ``quote`` (and the verbatim passage)."""
    if not quote or len(quote.strip()) < 12:
        return None
    order = []
    if doc_id in doc_texts:
        order.append(doc_id)
    order.extend(d for d in doc_texts if d != doc_id)
    for did in order:
        text = doc_texts[did]
        qm = verify_quote(quote, text)
        if qm.exact:
            return did, quote.strip(), did
        if qm.found and qm.closest_passage:
            # closest_passage is a real contiguous slice of the source text.
            passage = qm.closest_passage.strip()
            if passage and verify_quote(passage, text).found:
                return did, passage, did
    return None


async def _llm_enrich(
    llm: Any,
    folder: dict[str, Any],
    docs: list[dict[str, Any]],
    texts: dict[str, str],
) -> dict[str, Any]:
    stats = {"llm_ran": False, "dropped_ungrounded": 0}
    out: dict[str, Any] = {**stats, "facts": [], "chronology": [], "deadlines": [], "parties": [], "issues": [], "open_questions": [], "perspective": None}

    per_doc_budget = max(3500, min(9000, 26000 // max(1, len(docs))))
    blocks = []
    for d in docs:
        t = (texts.get(d["id"]) or "").strip()
        blocks.append(f'PIÈCE id="{d["id"]}" nom="{d["name"]}"\n{t[:per_doc_budget]}')
    user_prompt = (
        f"Dossier : {folder.get('name', '')}\n"
        f"Description donnée par l'utilisateur : {folder.get('description', '') or '(aucune)'}\n\n"
        + "\n\n".join(blocks)
    )
    try:
        raw = await llm.complete(_CASE_MEMORY_SYSTEM, user_prompt, max_tokens=4000, temperature=0.1)
    except Exception as exc:
        logger.info("case memory LLM enrichment failed: %s", exc)
        return out

    obj = _parse_json_obj(raw if isinstance(raw, str) else "")
    if obj is None:
        return out
    out["llm_ran"] = True

    doc_texts = {d["id"]: texts.get(d["id"], "") for d in docs}
    doc_names = {d["id"]: d["name"] for d in docs}

    def _loc(doc_id: Any, quote: Any) -> Optional[tuple[str, str, str]]:
        did = str(doc_id or "")
        q = str(quote or "")
        hit = _locate_quote(did, q, doc_texts, doc_names)
        if hit is None:
            out["dropped_ungrounded"] += 1
        return hit

    perspective = str(obj.get("perspective") or "indetermine").strip().lower()
    out["perspective"] = perspective if perspective in _ALLOWED_PERSPECTIVES else "indetermine"

    for p in (obj.get("parties") or [])[:12]:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()[:160]
        if len(name) >= 2:
            out["parties"].append(CaseParty(name=name, role=str(p.get("role") or "")[:120], notes=str(p.get("notes") or "")[:240]))

    for f in (obj.get("facts") or [])[:40]:
        if not isinstance(f, dict):
            continue
        text = " ".join(str(f.get("text") or "").split()).strip()
        if len(text) < 8:
            continue
        loc = _loc(f.get("doc_id"), f.get("source_quote"))
        if loc is None:
            continue
        real_doc_id, verbatim_quote, _ = loc
        st = f.get("status") if f.get("status") in ("etabli", "allegue") else "etabli"
        out["facts"].append(
            CaseFact(
                text=text[:380],
                status=st,
                origin="llm",
                source_doc_id=real_doc_id,
                source_doc_name=doc_names[real_doc_id],
                source_quote=verbatim_quote[:450],
                created_at=_now_iso(),
            )
        )

    for e in (obj.get("chronology") or [])[:40]:
        if not isinstance(e, dict):
            continue
        desc = " ".join(str(e.get("description") or "").split()).strip()
        if len(desc) < 6:
            continue
        loc = _loc(e.get("doc_id"), e.get("source_quote"))
        if loc is None:
            continue
        real_doc_id, verbatim_quote, _ = loc
        q_dates = extract_dates(verbatim_quote)
        if not q_dates:
            out["dropped_ungrounded"] += 1
            continue
        requested_iso = str(e.get("date_iso") or "")[:10]
        matched = next((d for d in q_dates if d[0] == requested_iso), q_dates[0])
        out["chronology"].append(
            TimelineEvent(
                date_iso=matched[0],
                date_label=matched[1],
                description=desc[:300],
                source_doc_id=real_doc_id,
                source_doc_name=doc_names[real_doc_id],
                source_quote=verbatim_quote[:450],
                status="allegue" if str(e.get("status")) == "allegue" else "etabli",
                origin="llm",
                significance=str(e.get("significance") or "")[:200] or _event_significance(verbatim_quote),
            )
        )

    for d in (obj.get("deadlines") or [])[:25]:
        if not isinstance(d, dict):
            continue
        label = " ".join(str(d.get("label") or "").split()).strip()
        if not label:
            continue
        loc = _loc(d.get("doc_id"), d.get("source_quote"))
        if loc is None:
            continue
        real_doc_id, verbatim_quote, _ = loc
        due_iso: Optional[str] = None
        start_iso: Optional[str] = None
        dur_val: Optional[int] = None
        dur_unit: Optional[str] = None
        method = "date_depart_manquante"

        # 1. Deterministic recomputation when duration is explicit in the quote.
        cands = extract_deadline_candidates(verbatim_quote)
        req_val = d.get("duration_value")
        matching = None
        if isinstance(req_val, (int, float)) and req_val > 0:
            matching = next((c for c in cands if c["duration_value"] == int(req_val)), None)
        if matching is None and cands:
            matching = cands[0]
        if matching is not None and matching.get("duration_value"):
            dur_val = int(matching["duration_value"])
            dur_unit = matching.get("duration_unit")
            # Only use an explicit start date if user/LLM start_date is one of quote's dates.
            s_dates = extract_dates(verbatim_quote)
            s_iso = [x[0] for x in s_dates]
            req_start = str(d.get("start_date") or "")[:10]
            start_iso = req_start if req_start in s_iso else matching.get("start_date")
            if start_iso and dur_unit in ("days", "weeks", "months"):
                try:
                    res = compute_deadline(start_iso, dur_val, dur_unit)  # type: ignore[arg-type]
                    due_iso = str(res.value)
                    method = "calculee"
                except Exception:
                    due_iso = None
        else:
            # 2. Explicit date in quote (never trust LLM ISO if absent from quote).
            q_dates = extract_dates(verbatim_quote)
            if q_dates:
                due_iso = q_dates[0][0]
                method = "date_fixe"
                m_det = next((c for c in cands if c.get("due_date") == due_iso), None)
                if m_det:
                    dur_val = m_det.get("duration_value")
                    dur_unit = m_det.get("duration_unit")
                    start_iso = m_det.get("start_date")

        notes = (
            "Échéance à date fixe relevée dans la pièce (vérifier la date de notification sur l'original)."
            if method == "date_fixe"
            else (
                "Calcul calendaire déterministe (date de départ + durée). Vérifiez le point de départ légal et le mode de compte des jours (ouvrables / francs / prorogation) dans le texte applicable."
                if method == "calculee"
                else "Durée indiquée dans la pièce sans date de départ certaine : confirmez la date de notification / réception."
            )
        )
        out["deadlines"].append(
            CaseDeadline(
                label=label[:220],
                due_date=due_iso,
                start_date=start_iso,
                duration_value=dur_val,
                duration_unit=dur_unit,
                source_text=verbatim_quote[:200],
                source_doc_id=real_doc_id,
                source_doc_name=doc_names[real_doc_id],
                source_quote=verbatim_quote[:450],
                method=method,
                origin="llm",
                notes=notes,
            )
        )

    for iss in (obj.get("issues") or [])[:8]:
        if not isinstance(iss, dict):
            continue
        title = " ".join(str(iss.get("title") or "").split()).strip()
        if len(title) < 5:
            continue
        out["issues"].append(
            CaseIssue(
                title=title[:200],
                our_position=str(iss.get("our_position") or "")[:500],
                opposing_position=str(iss.get("opposing_position") or "")[:500],
                legal_basis=[str(b)[:160] for b in (iss.get("legal_basis") or [])[:6] if str(b).strip()],
            )
        )

    for q in (obj.get("open_questions") or [])[:12]:
        qs = " ".join(str(q or "").split()).strip()
        if len(qs) >= 10:
            out["open_questions"].append(qs[:260])

    return out


async def build_or_refresh_case_memory(
    ctx: Any,
    user_id: str,
    folder: dict[str, Any],
    docs: list[dict[str, Any]],
    texts: dict[str, str],
    *,
    llm: Any = None,
    force: bool = False,
) -> CaseMemory:
    """Build or refresh the persistent case memory from folder documents."""
    folder_id = folder["id"]
    title = folder.get("name", "")
    existing = await load_case_memory(ctx, user_id, folder_id, title)
    existing.title = title or existing.title
    fp = document_fingerprint(docs)

    if (
        not force
        and existing.document_fingerprint == fp
        and existing.extraction_stats.get("completed")
    ):
        return _refresh_dynamic(existing)

    facts, events, deadlines, inventory, conflicts, det_questions = _deterministic_extract(folder, docs, texts)

    llm_res: dict[str, Any] = {
        "llm_ran": False, "dropped_ungrounded": 0, "facts": [], "chronology": [],
        "deadlines": [], "parties": [], "issues": [], "open_questions": [], "perspective": None,
    }
    if llm is not None and getattr(llm, "provider", "mock") != "mock" and docs:
        try:
            llm_res = await _llm_enrich(llm, folder, docs, texts)
        except Exception:
            logger.warning("case memory LLM enrichment error", exc_info=True)

    # Preserve user/chat facts & deadlines & manual events first (never wiped by auto refresh).
    keep_facts = [f for f in existing.facts if f.origin in ("user", "chat")]
    keep_events = [e for e in existing.chronology if e.origin == "user"]
    keep_deadlines = [d for d in existing.deadlines if d.origin == "user"]

    merged_facts = dedup_by_norm(
        [*keep_facts, *llm_res["facts"], *facts],
        lambda x: normalize_text(x.text)[:95],
    )[:100]
    merged_events = dedup_by_norm(
        [*keep_events, *llm_res["chronology"], *events],
        lambda x: f"{x.date_iso}|{normalize_text(x.description)[:55]}",
    )[:120]
    merged_deadlines = dedup_by_norm(
        [*keep_deadlines, *llm_res["deadlines"], *deadlines],
        lambda x: f"{x.label.lower()}|{x.due_date or ''}|{x.duration_value or ''}",
    )[:60]

    # Parties: dedup by normalized name, user/manual ones win on role edits.
    parties = dedup_by_norm([*existing.parties, *llm_res["parties"]], lambda x: x.name)[:20]

    # Issues: merge LLM issues with existing issues not regenerated (keep user positions).
    issues = llm_res["issues"] or []
    existing_issues = [i for i in existing.issues if normalize_text(i.title) not in {normalize_text(x.title) for x in issues}]
    issues = dedup_by_norm([*issues, *existing_issues], lambda x: x.title)[:12]

    open_questions = dedup_by_norm(
        [*det_questions, *llm_res["open_questions"], *existing.open_questions],
        lambda x: x,
    )[:14]

    # User-deleted auto items stay suppressed on subsequent refreshes.
    suppressed = set((existing.extraction_stats or {}).get("suppressed_keys") or [])

    def _item_key(kind: str, obj: Any) -> str:
        if kind == "fact":
            return f"fact:{normalize_text(obj.text)[:95]}"
        if kind == "chronology":
            return f"ev:{obj.date_iso}|{normalize_text(obj.description)[:55]}"
        if kind == "deadline":
            return f"dl:{obj.label.lower()}|{obj.due_date or ''}|{obj.duration_value or ''}"
        return ""

    merged_facts = [f for f in merged_facts if not (f.origin in ("auto", "llm") and _item_key("fact", f) in suppressed)]
    merged_events = [e for e in merged_events if not (e.origin in ("auto", "llm") and _item_key("chronology", e) in suppressed)]
    merged_deadlines = [d for d in merged_deadlines if not (d.origin in ("auto", "llm") and _item_key("deadline", d) in suppressed)]

    perspective = existing.perspective if existing.perspective != "indetermine" else (llm_res.get("perspective") or "indetermine")

    memory = CaseMemory(
        folder_id=folder_id,
        user_id=user_id,
        title=title,
        perspective=perspective,
        parties=parties,
        facts=merged_facts,
        chronology=merged_events,
        deadlines=merged_deadlines,
        issues=issues,
        evidence_index=inventory,
        conflicts=conflicts,
        open_questions=open_questions,
        strategy_notes=list(existing.strategy_notes),
        document_fingerprint=fp,
        extraction_stats={
            **dict(existing.extraction_stats or {}),
            "completed": True,
            "documents_processed": len(docs),
            "llm_ran": bool(llm_res["llm_ran"]),
            "dropped_ungrounded": int(llm_res["dropped_ungrounded"]),
            "deterministic_facts": len(facts),
            "deterministic_deadlines": len(deadlines),
        },
        version=existing.version or 1,
        updated_at=existing.updated_at,
    )
    return await save_case_memory(ctx, memory)


def _fact_status_label(status: str) -> str:
    return {
        "etabli": "attesté par pièce",
        "allegue": "allégué / non corroboré",
        "conteste": "contesté",
        "hypothese": "hypothèse",
    }.get(status, status)


def format_case_memory_block(memory: CaseMemory, max_chars: int = 4200) -> str:
    """Compact prompt block clearly separating proven vs alleged facts."""
    lines: list[str] = [
        f"DOSSIER : {memory.title or memory.folder_id}",
        f"Position du client dans l'affaire : {_PERSPECTIVE_LABELS_FR.get(memory.perspective, memory.perspective)}",
    ]
    if memory.parties:
        lines.append("Parties identifiées : " + " ; ".join(f"{p.name} ({p.role or 'rôle non précisé'})" for p in memory.parties[:10]))

    proven = [f for f in memory.facts if f.status == "etabli"][:12]
    alleged = [f for f in memory.facts if f.status == "allegue"][:8]
    other = [f for f in memory.facts if f.status not in ("etabli", "allegue")][:5]

    if proven:
        lines.append("Faits attestés par une pièce du dossier (source entre parenthèses) :")
        for f in proven:
            src = f" — pièce : {f.source_doc_name}" if f.source_doc_name else ""
            lines.append(f"- {f.text[:240]}{src}")

    if alleged:
        lines.append("Faits ALLÉGUÉS (affirmés par une partie ou par l'utilisateur, non établis comme vérité — ne pas présenter comme prouvés) :")
        for f in alleged:
            src = f" — source : {f.source_doc_name}" if f.source_doc_name else ""
            lines.append(f"- [{_fact_status_label(f.status)}] {f.text[:220]}{src}")

    for f in other:
        lines.append(f"- [{_fact_status_label(f.status)}] {f.text[:220]}")

    if memory.chronology:
        lines.append("Chronologie datée (extraite des pièces / déclarations) :")
        for e in memory.chronology[:20]:
            dstr = e.date_iso or e.date_label or "date non précisée"
            src = f" ({e.source_doc_name})" if e.source_doc_name else ""
            lines.append(f"- {dstr} : {e.description[:170]}{src}")

    if memory.deadlines:
        lines.append("Délais / échéances à surveiller :")
        for d in memory.deadlines[:10]:
            due = d.due_date or "date de départ à confirmer"
            extra = f" (J{d.days_left:+d})" if d.days_left is not None else ""
            lines.append(f"- {d.label} -> échéance : {due}{extra} [statut: {d.status}]")

    if memory.conflicts:
        lines.append("Divergences détectées entre pièces :")
        for c in memory.conflicts[:4]:
            lines.append(f"- {c.topic} : « {c.doc_a_name} » vs « {c.doc_b_name} »")

    if memory.open_questions:
        lines.append("Points non établis / questions à poser à l'utilisateur (ne JAMAIS inventer la réponse) :")
        for q in memory.open_questions[:8]:
            lines.append(f"- {q}")

    block = "\n".join(lines)
    if len(block) > max_chars:
        block = block[:max_chars].rsplit("\n", 1)[0]
    return block


async def absorb_chat_turn_into_case_memory(
    ctx: Any,
    user_id: str,
    folder_id: str,
    user_query: str,
) -> None:
    """Persist concrete case facts stated by the user during a linked chat turn.

    Deterministic and instant: user statements enter as ``allegue`` with
    ``origin="chat"`` (never promoted to proven facts). Never raises.
    """
    try:
        q = (user_query or "").strip()
        if not q or len(q) < 12:
            return
        memory = await load_case_memory(ctx, user_id, folder_id)
        existing_norm = {normalize_text(f.text)[:90] for f in memory.facts}
        added = 0
        for sent in split_sentences(q, max_len=320):
            if added >= 3:
                break
            low = sent.lower()
            # First-person / concrete case markers only.
            first_person = any(w in low for w in ("je ", "j'", "j’", "mon ", "ma ", "mes ", "m'", "m’", "me ", "moi"))
            concrete = bool(extract_dates(sent) or extract_amounts(sent)) or any(
                k in low for k in (
                    "licenci", "marié", "marie", "salari", "employeur", "locataire", "propriétaire",
                    "proprietaire", "prévenu", "prevenu", "assigné", "assigne", "convoqu", "mise en examen",
                    "condamné", "condamne", "contrat", "sarl", "entreprise", "bail", "loyer", "salaire",
                )
            )
            if not (first_person and concrete and len(sent) >= 20):
                continue
            nk = normalize_text(sent)[:90]
            if not nk or nk in existing_norm:
                continue
            existing_norm.add(nk)
            fact_text = re.split(
                r",\s*(?:quels?|quelles?|que\s|est-ce|comment)\b",
                sent,
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0].strip(" ?.,;:")
            if len(fact_text) < 15:
                fact_text = sent[:300]
            memory.facts.append(
                CaseFact(
                    text=fact_text[:300],
                    status="allegue",
                    origin="chat",
                    source_doc_id="",
                    source_doc_name="Déclaration de l'utilisateur en discussion",
                    source_quote=sent[:320],
                    created_at=_now_iso(),
                )
            )
            added += 1

            # Add date-bearing user statements to the chronology as user-attributed.
            for iso, label, _s, _e in extract_dates(sent)[:2]:
                ek = (iso, normalize_text(sent)[:55])
                if any(e.date_iso == ek[0] and normalize_text(e.description)[:55] == ek[1] for e in memory.chronology):
                    continue
                memory.chronology.append(
                    TimelineEvent(
                        date_iso=iso,
                        date_label=label,
                        description=sent[:240],
                        source_doc_name="Déclaration de l'utilisateur en discussion",
                        source_quote=sent[:320],
                        status="allegue",
                        origin="chat",
                        significance="Déclaré par l'utilisateur en discussion — à corroborer par une pièce si possible.",
                    )
                )
        if added:
            await save_case_memory(ctx, memory)
    except Exception:
        logger.info("absorb_chat_turn_into_case_memory failed", exc_info=True)


__all__ = [
    "CaseMemory",
    "load_case_memory",
    "save_case_memory",
    "build_or_refresh_case_memory",
    "format_case_memory_block",
    "absorb_chat_turn_into_case_memory",
    "document_fingerprint",
]
