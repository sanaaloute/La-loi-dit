"""Embedding providers.

Production uses the configured OpenAI-compatible embedding model via
LiteLLM. When no API key is configured, a deterministic hashing embedder
keeps the whole stack (vector search, memory, tests) fully functional
offline — same interface, no external calls.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
from typing import Any, Optional, Protocol

import litellm
from backend.core.config import Settings
from backend.core.llm import PROVIDER_DEFAULT_API_BASES

# LiteLLM is chatty when an embedding model is not in its internal cost map;
# these calls succeed against OpenAI-compatible endpoints, so keep the logs useful
# without dumping provider-list banners to stdout.
litellm.set_verbose = False
litellm.suppress_debug_info = True
logging.getLogger("LiteLLM").setLevel(logging.WARNING)
logging.getLogger("litellm").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)



class EmbeddingProvider(Protocol):
    dimension: int

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class LiteLLMEmbeddings:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.dimension = settings.embedding_dimension

    async def embed(self, texts: list[str]) -> list[list[float]]:
        # Batched API calls: providers cap batch sizes (NVIDIA via OpenRouter
        # caps at 256); the default of 200 stays below that. Batches are also
        # char-budgeted: dense French OCR runs ≈1 token/char, so a count-only
        # batch of 1400-char children overflows the model's 8192-token ctx.
        batch_size = max(1, self.settings.embedding_batch_size)
        max_chars = max(500, self.settings.embedding_batch_max_chars)
        batches: list[list[str]] = []
        batch: list[str] = []
        batch_chars = 0
        for text in texts:
            if not text or not text.strip():
                # Never sent to the provider (it would reject the whole batch
                # with HTTP 400); the empty slot is zero-filled on output.
                continue
            if len(text) > max_chars:
                # A single text over the budget would go solo and overflow the
                # model's context window (seen: 12.7k tokens vs 8192), failing
                # the whole call — truncate to the budget instead.
                logger.warning("truncating oversized embed input: %d -> %d chars", len(text), max_chars)
                text = text[:max_chars]
            if batch and (len(batch) >= batch_size or batch_chars + len(text) > max_chars):
                batches.append(batch)
                batch, batch_chars = [], 0
            batch.append(text)
            batch_chars += len(text)
        if batch:
            batches.append(batch)
        # Concurrent batches: a 32-text call takes ~30-40s on the upstream, so
        # sequential batches made a big document take ~40 minutes. A small
        # semaphore cuts that to minutes without tripping rate limits.
        sem = asyncio.Semaphore(max(1, self.settings.embedding_concurrency))

        async def _one(batch: list[str]) -> list[list[float]]:
            async with sem:
                return await self._embed_batch(batch)

        results = await asyncio.gather(*[_one(b) for b in batches])
        flat = [vector for batch_vectors in results for vector in batch_vectors]
        # Providers reject empty input strings with HTTP 400 ("Too small:
        # expected string to have >=1 characters"), which used to fail the
        # whole batch — including every rerank pass that hit an empty chunk.
        # Embed only non-empty texts and zero-fill the empty slots so one
        # empty input never poisons the batch.
        zero = [0.0] * self.settings.embedding_dimension
        flat_iter = iter(flat)
        return [
            next(flat_iter) if text and text.strip() else list(zero)
            for text in texts
        ]

    async def _embed_batch(self, texts: list[str]) -> list[list[float]]:
        model = self.settings.embedding_model
        if model.startswith("openrouter/"):
            # LiteLLM drops extra_body on the embeddings path, so an upstream
            # pin would never reach OpenRouter through it. Call the
            # OpenAI-compatible endpoint directly instead.
            return await self._embed_openrouter_http(texts, model)
        embed_model = model
        if embed_model.startswith("openrouter/"):
            # LiteLLM's embedding() has no openrouter branch in this version
            # ("No valid embedding model args passed in"); OpenRouter exposes an
            # OpenAI-compatible /embeddings, so route through the openai provider.
            embed_model = "openai/" + embed_model[len("openrouter/"):]
        elif "/" not in embed_model:
            # Bare model id on an OpenAI-compatible endpoint (Afrikia): route
            # through LiteLLM's openai provider against the custom base URL.
            embed_model = "openai/" + embed_model
        kwargs = {"model": embed_model, "input": texts}
        if model.startswith("openrouter/"):
            # NVIDIA embedding models reject LiteLLM's default base64 encoding.
            kwargs["encoding_format"] = "float"
        # Dedicated embedding credentials first, then provider-specific keys,
        # then the main LLM/Afrikia key (single-provider setups).
        if self.settings.embedding_api_key:
            kwargs["api_key"] = self.settings.embedding_api_key
        elif model.startswith("openrouter/") and self.settings.openrouter_api_key:
            kwargs["api_key"] = self.settings.openrouter_api_key
        elif self.settings.llm_api_key:
            kwargs["api_key"] = self.settings.llm_api_key
        elif self.settings.afrikia_api_key:
            kwargs["api_key"] = self.settings.afrikia_api_key
        if self.settings.embedding_api_base:
            kwargs["api_base"] = self.settings.embedding_api_base
        elif model.startswith("openrouter/"):
            kwargs["api_base"] = "https://openrouter.ai/api/v1"
        elif self.settings.llm_api_base:
            kwargs["api_base"] = self.settings.llm_api_base
        elif self.settings.llm_provider == "afrikia":
            kwargs["api_base"] = PROVIDER_DEFAULT_API_BASES["afrikia"]
        # Auth/attribution headers LiteLLM does not add on its own:
        # - OpenRouter accepts optional rankings headers.
        extra_headers: dict[str, str] = {}
        if model.startswith("openrouter/"):
            # HTTP headers must be ASCII; the configured app name may not be.
            safe_app_name = self.settings.app_name.encode("ascii", "ignore").decode("ascii")
            extra_headers.setdefault("HTTP-Referer", safe_app_name)
            extra_headers.setdefault("X-Title", safe_app_name)
        if self.settings.embedding_connection_close:
            # Never reuse a pooled connection: a keep-alive socket that died
            # silently at the gateway hangs the request until the full timeout.
            extra_headers.setdefault("Connection", "close")
        if extra_headers:
            kwargs["extra_headers"] = extra_headers
        # Hard per-call timeout: without it a wedged embedding server (or a
        # dead keep-alive connection) hangs the coroutine forever and freezes
        # the whole ingestion run; a bounded failure marks the document
        # failed — re-ingestable — and the run continues with the next one.
        kwargs["timeout"] = self.settings.llm_timeout_seconds
        # asyncio-level hard cap around the call: litellm's own timeout does
        # not always fire (observed: an ESTABLISHED but silent Cloudflare
        # connection blocked a read for hours despite timeout=120), which
        # froze the whole event loop at 0% CPU. wait_for cancels the request
        # no matter what state the HTTP client is stuck in.
        hard_timeout = float(self.settings.llm_timeout_seconds) * 2
        # Bounded retries with backoff: the embedding provider occasionally
        # drops a connection mid-request; one transient hiccup must not fail
        # a whole document.
        transient = (
            litellm.APIConnectionError,
            litellm.Timeout,
            litellm.InternalServerError,
            litellm.RateLimitError,
            litellm.ServiceUnavailableError,
            asyncio.TimeoutError,
        )
        last_exc: Optional[Exception] = None
        for attempt in range(4):
            try:
                resp = await asyncio.wait_for(litellm.aembedding(**kwargs), timeout=hard_timeout)
                return [list(item["embedding"]) for item in resp.data]
            except transient as exc:
                last_exc = exc
                if attempt < 3:
                    await asyncio.sleep(3.0 * (attempt + 1))
        assert last_exc is not None
        raise last_exc

    async def _embed_openrouter_http(self, texts: list[str], model: str) -> list[list[float]]:
        """OpenRouter embeddings via direct HTTP (OpenAI-compatible endpoint).

        LiteLLM silently drops ``extra_body`` for embeddings, which makes the
        upstream-provider pin unusable through it. This path sends the pin in
        the request body, so OpenRouter routes to the stable upstream
        (DeepInfra) instead of flapping between providers that 502/429.
        """
        import httpx

        settings = self.settings
        body: dict[str, Any] = {
            "model": model[len("openrouter/") :],
            "input": texts,
            # NVIDIA embedding models reject LiteLLM's default base64 encoding.
            "encoding_format": "float",
        }
        if settings.embedding_upstream:
            body["provider"] = {"only": [settings.embedding_upstream]}
        api_key = (
            settings.openrouter_api_key or settings.llm_api_key or settings.afrikia_api_key or ""
        )
        safe_app_name = settings.app_name.encode("ascii", "ignore").decode("ascii")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "HTTP-Referer": safe_app_name,
            "X-Title": safe_app_name,
        }
        if settings.embedding_connection_close:
            headers["Connection"] = "close"
        api_base = (settings.embedding_api_base or "https://openrouter.ai/api/v1").rstrip("/")
        hard_timeout = float(settings.llm_timeout_seconds) * 2
        last_exc: Optional[Exception] = None
        for attempt in range(4):
            try:
                async with httpx.AsyncClient(timeout=float(settings.llm_timeout_seconds)) as client:
                    resp = await asyncio.wait_for(
                        client.post(f"{api_base}/embeddings", json=body, headers=headers),
                        timeout=hard_timeout,
                    )
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise RuntimeError(
                        f"embedding upstream HTTP {resp.status_code}: {resp.text[:200]}"
                    )
                resp.raise_for_status()
                data = resp.json()
                return [list(item["embedding"]) for item in data["data"]]
            except (httpx.HTTPError, asyncio.TimeoutError, RuntimeError) as exc:
                last_exc = exc
                if attempt < 3:
                    await asyncio.sleep(3.0 * (attempt + 1))
        assert last_exc is not None
        raise last_exc


class HashEmbeddings:
    """Deterministic bag-of-hashed-token-embeddings for offline dev/tests."""

    def __init__(self, dimension: int = 384):
        self.dimension = dimension

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = text.lower().split()
        for token in tokens:
            h = int(hashlib.sha256(token.encode()).hexdigest(), 16)
            vec[h % self.dimension] += 1.0
            # bigram signal for slightly better locality
            vec[(h >> 32) % self.dimension] += 0.5
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


def get_embedder(settings: Settings) -> EmbeddingProvider:
    # Use a real embedding model when either a dedicated embedding endpoint is
    # configured or a provider key exists (single-provider setups: Afrikia, or
    # an OpenRouter-served embedding model).
    if (
        settings.embedding_api_base
        or settings.embedding_api_key
        or (settings.llm_api_key and settings.llm_provider != "mock")
        or (settings.afrikia_api_key and settings.llm_provider != "mock")
        or (settings.embedding_model.startswith("openrouter/") and settings.openrouter_api_key)
    ):
        return LiteLLMEmbeddings(settings)
    return HashEmbeddings(settings.embedding_dimension)
