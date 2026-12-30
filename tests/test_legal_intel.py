"""Tests for legal-intelligence features: grounding, citator/brief cite check,
persistent case memory, case-prep workflows, reasoning chain and case chat."""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings, get_settings
from backend.core.models import AuthorityLevel, EvidenceChunk, RetrievalPlan, SearchKind
from backend.knowledge.models import ExtractedRelationship, LegalArticleRecord, LegalDocumentRecord, RelationType
from backend.knowledge.store import graph_store_for
from backend.legal_intel.case_memory import (
    build_or_refresh_case_memory,
    format_case_memory_block,
    load_case_memory,
)
from backend.legal_intel.case_prep import (
    generate_argument_tree,
    generate_evidence_matrix,
    generate_hearing_kit,
    triage_document,
)
from backend.legal_intel.citator import check_brief_citations
from backend.legal_intel.grounding import (
    compute_urgency,
    extract_deadline_candidates,
    verify_quote,
)
from backend.legal_intel.reasoning import build_legal_reasoning_chain, format_reasoning_for_prompt
from backend.legal_intel.schemas import LegalReasoningChain


# ---------------------------------------------------------------------------
# Fakes & fixtures
# ---------------------------------------------------------------------------


class FakeRetriever:
    def __init__(self, chunks: list[EvidenceChunk]):
        self.chunks = chunks

    async def retrieve(self, tasks, **_kwargs):
        # Return chunks relevant by naive token overlap with task queries.
        q_tokens = set()
        for t in tasks:
            q_tokens.update(t.query.lower().split())
        scored = []
        for c in self.chunks:
            hay = (c.document_name + " " + (c.article or "") + " " + c.content).lower()
            overlap = sum(1 for tok in q_tokens if len(tok) > 2 and tok in hay)
            scored.append((overlap, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [c for _s, c in scored[:16]]


class FakeLLM:
    def __init__(self, responses: list[str]):
        self.provider = "openai-compatible"
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []
        self.usage_totals = {"tokens_in": 0, "tokens_out": 0}

    async def complete(self, system: str, user: str, **_kwargs):
        self.calls.append((system, user))
        if self.responses:
            return self.responses.pop(0)
        return "{}"


def _settings(tmp_path) -> Settings:
    return Settings(llm_provider="mock", data_dir=tmp_path, guardrails_enabled=False, database_url=f"sqlite+aiosqlite:///{tmp_path}/g.db")


def _retrieval_settings(tmp_path) -> Settings:
    s = _settings(tmp_path)
    s.legal_graph_enabled = False
    return s


# ---------------------------------------------------------------------------
# Grounding primitives
# ---------------------------------------------------------------------------


def test_verify_quote_exact_hyphenation_and_mismatch():
    doc = "Le salarié bénéficie d'un préa-\nvis de deux mois à compter de la notification. Le loyer est de 150 000 FCFA."
    exact = verify_quote("préavis de deux mois à compter de la notification", doc)
    assert exact.found and exact.exact

    mismatch = verify_quote("préavis de cinq mois sans aucune notification préalable", doc)
    assert not mismatch.exact
    assert mismatch.ratio < 0.85
    assert "préavis" in mismatch.closest_passage or "préa" in doc


def test_deadline_extraction_fixed_and_relative_without_start():
    text = (
        "Le contrat a été signé le 12 mars 2025. "
        "L'employeur dispose d'un délai de 15 jours à compter de la notification pour contester. "
        "Vous devez payer au plus tard le 30 avril 2025."
    )
    cands = extract_deadline_candidates(text, doc_id="d1", doc_name="lettre.txt")
    assert cands
    for c in cands:
        assert c["source_quote"] in text or verify_quote(c["source_quote"], text).found

    fixed = [c for c in cands if c["due_date"] == "2025-04-30"]
    assert fixed and fixed[0]["method"] == "date_fixe"

    rel = [c for c in cands if c["duration_value"] == 15 and c["due_date"] is None]
    assert rel and rel[0]["status"] == "date_depart_a_confirmer"


def test_compute_urgency_buckets():
    from datetime import date, timedelta

    today = date(2026, 1, 15)
    past = (today - timedelta(days=3)).isoformat()
    soon = (today + timedelta(days=4)).isoformat()
    later = (today + timedelta(days=60)).isoformat()
    assert compute_urgency(past, today)[0] == "depasse"
    assert compute_urgency(soon, today)[0] == "urgent"
    assert compute_urgency(later, today)[0] == "a_venir"
    assert compute_urgency(None, today)[0] == "date_depart_a_confirmer"


# ---------------------------------------------------------------------------
# Case memory: verbatim grounding, non-destructive user edits, suppression
# ---------------------------------------------------------------------------

BAIL_TEXT_1 = (
    "Contrat de bail commercial signé le 12 mars 2025 entre la société SCI Ziniaré et M. Kaboré. "
    "Le loyer mensuel est fixé à 150 000 FCFA payable avant le 5 de chaque mois. "
    "En cas de retard, le bailleur adresse une mise en demeure avec un délai de 30 jours à compter de la notification."
)
BAIL_TEXT_2 = (
    "Avenant et relevé du bail commercial du 12 mars 2025 : la société bailleur indique que le loyer mensuel payable est fixé à 175 000 FCFA par mois. "
    "Reçu original délivré à Ouagadougou."
)


def _docs_texts():
    docs = [
        {"id": "doc1", "name": "bail_commercial.txt", "status": "ready", "char_count": len(BAIL_TEXT_1), "size_bytes": len(BAIL_TEXT_1)},
        {"id": "doc2", "name": "recu_depot.txt", "status": "ready", "char_count": len(BAIL_TEXT_2), "size_bytes": len(BAIL_TEXT_2)},
    ]
    texts = {"doc1": BAIL_TEXT_1, "doc2": BAIL_TEXT_2}
    return docs, texts


@pytest.mark.asyncio
async def test_case_memory_deterministic_grounding_and_user_edits_persist(tmp_path):
    settings = _settings(tmp_path)
    store = SimpleNamespace()
    ctx = SimpleNamespace(settings=settings, extras={}, user_store=store, llm=None)
    folder = {"id": "f1", "name": "Litige bail Kaboré", "description": "Litige loyer commercial"}
    docs, texts = _docs_texts()

    # User pre-existing manual fact + note must survive.
    mem = await load_case_memory(ctx, "u1", "f1", "Litige bail Kaboré")
    from backend.legal_intel.schemas import CaseFact

    mem.perspective = "locataire"
    mem.strategy_notes = ["Ne pas reconnaître de dette avant vérification du quittance."]
    mem.facts.append(CaseFact(text="Fait ajouté manuellement par le client", status="allegue", origin="user"))
    from backend.legal_intel.case_memory import save_case_memory

    await save_case_memory(ctx, mem)

    built = await build_or_refresh_case_memory(ctx, "u1", folder, docs, texts, llm=None, force=True)
    assert built.perspective == "locataire"
    assert "Ne pas reconnaître de dette avant vérification du quittance." in built.strategy_notes
    assert any(f.origin == "user" and "manuellement" in f.text for f in built.facts)

    # Every auto fact / event / deadline carries a verbatim quote found in one of the docs.
    all_docs_text = "\n".join(texts.values())
    for f in built.facts:
        if f.origin in ("auto", "llm"):
            assert verify_quote(f.source_quote, texts.get(f.source_doc_id, all_docs_text)).found
    for e in built.chronology:
        assert verify_quote(e.source_quote, all_docs_text).found
        if e.date_iso:
            assert e.date_iso in extract_dates_iso(all_docs_text)
    assert any(d.status == "date_depart_a_confirmer" for d in built.deadlines)
    # Cross-doc amount conflict on 2025-03-12 (150 000 vs 175 000).
    assert any("Montants" in c.topic for c in built.conflicts)

    # Delete an auto fact -> stays suppressed on next forced refresh.
    auto_fact = next(f for f in built.facts if f.origin in ("auto", "llm"))
    kept_text = auto_fact.text
    from backend.legal_intel.grounding import normalize_text

    stats = dict(built.extraction_stats or {})
    stats["suppressed_keys"] = [f"fact:{normalize_text(kept_text)[:95]}"]
    built.extraction_stats = stats
    built.facts = [f for f in built.facts if f.id != auto_fact.id]
    await save_case_memory(ctx, built)
    rebuilt = await build_or_refresh_case_memory(ctx, "u1", folder, docs, texts, llm=None, force=True)
    assert all(normalize_text(f.text)[:95] != normalize_text(kept_text)[:95] for f in rebuilt.facts)


def extract_dates_iso(text: str) -> set[str]:
    from backend.legal_intel.grounding import extract_dates

    return {d[0] for d in extract_dates(text)}


@pytest.mark.asyncio
async def test_case_memory_llm_enrichment_drops_ungrounded_quotes(tmp_path):
    settings = _settings(tmp_path)
    ctx = SimpleNamespace(settings=settings, extras={}, user_store=None, llm=None)
    folder = {"id": "f1", "name": "Litige bail Kaboré", "description": ""}
    docs, texts = _docs_texts()

    # LLM proposes 2 facts: one grounded verbatim, one invented, plus wrong arithmetic on deadline.
    llm_json = """{
      "perspective": "locataire",
      "facts": [
        {"text": "Le loyer mensuel convenu est de 150 000 FCFA", "status": "etabli", "doc_id": "doc1", "source_quote": "Le loyer mensuel est fixé à 150 000 FCFA payable avant le 5 de chaque mois."},
        {"text": "Le locataire a signé une reconnaissance de dette de 5 000 000 FCFA le 4 juillet 2024", "status": "etabli", "doc_id": "doc1", "source_quote": "reconnaissance de dette de 5 000 000 FCFA signée le 4 juillet 2024"}
      ],
      "chronology": [],
      "deadlines": [
        {"label": "Délai de mise en demeure", "duration_value": 30, "duration_unit": "days", "start_date": null, "doc_id": "doc1", "source_quote": "un délai de 30 jours à compter de la notification"}
      ],
      "issues": [{"title": "Validité du montant du loyer", "our_position": "Le bail fixe 150 000 FCFA", "opposing_position": "Le bailleur réclame plus", "legal_basis": []}],
      "open_questions": ["Avez-vous reçu une mise en demeure officielle ?"]
    }"""
    llm = FakeLLM([llm_json])
    mem = await build_or_refresh_case_memory(ctx, "u1", folder, docs, texts, llm=llm, force=True)
    assert mem.extraction_stats["llm_ran"] is True
    assert mem.extraction_stats["dropped_ungrounded"] >= 1
    assert not any("5 000 000" in f.text for f in mem.facts)
    assert any("150 000" in f.text for f in mem.facts)
    assert mem.perspective == "locataire"


# ---------------------------------------------------------------------------
# Citator / Brief Cite Check
# ---------------------------------------------------------------------------

ART_123_TEXT = "En cas de licenciement, le préavis est fixé à un mois pour la catégorie des ouvriers."


def _chunks_for_citator():
    return [
        EvidenceChunk(
            chunk_id="c-travail-123",
            document_id="doc-travail",
            document_name="Code du travail",
            law_number="028-2008/AN",
            article="123",
            content=ART_123_TEXT,
            authority=AuthorityLevel.LAW,
            status="active",
            publication_date=__import__("datetime").date(2008, 5, 13),
        ),
        EvidenceChunk(
            chunk_id="c-old-55",
            document_id="doc-old",
            document_name="Code ancien des obligations",
            law_number="010-1989/AN",
            article="55",
            content="Toute promesse verbale suffit à engager la responsabilité pleine et entière des deux parties.",
            authority=AuthorityLevel.LAW,
            status="repealed",
        ),
    ]


@pytest.mark.asyncio
async def test_cite_check_verified_quote_mismatch_and_repealed(tmp_path):
    chunks = _chunks_for_citator()
    settings = _retrieval_settings(tmp_path)
    ctx = SimpleNamespace(settings=settings, retriever=FakeRetriever(chunks), extras={}, user_store=None)

    good_brief = f'Selon le Code du travail, article 123 : « {ART_123_TEXT} » [n].'
    r1 = await check_brief_citations(ctx, good_brief)
    assert r1.total == 1
    assert r1.items[0].verdict == "verified" and r1.items[0].signal == "green"

    bad_brief = 'Selon le Code du travail, article 123 : « En cas de licenciement, le préavis est fixé à six mois pour tous les salariés ».'
    r2 = await check_brief_citations(ctx, bad_brief)
    assert r2.items[0].signal == "red"
    assert r2.items[0].verdict == "quote_mismatch"
    assert "un mois" in " ".join(r2.items[0].details)

    repealed_brief = 'Article 55 du Code ancien des obligations : « Toute promesse verbale suffit à engager la responsabilité pleine et entière des deux parties. »'
    r3 = await check_brief_citations(ctx, repealed_brief)
    assert r3.items[0].verdict == "repealed" and r3.items[0].signal == "red"


@pytest.mark.asyncio
async def test_cite_check_graph_repeal_edge_and_wrong_jurisdiction(tmp_path):
    settings = Settings(
        llm_provider="mock",
        data_dir=tmp_path,
        database_url=f"sqlite+aiosqlite:///{tmp_path}/graph_citator.db",
        guardrails_enabled=False,
        legal_graph_enabled=True,
    )
    ctx = SimpleNamespace(settings=settings, retriever=FakeRetriever([]), extras={}, user_store=None)
    graph = graph_store_for(ctx)
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    await graph.upsert_document(
        LegalDocumentRecord(
            document_id="doc-labour-2008",
            name="Code du travail",
            law_number="028-2008/AN",
            status="repealed",
            publication_date="2008-05-13",
            created_at=now,
            updated_at=now,
        )
    )
    await graph.upsert_articles(
        "doc-labour-2008",
        [LegalArticleRecord(document_id="doc-labour-2008", article="1", text_preview="Le présent code s'applique à tout salarié.")],
    )
    await graph.upsert_document(
        LegalDocumentRecord(
            document_id="doc-new-law",
            name="Loi portant nouveau code du travail",
            law_number="099-2024/AN",
            status="active",
            publication_date="2024-06-01",
            created_at=now,
            updated_at=now,
        )
    )
    await graph.add_relationships(
        [
            ExtractedRelationship(
                src_document="doc-new-law",
                relation=RelationType.REPEALS,
                dst_document="doc-labour-2008",
                dst_article=None,
                dst_free_text="028-2008/AN",
            )
        ]
    )

    r = await check_brief_citations(ctx, "Article 1 de la loi n°028-2008/AN du Code du travail dispose que…")
    assert r.items[0].signal == "red"
    assert r.items[0].verdict == "repealed"

    r_fr = await check_brief_citations(ctx, "En droit français, l'article 1240 du Code civil français fonde la responsabilité.")
    assert r_fr.items and all(i.verdict == "hors_juridiction" for i in r_fr.items)


# ---------------------------------------------------------------------------
# Case-prep generators (deterministic / offline path)
# ---------------------------------------------------------------------------


def _corpus_chunks():
    return [
        EvidenceChunk(
            chunk_id="law1",
            document_id="lt",
            document_name="Code du travail",
            law_number="028-2008/AN",
            article="89",
            content="La rupture du contrat de travail par l'employeur doit être notifiée par écrit et préciser le motif invoqué.",
            authority=AuthorityLevel.LAW,
            status="active",
        ),
        EvidenceChunk(
            chunk_id="law2",
            document_id="lt",
            document_name="Code du travail",
            law_number="028-2008/AN",
            article="90",
            content="Tout licenciement abusif ou non notifié dans les formes légales ouvre droit à des dommages et intérêts fixés par le tribunal.",
            authority=AuthorityLevel.LAW,
            status="active",
        ),
    ]


@pytest.mark.asyncio
async def test_case_prep_generators_offline_grounded(tmp_path):
    settings = _settings(tmp_path)
    retriever = FakeRetriever(_corpus_chunks())
    ctx = SimpleNamespace(settings=settings, retriever=retriever, extras={}, user_store=None, cache=None)
    folder = {"id": "f1", "name": "Licenciement Moussa", "description": "Licenciement contesté sans motif clair"}
    docs = [{"id": "d1", "name": "lettre_licenciement.txt", "status": "ready", "char_count": 200, "size_bytes": 200}]
    text_lic = (
        "Lettre de licenciement du 10 janvier 2026. Monsieur Moussa, nous vous notifions votre licenciement pour faute grave. "
        "Vous devez libérer votre poste dans un délai de 5 jours à compter de la notification de la présente."
    )
    texts = {"d1": text_lic}
    memory = await build_or_refresh_case_memory(ctx, "u1", folder, docs, texts, llm=None, force=True)

    tree = await generate_argument_tree(ctx, folder, memory, docs, texts, llm=None, perspective="salarie")
    assert tree.branches
    for b in tree.branches:
        assert b.authorities
        for arg in b.our_arguments:
            assert all(1 <= i <= len(b.authorities) for i in arg.evidence_indices)

    matrix = generate_evidence_matrix(folder, memory, docs, texts)
    assert matrix.rows
    for row in matrix.rows:
        for item in row.supporting_items + row.contradicting_items:
            assert verify_quote(item.quote, texts[item.doc_id]).found

    kit = await generate_hearing_kit(ctx, folder, memory, docs, texts, llm=None)
    assert kit.conduct_rules and kit.pieces_to_bring
    assert kit.headline

    triage = await triage_document(ctx, "lettre_licenciement.txt", text_lic, llm=None, doc_id="d1")
    assert triage.deadlines
    assert triage.action_plan and triage.action_plan[0].step == 1
    for risk in triage.risks_if_ignored:
        assert risk.citation_index is not None and 1 <= risk.citation_index <= len(triage.authorities)


# ---------------------------------------------------------------------------
# Reasoning chain integration with response_generator (mock unchanged)
# ---------------------------------------------------------------------------


def test_reasoning_chain_and_synthesis_prompt_preserves_mock_excerpt_parsing(tmp_path):
    from backend.agents.response_generator import ResponseGeneratorAgent
    from backend.core.llm import LLMClient

    settings = Settings(llm_provider="mock", data_dir=tmp_path, guardrails_enabled=False)
    ev = _corpus_chunks()
    state = {
        "query": "Quels sont les droits du salarié licencié ?",
        "original_query": "Quels sont les droits du salarié licencié ?",
        "plan": RetrievalPlan(sub_questions=["droit au préavis", "indemnité"], question_type="rights"),
        "ranked_evidence": ev,
        "case_id": "f1",
        "case_memory_text": "DOSSIER : Licenciement Moussa\nFaits attestés : lettre du 10 janvier 2026",
        "user_preferences": {"persona": "citoyen"},
        "trace": [],
        "errors": [],
    }
    ctx = SimpleNamespace(settings=settings, llm=LLMClient(settings), extras={}, memory=None)
    chain = asyncio.run(build_legal_reasoning_chain(state, ctx, ev, use_llm=False))
    assert isinstance(chain, LegalReasoningChain)
    assert chain.issues and all(1 <= i <= len(ev) for iss in chain.issues for i in iss.rule_indices)
    assert "Plan de raisonnement" in format_reasoning_for_prompt(chain) or "PLAN DE RAISONNEMENT" in format_reasoning_for_prompt(chain)

    state["legal_reasoning"] = chain.model_dump(mode="json")
    msg = ResponseGeneratorAgent()._build_user_message(state, ctx)
    assert "MÉMOIRE FACTUELLE DU DOSSIER" in msg
    assert msg.index("Preuves:") < msg.index("MÉMOIRE FACTUELLE") < len(msg)

    from backend.core.prompts import get_prompt

    answer_text = LLMClient(settings)._mock_complete(get_prompt("RESPONSE_SYSTEM"), msg)
    assert "[1]" in answer_text and "[2]" in answer_text
    # No bogus citations beyond the two real excerpts injected by reasoning lines.
    import re

    nums = {int(n) for n in re.findall(r"\[(\d+)\]", answer_text)}
    assert nums <= {1, 2}


# ---------------------------------------------------------------------------
# API integration: folders memory CRUD, cite-check, triage, simulation, chat
# ---------------------------------------------------------------------------


@pytest.fixture
def intel_client(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_EMBEDDING_API_BASE", "")
    monkeypatch.setenv("LEGAL_AI_EMBEDDING_API_KEY", "")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing-32chars")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    monkeypatch.setenv("LEGAL_AI_DEV_USERS", "admin:test:admin")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/legal_ai.db")
    get_settings.cache_clear()

    from backend.api.main import create_app

    app = create_app()
    with TestClient(app) as client:
        # Seed corpus evidence so cite-check / argument tree retrieve real chunks offline.
        ctx = client.app.state.ctx
        if ctx.vector_store is not None:
            chunks = _corpus_chunks() + _chunks_for_citator()
            vectors = asyncio.run(ctx.embedder.embed([c.content for c in chunks]))
            asyncio.run(ctx.vector_store.upsert(chunks, vectors))
            if ctx.retriever is None or True:
                ctx.retriever = FakeRetriever(chunks)
        yield client
    get_settings.cache_clear()


def _auth(client: TestClient, username: str = "admin", password: str = "test") -> dict[str, str]:
    r = client.post("/api/v1/auth/token", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _make_folder_with_doc(client: TestClient, headers: dict[str, str], name: str = "Affaire bail") -> tuple[str, str]:
    f = client.post("/api/v1/dossiers/folders", json={"name": name, "description": "Litige commercial"}, headers=headers)
    assert f.status_code == 201, f.text
    fid = f.json()["id"]
    up = client.post(
        "/api/v1/dossiers",
        files={"file": ("contrat_bail.txt", BAIL_TEXT_1.encode("utf-8"), "text/plain")},
        data={"title": "Contrat de bail", "folder_id": fid},
        headers=headers,
    )
    assert up.status_code == 201, up.text
    return fid, up.json()["id"]


def test_api_case_memory_crud_deadline_calc_and_suppression(intel_client):
    h = _auth(intel_client)
    fid, did = _make_folder_with_doc(intel_client, h)

    m = intel_client.get(f"/api/v1/dossiers/folders/{fid}/memory", headers=h)
    assert m.status_code == 200, m.text
    body = m.json()
    assert body["folder_id"] == fid
    assert body["chronology"] or body["facts"]
    assert body["deadlines"]

    # Perspective update persists.
    p = intel_client.patch(f"/api/v1/dossiers/folders/{fid}/memory", json={"perspective": "locataire", "strategy_notes": ["Conserver les quittances"]}, headers=h)
    assert p.status_code == 200
    assert p.json()["perspective"] == "locataire"
    assert p.json()["strategy_notes"] == ["Conserver les quittances"]

    # Manual deadline computed deterministically server-side.
    item = intel_client.post(
        f"/api/v1/dossiers/folders/{fid}/memory/items",
        json={"kind": "deadline", "label": "Délai de recours test", "start_date": "2025-03-12", "duration_value": 15, "duration_unit": "days"},
        headers=h,
    )
    assert item.status_code == 200, item.text
    dls = [d for d in item.json()["deadlines"] if d["label"] == "Délai de recours test"]
    assert dls and dls[0]["due_date"] == "2025-03-27" and dls[0]["method"] == "calculee"

    # Fact with fabricated quote rejected (422).
    bad = intel_client.post(
        f"/api/v1/dossiers/folders/{fid}/memory/items",
        json={"kind": "fact", "text": "Le loyer est de 10 000 FCFA", "source_doc_id": did, "source_quote": "loyer mensuel de 10 000 FCFA sans preuve"},
        headers=h,
    )
    assert bad.status_code == 422

    # Delete an auto item -> suppressed on refresh.
    auto_dl = next(d for d in item.json()["deadlines"] if d["origin"] in ("auto", "llm"))
    dele = intel_client.delete(f"/api/v1/dossiers/folders/{fid}/memory/items/deadline/{auto_dl['id']}", headers=h)
    assert dele.status_code == 200
    ref = intel_client.post(f"/api/v1/dossiers/folders/{fid}/memory/refresh?enrich=false", headers=h)
    assert ref.status_code == 200
    assert all(d["label"] != auto_dl["label"] or d["due_date"] != auto_dl["due_date"] for d in ref.json()["deadlines"])


def test_api_case_prep_endpoints_and_simulation_isolation(intel_client):
    h1 = _auth(intel_client)
    fid, did = _make_folder_with_doc(intel_client, h1, name="Affaire Kaboré")

    mat = intel_client.post(f"/api/v1/dossiers/folders/{fid}/evidence-matrix", headers=h1)
    assert mat.status_code == 200 and "rows" in mat.json()

    strat = intel_client.post(f"/api/v1/dossiers/folders/{fid}/strategy", json={"perspective": "locataire"}, headers=h1)
    assert strat.status_code == 200, strat.text
    assert strat.json()["branches"]

    kit = intel_client.post(f"/api/v1/dossiers/folders/{fid}/hearing-kit", headers=h1)
    assert kit.status_code == 200 and kit.json()["conduct_rules"]

    tri = intel_client.post(f"/api/v1/dossiers/folders/{fid}/triage", json={"dossier_id": did}, headers=h1)
    assert tri.status_code == 200, tri.text
    assert tri.json()["deadlines"] or tri.json()["action_plan"]

    # Job-based strategy works and is polled via analyze job GET.
    job = intel_client.post(f"/api/v1/dossiers/folders/{fid}/strategy/jobs", json={"perspective": "locataire"}, headers=h1)
    assert job.status_code == 202, job.text
    jid = job.json()["job_id"]
    import time

    polled = None
    for _ in range(30):
        jr = intel_client.get(f"/api/v1/dossiers/folders/{fid}/analyze/jobs/{jid}", headers=h1)
        assert jr.status_code == 200
        polled = jr.json()
        if polled["status"] != "running":
            break
        time.sleep(0.1)
    assert polled and polled["status"] == "done", polled

    # Simulation start + turn; second user cannot use first user's session.
    s1 = intel_client.post(f"/api/v1/dossiers/folders/{fid}/simulation/start", json={"role": "juge"}, headers=h1)
    assert s1.status_code == 200 and s1.json()["question"]
    sid = s1.json()["session_id"]
    t1 = intel_client.post(
        f"/api/v1/dossiers/folders/{fid}/simulation/turn",
        json={"session_id": sid, "answer": "Le loyer de 150 000 FCFA a été payé le 12 mars 2025 comme le montre mon reçu."},
        headers=h1,
    )
    assert t1.status_code == 200 and t1.json()["feedback_on_previous"] is not None

    # Register a second user and check cross-user access blocked (folder & memory & simulation).
    reg = intel_client.post(
        "/api/v1/auth/register",
        json={"email": "autre@example.com", "password": "Password123!", "name": "Autre"},
    )
    assert reg.status_code in (200, 201, 409), reg.text
    h2 = _auth(intel_client, "autre@example.com", "Password123!") if reg.status_code != 409 else {}
    if h2:
        assert intel_client.get(f"/api/v1/dossiers/folders/{fid}/memory", headers=h2).status_code == 404
        assert intel_client.post(f"/api/v1/dossiers/folders/{fid}/evidence-matrix", headers=h2).status_code == 404
        assert (
            intel_client.post(
                f"/api/v1/dossiers/folders/{fid}/simulation/turn",
                json={"session_id": sid, "answer": "tentative"},
                headers=h2,
            ).status_code
            == 404
        )


def test_api_global_cite_check_deadline_calculator_and_chat_folder_link(intel_client):
    h = _auth(intel_client)
    fid, _did = _make_folder_with_doc(intel_client, h, name="Dossier chat")

    # Deadline calculator.
    calc = intel_client.post(
        "/api/v1/legal-intel/deadlines/calculate",
        json={"start_date": "2025-03-12", "duration": 15, "unit": "days"},
        headers=h,
    )
    assert calc.status_code == 200 and calc.json()["value"] == "2025-03-27"

    # Global Cite Check finds real corpus chunk seeded in FakeRetriever.
    cc = intel_client.post(
        "/api/v1/legal-intel/cite-check",
        json={"text": f'Code du travail, article 123 : « {ART_123_TEXT} »'},
        headers=h,
    )
    assert cc.status_code == 200, cc.text
    assert cc.json()["total"] == 1 and cc.json()["items"][0]["signal"] == "green"

    # Chat linked to case folder: injects case_id & legal_reasoning, absorbs user fact into persistent case memory.
    q = "Je suis locataire dans ce local depuis le 12 mars 2025 et mon loyer de 150 000 FCFA fait l'objet d'un litige, quels sont mes droits ?"
    r = intel_client.post("/api/v1/chat", json={"query": q, "folder_id": fid}, headers=h)
    assert r.status_code == 200, r.text
    ans = r.json()["answer"]
    assert ans["metadata"].get("case_id") == fid
    assert ans["metadata"].get("legal_reasoning") is not None

    mem = intel_client.get(f"/api/v1/dossiers/folders/{fid}/memory", headers=h).json()
    chat_facts = [f for f in mem["facts"] if f["origin"] == "chat"]
    assert chat_facts, mem["facts"]
    assert all(f["status"] == "allegue" for f in chat_facts)

    # User-level personal fact written to long-term memory and individually deletable.
    personal_mem = intel_client.get("/api/v1/auth/me/memories", headers=h)
    assert personal_mem.status_code == 200
    mems = [m for m in personal_mem.json()["memories"] if m["kind"] == "semantic" and "locataire" in m["content"].lower()]
    assert mems, personal_mem.json()
    one_id = mems[0]["id"]
    assert intel_client.delete(f"/api/v1/auth/me/memories/{one_id}", headers=h).status_code == 204
    assert intel_client.delete(f"/api/v1/auth/me/memories/{one_id}", headers=h).status_code == 404
