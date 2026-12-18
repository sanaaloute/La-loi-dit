"""Token-safe embedding batching (backend/core/embeddings.py).

Dense French OCR runs ≈1 token/char, so a count-only batch of 1400-char
children overflows the embedding model's 8192-token context. Batches must
respect both the count cap and the char budget, without reordering texts.
"""

import pytest

from backend.core.config import Settings
from backend.core.embeddings import LiteLLMEmbeddings


class _RecordingEmbeddings(LiteLLMEmbeddings):
    def __init__(self, settings):
        super().__init__(settings)
        self.batches: list[list[str]] = []

    async def _embed_batch(self, texts):
        self.batches.append(list(texts))
        return [[float(i)] for i, _ in enumerate(texts)]


def _settings() -> Settings:
    return Settings(
        embedding_batch_size=4,
        embedding_batch_max_chars=1000,
        embedding_dimension=8,
    )


@pytest.mark.asyncio
async def test_batches_respect_char_budget_and_order():
    emb = _RecordingEmbeddings(_settings())
    texts = ["a" * 600, "b" * 600, "c" * 300, "d" * 700, "e" * 100]
    vectors = await emb.embed(texts)

    assert [len(v) for v in vectors] == [1] * 5
    joined = [t for batch in emb.batches for t in batch]
    assert joined == texts  # order preserved
    for batch in emb.batches:
        assert sum(len(t) for t in batch) <= 1000 or len(batch) == 1
    assert emb.batches[0] == ["a" * 600]  # 600+600 would overflow the budget
    assert emb.batches[1] == ["b" * 600, "c" * 300]  # 600+300 fits


@pytest.mark.asyncio
async def test_batches_respect_count_cap():
    emb = _RecordingEmbeddings(_settings())
    texts = ["x"] * 9
    await emb.embed(texts)
    assert [len(b) for b in emb.batches] == [4, 4, 1]


@pytest.mark.asyncio
async def test_oversized_single_text_is_truncated_to_budget():
    # A lone text beyond the char budget would overflow the model's context
    # window and fail the whole call; it is truncated instead of sent raw.
    emb = _RecordingEmbeddings(_settings())
    texts = ["a" * 5000, "b" * 10]
    await emb.embed(texts)
    assert emb.batches == [["a" * 1000], ["b" * 10]]


@pytest.mark.asyncio
async def test_pipeline_embeds_children_only(tmp_path):
    # Parents (whole articles, possibly beyond the embedding context window)
    # and headings get a zero vector: retrieval filters on role="child".
    from types import SimpleNamespace

    from backend.core.models import EvidenceChunk
    from backend.ingestion.pipeline import IngestionPipeline

    class _Fake:
        dimension = 4

        def __init__(self):
            self.texts: list[str] = []

        async def embed(self, texts):
            self.texts.extend(texts)
            return [[1.0] * 4 for _ in texts]

    embedder = _Fake()
    ctx = SimpleNamespace(
        settings=SimpleNamespace(data_dir=tmp_path, embedding_model="fake-model"),
        embedder=embedder,
    )
    pipe = IngestionPipeline(ctx)
    chunks = [
        EvidenceChunk(document_id="d", content="LONG PARENT " * 500, metadata={"role": "parent"}),
        EvidenceChunk(document_id="d", content="child one", metadata={"role": "child"}),
        EvidenceChunk(document_id="d", content="child two", metadata={"role": "child"}),
        EvidenceChunk(document_id="d", content="TITRE I", metadata={"role": "heading"}),
    ]
    vectors = await pipe._embed(chunks)
    assert embedder.texts == ["child one", "child two"]
    assert vectors[0] == [0.0] * 4
    assert vectors[3] == [0.0] * 4
    assert vectors[1] == [1.0] * 4
    assert vectors[2] == [1.0] * 4


@pytest.mark.asyncio
async def test_wedged_embedding_call_is_bounded(monkeypatch):
    # Regression: an ESTABLISHED but silent connection must not freeze the
    # event loop forever — the asyncio-level hard cap bounds the call even
    # when litellm's own timeout does not fire.
    import asyncio as _a

    import litellm as _lt

    async def _never_returns(**kwargs):
        await _a.sleep(3600)

    monkeypatch.setattr(_lt, "aembedding", _never_returns)
    settings = Settings(embedding_dimension=8, llm_timeout_seconds=0.05)
    emb = LiteLLMEmbeddings(settings)
    with pytest.raises(_a.TimeoutError):
        await emb._embed_batch(["hello"])


@pytest.mark.asyncio
async def test_openrouter_upstream_pin(monkeypatch):
    # LEGAL_AI_EMBEDDING_UPSTREAM pins the OpenRouter upstream provider in the
    # direct-HTTP request body (litellm drops extra_body for embeddings, so
    # OpenRouter models bypass litellm entirely).
    import httpx

    captured: dict = {}

    class _Resp:
        status_code = 200
        text = "{}"

        def json(self):
            return {"data": [{"embedding": [0.1]}]}

        def raise_for_status(self):
            return None

    async def fake_post(self, url, json=None, headers=None, **kwargs):
        captured["url"] = url
        captured["json"] = json
        return _Resp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    base = dict(
        embedding_dimension=8,
        embedding_model="openrouter/qwen/qwen3-embedding-8b",
        openrouter_api_key="sk-or-test",
        embedding_api_base="",  # force the OpenRouter default, not the dev .env override
    )
    pinned = LiteLLMEmbeddings(Settings(embedding_upstream="deepinfra", **base))
    await pinned._embed_batch(["hello"])
    assert captured["url"] == "https://openrouter.ai/api/v1/embeddings"
    assert captured["json"]["provider"] == {"only": ["deepinfra"]}
    assert captured["json"]["model"] == "qwen/qwen3-embedding-8b"

    captured.clear()
    unpinned = LiteLLMEmbeddings(Settings(**base))
    await unpinned._embed_batch(["hello"])
    assert "provider" not in captured["json"]


@pytest.mark.asyncio
async def test_empty_inputs_are_zero_filled_not_sent():
    # An empty chunk text must not be sent to the provider (HTTP 400
    # "Too small: expected string to have >=1 characters"); it gets a zero
    # vector while real texts are embedded normally.
    emb = _RecordingEmbeddings(_settings())
    vectors = await emb.embed(["real text", "", "   ", "more text"])
    assert len(vectors) == 4
    assert vectors[1] == [0.0] * 8
    assert vectors[2] == [0.0] * 8
    assert vectors[0] != [0.0] * 8 and vectors[3] != [0.0] * 8
    sent = [t for batch in emb.batches for t in batch]
    assert all(t.strip() for t in sent)
