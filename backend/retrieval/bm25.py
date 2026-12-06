"""BM25 keyword retriever over the vector-store corpus.

Memory-slim design: instead of holding every chunk's full text plus
rank_bm25's per-document frequency dicts (~80 KB/chunk, several GB on the
full corpus), the index keeps only

* a shared vocabulary mapping terms to integer ids,
* one ``array("i")`` of token ids per chunk,
* posting lists (doc ids + term frequencies) per vocabulary term,
* metadata stubs of the chunks (content/retrieval_text stripped).

Scoring reproduces ``rank_bm25.BM25Okapi`` exactly (k1=1.5, b=0.75,
epsilon=0.25, idf floor included), so ranking is unchanged. Full chunk
content is fetched back from the vector store at query time through the
injected loader. Tokenization is French-friendly: lowercase, accent-stripped,
split on non-alphanumerics.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import math
import re
import unicodedata
from array import array
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from backend.core.models import EvidenceChunk
from backend.retrieval.scoring import bm25_to_unit
from backend.vectorstore.memory_store import matches_filters

logger = logging.getLogger(__name__)

_SPLIT_RE = re.compile(r"[^0-9a-z]+")

_FR_STOPWORDS = frozenset(
    {
        "le", "la", "les", "un", "une", "des", "du", "de", "d", "l",
        "et", "ou", "en", "au", "aux", "a", "est", "sont", "etre", "avoir",
        "pour", "par", "sur", "dans", "sous", "entre", "avec", "sans",
        "ce", "cet", "cette", "ces", "se", "sa", "son", "ses", "leur", "leurs",
        "qui", "que", "quoi", "quel", "quelle", "quels", "quelles", "dont",
        "il", "elle", "ils", "elles", "on", "nous", "vous", "ne", "pas", "plus",
        "si", "y", "car", "mais", "donc", "ni", "ou", "the", "of", "and", "to",
        "in", "is", "are", "for", "on", "with", "what", "which", "how",
    }
)

# Ordered longest-first common French inflection/derivation suffixes.
_FR_SUFFIXES = (
    "issements", "issement", "ations", "ation", "ements", "ement",
    "eurs", "euses", "eur", "euse", "aux", "ales", "ale", "als",
    "er", "ir", "ez", "ent", "ant", "es", "e", "s", "x",
)


def _stem_fr(token: str) -> str:
    if len(token) <= 4 or token.isdigit():
        return token
    for suffix in _FR_SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            stem = token[: -len(suffix)]
            # Strip trailing plural/feminine 'e' after 'es' or 'i' if still >= 4 chars
            if suffix == "es" and stem.endswith("i") and len(stem) >= 6:
                return stem
            return stem
    return token


def tokenize(text: str) -> list[str]:
    """French-sane tokenizer: lowercase, strip accents, drop stopwords, dual-index stems."""
    normalized = unicodedata.normalize("NFKD", text.lower())
    ascii_text = "".join(c for c in normalized if not unicodedata.combining(c))
    tokens: list[str] = []
    for raw in _SPLIT_RE.split(ascii_text):
        if not raw or raw in _FR_STOPWORDS:
            continue
        tokens.append(raw)
        stem = _stem_fr(raw)
        if stem != raw:
            tokens.append(stem)
    return tokens


class _PostingsBM25:
    """Pure-Python BM25Okapi over posting lists, exact rank_bm25 parity.

    Mirrors ``rank_bm25.BM25Okapi`` (k1=1.5, b=0.75, epsilon=0.25):
    ``idf = log(N - df + 0.5) - log(df + 0.5)`` with negative idfs floored to
    ``epsilon * average_idf`` (average over every term in the corpus), and
    ``score(d) = sum_q idf(q) * tf*(k1+1) / (tf + k1*(1-b+b*dl/avgdl))`` where
    duplicate query terms accumulate and unknown terms contribute zero.
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75, epsilon: float = 0.25) -> None:
        self.k1 = k1
        self.b = b
        self.epsilon = epsilon
        self._postings: dict[int, tuple[array, array]] = {}  # term id -> (doc ids, tfs)
        self._doc_len: array = array("i")
        self._idf: dict[int, float] = {}
        self._avgdl = 0.0
        self._n_docs = 0

    @property
    def n_docs(self) -> int:
        return self._n_docs

    def rebuild(self, doc_token_ids: list[array]) -> None:
        """Build postings, document lengths and idf from token-id documents."""
        self._postings = {}
        self._doc_len = array("i")
        self._idf = {}
        self._n_docs = len(doc_token_ids)
        df: dict[int, int] = {}
        flat: dict[int, list[int]] = {}
        total_len = 0
        for doc_id, tokens in enumerate(doc_token_ids):
            self._doc_len.append(len(tokens))
            total_len += len(tokens)
            tf: dict[int, int] = {}
            for token in tokens:
                tf[token] = tf.get(token, 0) + 1
            for token, count in tf.items():
                pairs = flat.get(token)
                if pairs is None:
                    pairs = flat[token] = []
                pairs.append(doc_id)
                pairs.append(count)
                df[token] = df.get(token, 0) + 1
        for token, pairs in flat.items():
            self._postings[token] = (array("i", pairs[0::2]), array("i", pairs[1::2]))
        self._avgdl = total_len / self._n_docs if self._n_docs else 0.0
        idf_sum = 0.0
        negative: list[int] = []
        for token, doc_freq in df.items():
            idf = math.log(self._n_docs - doc_freq + 0.5) - math.log(doc_freq + 0.5)
            self._idf[token] = idf
            idf_sum += idf
            if idf < 0:
                negative.append(token)
        if self._idf:
            floor = self.epsilon * (idf_sum / len(self._idf))
            for token in negative:
                self._idf[token] = floor

    def score(self, query_ids: list[int]) -> dict[int, float]:
        """Return {doc_id: bm25_score} for documents touched by the query.

        Documents absent from every posting list score exactly 0, matching the
        zero entries of rank_bm25's dense ``get_scores`` output.
        """
        scores: dict[int, float] = {}
        if not self._n_docs or self._avgdl <= 0:
            return scores
        inv_avgdl = 1.0 / self._avgdl
        k1 = self.k1
        b = self.b
        doc_len = self._doc_len
        for term in query_ids:
            idf = self._idf.get(term) or 0.0
            posting = self._postings.get(term)
            if posting is None:
                continue
            doc_ids, tfs = posting
            for doc_id, tf in zip(doc_ids, tfs):
                denom = tf + k1 * (1 - b + b * doc_len[doc_id] * inv_avgdl)
                scores[doc_id] = scores.get(doc_id, 0.0) + idf * (tf * (k1 + 1) / denom)
        return scores

    def get_scores(self, query_ids: list[int]) -> list[float]:
        """Dense scores over all documents (reference/parity-test helper)."""
        dense = [0.0] * self._n_docs
        for doc_id, value in self.score(query_ids).items():
            dense[doc_id] = value
        return dense


