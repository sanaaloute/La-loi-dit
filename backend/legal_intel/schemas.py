"""Pydantic contracts for legal reasoning, citator, case memory and case prep."""

from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from backend.core.models import SupportLevel


def _id() -> str:
    return uuid.uuid4().hex


# ---------------------------------------------------------------------------
# Structured legal reasoning chain (IRAC / subsomption + contre-arguments)
# ---------------------------------------------------------------------------


class ReasoningIssue(BaseModel):
    title: str
    legal_question: str = ""
    rule_indices: list[int] = Field(default_factory=list)  # 1-based evidence indices
    rules_summary: str = ""
    subsumption: str = ""  # application of the rule to the facts (rule -> fact -> conclusion)
    opposing_argument: str = ""
    rebuttal: str = ""
    risk_level: Literal["favorable", "equilibre", "defavorable", "incertain"] = "incertain"
    risk_note: str = ""
    missing_facts: list[str] = Field(default_factory=list)


class LegalReasoningChain(BaseModel):
    method: str = "Méthode juridique (qualification -> fondement -> subsomption -> contradiction -> conclusion)"
    qualification: str = ""
    competence_and_burden: str = ""
    hierarchy_notes: list[str] = Field(default_factory=list)
    issues: list[ReasoningIssue] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    evidence_labels: list[str] = Field(default_factory=list)  # index i -> evidence_labels[i-1]
    source: Literal["llm", "heuristic"] = "heuristic"


# ---------------------------------------------------------------------------
# Persistent case memory ("mémoire d'affaire")
# ---------------------------------------------------------------------------

FactStatus = Literal["etabli", "allegue", "conteste", "hypothese"]
FactOrigin = Literal["auto", "user", "chat", "llm"]


class CaseParty(BaseModel):
    id: str = Field(default_factory=_id)
    name: str
    role: str = ""
    notes: str = ""


class CaseFact(BaseModel):
    id: str = Field(default_factory=_id)
    text: str
    status: FactStatus = "etabli"
    origin: FactOrigin = "auto"
    source_doc_id: str = ""
    source_doc_name: str = ""
    source_quote: str = ""
    created_at: str = ""


class TimelineEvent(BaseModel):
    id: str = Field(default_factory=_id)
    date_iso: Optional[str] = None
    date_label: str = ""
    description: str
    source_doc_id: str = ""
    source_doc_name: str = ""
    source_quote: str = ""
    status: FactStatus = "etabli"
    origin: FactOrigin = "auto"
    significance: str = ""


class CaseDeadline(BaseModel):
    id: str = Field(default_factory=_id)
    label: str
    due_date: Optional[str] = None
    start_date: Optional[str] = None
    duration_value: Optional[int] = None
    duration_unit: Optional[str] = None  # days | weeks | months
    source_text: str = ""
    source_doc_id: str = ""
    source_doc_name: str = ""
    source_quote: str = ""
    status: str = "date_depart_a_confirmer"  # a_venir | urgent | proche | depasse | date_depart_a_confirmer
    days_left: Optional[int] = None
    method: str = "calculee"  # date_fixe | calculee | date_depart_manquante | manuel
    origin: FactOrigin = "auto"
    notes: str = ""


class CaseIssue(BaseModel):
    id: str = Field(default_factory=_id)
    title: str
    our_position: str = ""
    opposing_position: str = ""
    legal_basis: list[str] = Field(default_factory=list)


class EvidenceInventoryItem(BaseModel):
    doc_id: str
    name: str
    category: str = "autre"
    category_label: str = ""
    char_count: int = 0
    date_range_label: str = ""
    what_it_may_prove: str = ""


class CaseConflict(BaseModel):
    id: str = Field(default_factory=_id)
    topic: str
    doc_a_name: str = ""
    quote_a: str = ""
    doc_b_name: str = ""
    quote_b: str = ""
    note: str = ""


