"""Parity tests: _PostingsBM25 must reproduce rank_bm25.BM25Okapi scores exactly.

This guards the "no retrieval-quality tradeoff" requirement of the memory-slim
BM25 rewrite: identical scores (up to float noise) on identical corpora and
queries, including duplicate query terms, unknown terms, and the negative-idf
floor path (terms appearing in more than half the documents).
"""

import random
from array import array

import pytest

from backend.retrieval.bm25 import _PostingsBM25

rank_bm25 = pytest.importorskip("rank_bm25")

_VOCAB = [
    "licenciement", "preavis", "contrat", "travail", "employeur", "salarie",
    "divorce", "tribunal", "constitution", "laique", "impot", "obligatoire",
    "bail", "locataire", "proprietaire", "loyer", "resiliation", "dommages",
    "interets", "penal", "civil", "commercial", "faute", "lourde", "simple",
    "article", "decret", "loi", "ordonnance", "arrete", "code", "juridique",
    "burkina", "faso", "ouagadougou", "assemblee", "promulgation", "adoption",
    "publication", "journal", "officiel", "delai", "recours", "appel", "cassation",
    "greffe", "huissier", "notaire", "succession", "heritage", "testament",
]


def _id_docs(docs: list[list[str]], vocab: dict[str, int]) -> list[array]:
    out = []
    for doc in docs:
        ids = array("i")
        for token in doc:
            term_id = vocab.get(token)
            if term_id is None:
                term_id = len(vocab)
                vocab[token] = term_id
            ids.append(term_id)
        out.append(ids)
    return out


def _random_corpus(rng: random.Random, n_docs: int) -> list[list[str]]:
    return [
        [rng.choice(_VOCAB) for _ in range(rng.randint(5, 60))]
        for _ in range(n_docs)
    ]


def _assert_scores_close(expected, got):
    assert len(got) == len(expected)
    for e, g in zip(expected, got):
        assert g == pytest.approx(e, rel=1e-6, abs=1e-12)


def test_postings_match_rank_bm25_on_random_corpus():
    rng = random.Random(42)
    docs = _random_corpus(rng, 300)
    vocab: dict[str, int] = {}
    id_docs = _id_docs(docs, vocab)

    reference = rank_bm25.BM25Okapi(docs)
    mine = _PostingsBM25()
    mine.rebuild(id_docs)

    queries = [
        ["licenciement", "preavis", "employeur"],
        [rng.choice(_VOCAB) for _ in range(6)],
        # Duplicate terms must accumulate, unknown terms contribute zero.
        ["licenciement", "licenciement", "token-inconnu"],
        ["totalement", "inconnu", "hors-vocabulaire"],
        [],
    ]
    for query in queries:
        query_ids = [vocab[t] for t in query if t in vocab]
        _assert_scores_close(reference.get_scores(query), mine.get_scores(query_ids))


def test_postings_negative_idf_floor_matches():
    # Terms present in more than half the documents get negative idf, floored
    # to epsilon * average_idf by BM25Okapi; the floor must match exactly.
    rng = random.Random(7)
    docs = [["commun", "partout", *rng.sample(_VOCAB, 3)] for _ in range(20)]
    docs += [[rng.choice(_VOCAB) for _ in range(5)] for _ in range(10)]
    vocab: dict[str, int] = {}
    id_docs = _id_docs(docs, vocab)

    reference = rank_bm25.BM25Okapi(docs)
    mine = _PostingsBM25()
    mine.rebuild(id_docs)

    query = ["commun", "partout", "licenciement"]
    _assert_scores_close(
        reference.get_scores(query),
        mine.get_scores([vocab[t] for t in query if t in vocab]),
    )


def test_postings_empty_corpus_and_empty_query():
    mine = _PostingsBM25()
    mine.rebuild([])
    assert mine.get_scores([1, 2]) == []

    docs = [["licenciement", "preavis"], ["divorce"]]
    vocab: dict[str, int] = {}
    id_docs = _id_docs(docs, vocab)
    mine.rebuild(id_docs)
    assert mine.get_scores([]) == [0.0, 0.0]
    assert mine.score([999]) == {}


def test_delete_documents_keeps_scores_identical_to_fresh_index():
    import asyncio

    from backend.core.models import EvidenceChunk
    from backend.retrieval.bm25 import BM25Retriever

    rng = random.Random(11)
    docs = _random_corpus(rng, 60)
    chunks = [
        EvidenceChunk(chunk_id=f"c{i}", content=" ".join(doc))
        for i, doc in enumerate(docs)
    ]
    dropped = {f"c{i}" for i in range(0, 60, 3)}

    pruned = BM25Retriever()
    pruned.add_documents(chunks)
    removed = pruned.delete_documents(sorted(dropped))
    assert removed == len(dropped)

    fresh = BM25Retriever()
    fresh.add_documents([c for c in chunks if c.chunk_id not in dropped])

    query = "licenciement preavis"
    pruned_hits = asyncio.run(pruned.search(query, top_k=10))
    fresh_hits = asyncio.run(fresh.search(query, top_k=10))
    assert [h.chunk_id for h in pruned_hits] == [h.chunk_id for h in fresh_hits]
    assert [h.retrieval_score for h in pruned_hits] == [
        h.retrieval_score for h in fresh_hits
    ]
    assert all(h.chunk_id not in dropped for h in pruned_hits)