# Loader fetching full chunks by id from the vector store; sync or async.
ChunkLoader = Callable[[list[str]], Awaitable[list[EvidenceChunk]]]


class BM25Retriever:
    """Keyword retriever over token-id postings with metadata stubs."""

    def __init__(self, loader: Optional[ChunkLoader] = None) -> None:
        self._vocab: dict[str, int] = {}
        self._doc_token_ids: list[array] = []
        self._stubs: list[EvidenceChunk] = []
        self._scorer: Optional[_PostingsBM25] = None
        self._loader = loader

    def _term_ids(self, text: str) -> array:
        ids = array("i")
        for token in tokenize(text):
            term_id = self._vocab.get(token)
            if term_id is None:
                term_id = len(self._vocab)
                self._vocab[token] = term_id
            ids.append(term_id)
        return ids

    @staticmethod
    def _stub(chunk: EvidenceChunk) -> EvidenceChunk:
        """Metadata-only copy: the big text fields live in the vector store."""
        return chunk.model_copy(
            update={"content": "", "retrieval_text": None, "child_chunks": []}
        )

    def _ingest(self, chunks: list[EvidenceChunk]) -> int:
        """Tokenize and store chunks without touching the scorer. Returns count."""
        added = 0
        for chunk in chunks:
            if (chunk.metadata or {}).get("role") == "heading":
                continue
            # retrieval_text carries the contextual prefix when set (article
            # children); raw content is the fallback for every other chunk.
            self._doc_token_ids.append(self._term_ids(chunk.retrieval_text or chunk.content))
            self._stubs.append(self._stub(chunk))
            added += 1
        return added

    def _rebuild(self) -> None:
        if not self._stubs:
            self._scorer = None
            return
        scorer = _PostingsBM25()
        scorer.rebuild(self._doc_token_ids)
        self._scorer = scorer

    def add_documents(self, chunks: list[EvidenceChunk]) -> None:
        """Add chunks to the corpus and rebuild the index.

        Heading chunks (``role="heading"``) are skipped: bare headings like
        "LIVRE IV : ..." stay in the vector store for structure browsing but
        must never be direct keyword hits.  Their terms still reach the index
        through the children's contextual ``retrieval_text`` prefix.
        """
        self._ingest(chunks)
        self._rebuild()

    def delete_documents(self, chunk_ids: list[str]) -> int:
        """Remove chunks by id and rebuild the index. Returns removed count."""
        removed = 0
        kept_stubs: list[EvidenceChunk] = []
        kept_ids: list[array] = []
        drop = set(chunk_ids)
        for stub, token_ids in zip(self._stubs, self._doc_token_ids):
            if stub.chunk_id in drop:
                removed += 1
            else:
                kept_stubs.append(stub)
                kept_ids.append(token_ids)
        self._stubs = kept_stubs
        self._doc_token_ids = kept_ids
        self._rebuild()
        return removed

    def clear(self) -> None:
        """Empty the keyword corpus."""
        self._vocab = {}
        self._doc_token_ids = []
        self._stubs = []
        self._scorer = None

    @property
    def size(self) -> int:
        return len(self._stubs)

    async def _hydrate(self, chunk_ids: list[str]) -> dict[str, EvidenceChunk]:
        """Fetch full chunks from the vector store; empty map on any failure."""
        if self._loader is None or not chunk_ids:
            return {}
        try:
            result = self._loader(chunk_ids)
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            logger.warning("BM25 chunk hydration failed; returning stubs", exc_info=True)
            return {}
        return {chunk.chunk_id: chunk for chunk in result or []}

    async def search(
        self,
        query: str,
        top_k: int,
        filters: Optional[dict[str, Any]] = None,
    ) -> list[EvidenceChunk]:
        """Score the corpus; return top_k chunks with scores in [0, 1].

        Full chunk content is hydrated from the vector store through the
        loader; without one (or if hydration fails), metadata stubs with
        correct scores are returned — degraded, never raised.
        """
        if not self._stubs or self._scorer is None:
            return []
        query_ids = [
            self._vocab[token] for token in tokenize(query) if token in self._vocab
        ]
        if not query_ids:
            return []
        scored_map = self._scorer.score(query_ids)
        # Iterate in corpus order so the stable sort breaks score ties exactly
        # like the previous dense-corpus zip did.
        scored = [
            (score, idx)
            for idx, score in sorted(scored_map.items())
            if score > 0 and matches_filters(self._stubs[idx], filters)
        ]
        scored.sort(key=lambda pair: pair[0], reverse=True)
        top = scored[:top_k]
        hydrated = await self._hydrate([self._stubs[idx].chunk_id for _, idx in top])
        results: list[EvidenceChunk] = []
        for score, idx in top:
            chunk = hydrated.get(self._stubs[idx].chunk_id)
            chunk = chunk.model_copy() if chunk is not None else self._stubs[idx].model_copy()
            chunk.retrieval_score = bm25_to_unit(score)
            results.append(chunk)
        return results