class CaseMemory(BaseModel):
    folder_id: str
    user_id: str
    title: str = ""
    perspective: str = "indetermine"
    parties: list[CaseParty] = Field(default_factory=list)
    facts: list[CaseFact] = Field(default_factory=list)
    chronology: list[TimelineEvent] = Field(default_factory=list)
    deadlines: list[CaseDeadline] = Field(default_factory=list)
    issues: list[CaseIssue] = Field(default_factory=list)
    evidence_index: list[EvidenceInventoryItem] = Field(default_factory=list)
    conflicts: list[CaseConflict] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    strategy_notes: list[str] = Field(default_factory=list)
    document_fingerprint: str = ""
    extraction_stats: dict[str, Any] = Field(default_factory=dict)
    version: int = 1
    updated_at: str = ""


# ---------------------------------------------------------------------------
# Citation verification / Citator ("Cite Check" + traitement d'autorité)
# ---------------------------------------------------------------------------

CiteVerdict = Literal[
    "verified",
    "quote_mismatch",
    "quote_minor_diff",
    "repealed",
    "amended",
    "expired",
    "not_yet_in_force",
    "not_found",
    "ambiguous",
    "hors_juridiction",
]


class CiteCheckItem(BaseModel):
    id: str = Field(default_factory=_id)
    raw_mention: str
    reference_text: str
    document_hint: str = ""
    article: Optional[str] = None
    law_number: Optional[str] = None
    quoted_text: Optional[str] = None
    verdict: CiteVerdict
    signal: Literal["green", "amber", "red"]
    severity: Literal["ok", "warning", "error"]
    summary: str
    details: list[str] = Field(default_factory=list)
    resolved_document_name: str = ""
    resolved_law_number: str = ""
    source_status: str = ""
    source_url: Optional[str] = None
    publication_date: Optional[str] = None
    source_excerpt: str = ""
    quote_match_ratio: Optional[float] = None
    related_instruments: list[dict[str, str]] = Field(default_factory=list)


class CiteCheckReport(BaseModel):
    total: int = 0
    counts: dict[str, int] = Field(default_factory=dict)  # green | amber | red
    overall_signal: Literal["green", "amber", "red"] = "green"
    overall_summary: str = ""
    items: list[CiteCheckItem] = Field(default_factory=list)
    disclaimer: str = (
        "Vérification fondée sur les textes indexés dans Yawoto (Burkina Faso / OHADA) et le graphe juridique. "
        "Un texte non retrouvé dans le corpus indexé n'est pas forcément inexistant : consultez le Journal Officiel du Burkina Faso pour toute pièce à produire en justice."
    )


class AuthorityTreatmentReport(BaseModel):
    reference: str
    article: Optional[str] = None
    found: bool = False
    document_name: str = ""
    law_number: str = ""
    status: str = "unknown"
    publication_date: Optional[str] = None
    effective_date: Optional[str] = None
    source_url: Optional[str] = None
    summary: str = ""
    amending_instruments: list[dict[str, str]] = Field(default_factory=list)
    repealing_instruments: list[dict[str, str]] = Field(default_factory=list)
    related_versions: list[dict[str, Any]] = Field(default_factory=list)
    related_provisions: list[dict[str, Any]] = Field(default_factory=list)
    related_case_law: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Case preparation: argument tree, evidence matrix, hearing kit, triage, sim.
# ---------------------------------------------------------------------------


class ArgumentItem(BaseModel):
    text: str
    evidence_indices: list[int] = Field(default_factory=list)  # local to branch.authorities
    support_level: SupportLevel = SupportLevel.INSUFFICIENT
    sources: list[str] = Field(default_factory=list)


class ArgumentBranch(BaseModel):
    id: str = Field(default_factory=_id)
    title: str
    legal_question: str = ""
    our_arguments: list[ArgumentItem] = Field(default_factory=list)
    opposing_arguments: list[ArgumentItem] = Field(default_factory=list)
    rebuttals: list[ArgumentItem] = Field(default_factory=list)
    risk_level: Literal["favorable", "equilibre", "defavorable", "incertain"] = "incertain"
    risk_factors: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    authorities: list[dict[str, Any]] = Field(default_factory=list)


class ArgumentTreeResult(BaseModel):
    folder_id: str = ""
    perspective: str = "demandeur"
    strategy_summary: str = ""
    branches: list[ArgumentBranch] = Field(default_factory=list)
    negotiation_options: list[str] = Field(default_factory=list)
    generated_by: str = "deterministic"


class MatrixEvidenceItem(BaseModel):
    doc_id: str = ""
    doc_name: str = ""
    quote: str = ""
    note: str = ""


class EvidenceMatrixRow(BaseModel):
    id: str = Field(default_factory=_id)
    fact_to_prove: str
    legal_issue: str = ""
    burden_party: str = "À déterminer selon le texte applicable"
    supporting_items: list[MatrixEvidenceItem] = Field(default_factory=list)
    contradicting_items: list[MatrixEvidenceItem] = Field(default_factory=list)
    strength: Literal["forte", "moyenne", "faible", "aucune"] = "aucune"
    gap_note: str = ""


class EvidenceMatrixResult(BaseModel):
    folder_id: str = ""
    rows: list[EvidenceMatrixRow] = Field(default_factory=list)
    summary: str = ""


class HearingKeyPoint(BaseModel):
    point: str
    why: str = ""
    citation_index: Optional[int] = None


class PieceToBring(BaseModel):
    doc_id: str = ""
    name: str
    category_label: str = ""
    why: str = ""
    bring_original: bool = True


class ExpectedAttack(BaseModel):
    attack: str
    calm_answer: str


class JudgeQuestionPrep(BaseModel):
    question: str
    preparation_advice: str = ""
    facts_to_recall: list[str] = Field(default_factory=list)


class GlossaryItem(BaseModel):
    term: str
    meaning: str


class HearingKit(BaseModel):
    folder_id: str = ""
    headline: str
    in_plain_words: str = ""
    what_judge_decides: str = ""
    my_key_points: list[HearingKeyPoint] = Field(default_factory=list)
    pieces_to_bring: list[PieceToBring] = Field(default_factory=list)
    expected_attacks: list[ExpectedAttack] = Field(default_factory=list)
    judge_questions: list[JudgeQuestionPrep] = Field(default_factory=list)
    conduct_rules: list[str] = Field(default_factory=list)
    urgent_deadlines: list[CaseDeadline] = Field(default_factory=list)
    glossary: list[GlossaryItem] = Field(default_factory=list)
    authorities: list[dict[str, Any]] = Field(default_factory=list)
    generated_by: str = "deterministic"


class TriageAction(BaseModel):
    step: int
    action: str
    detail: str = ""
    urgency: str = "normale"


class TriageRisk(BaseModel):
    text: str
    citation_index: Optional[int] = None
    support_level: SupportLevel = SupportLevel.DIRECT


class DocumentTriage(BaseModel):
    doc_id: str = ""
    doc_name: str = ""
    doc_kind: str = "autre"
    doc_kind_label: str = "Document juridique"
    headline: str = ""
    what_it_means: str = ""
    obligations: list[str] = Field(default_factory=list)
    deadlines: list[CaseDeadline] = Field(default_factory=list)
    risks_if_ignored: list[TriageRisk] = Field(default_factory=list)
    action_plan: list[TriageAction] = Field(default_factory=list)
    questions_to_clarify: list[str] = Field(default_factory=list)
    authorities: list[dict[str, Any]] = Field(default_factory=list)
    generated_by: str = "deterministic"


class SimulationFeedback(BaseModel):
    coherence_score: int = 50
    strengths: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    fact_conflicts: list[str] = Field(default_factory=list)
    stronger_phrasing: str = ""


class SimulationTurnResult(BaseModel):
    session_id: str
    role: Literal["juge", "partie_adverse"] = "juge"
    question: str
    feedback_on_previous: Optional[SimulationFeedback] = None
    turn_index: int = 1
    done: bool = False