def corpus_generation(data_dir: Any) -> str:
    """Identify the persisted corpus version used to coordinate index refreshes."""
    try:
        stat = (Path(data_dir) / "versions.json").stat()
    except OSError:
        return "missing"
    return f"{stat.st_mtime_ns}:{stat.st_size}"


async def hydrate_bm25(ctx: Any, *, force: bool = False) -> BM25Retriever:
    """Build BM25 from the shared vector store and atomically swap it into the context."""
    generation = corpus_generation(ctx.settings.data_dir)
    current = ctx.extras.get("bm25")
    if (
        not force
        and isinstance(current, BM25Retriever)
        and ctx.extras.get("bm25_generation") == generation
    ):
        return current

    lock = ctx.extras.setdefault("bm25_refresh_lock", asyncio.Lock())
    async with lock:
        current = ctx.extras.get("bm25")
        if (
            not force
            and isinstance(current, BM25Retriever)
            and ctx.extras.get("bm25_generation") == generation
        ):
            return current
        from backend.ingestion.versioning import VersionStore

        refreshed = BM25Retriever(loader=getattr(ctx.vector_store, "get_by_ids", None))
        getter = getattr(ctx.vector_store, "get_by_document_id", None)
        if getter is not None:
            # Ingest per document so the transient full-text chunks of only one
            # document are held at a time; a single index rebuild runs at the end.
            for document_id in VersionStore(ctx.settings.data_dir).list_document_ids():
                result = getter(document_id)
                if inspect.isawaitable(result):
                    result = await result
                refreshed._ingest(result or [])
            refreshed._rebuild()
        ctx.extras["bm25"] = refreshed
        ctx.extras["bm25_generation"] = generation
        ctx.extras["bm25_chunk_count"] = refreshed.size
        return refreshed
