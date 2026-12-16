"""Afrikia / OpenRouter (OpenAI-compatible) and mock chat clients on LiteLLM.

Production chat uses OpenRouter; local development defaults to the private
Afrikia provider. Both are OpenAI-compatible chat-completions endpoints guarded
by bearer keys. The mock provider stays available for offline tests and
development. Embeddings and transcription use separate adapters; their
configuration is intentionally outside this module.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncIterator, Optional, Type, TypeVar

import litellm
from pydantic import BaseModel

from backend.core.config import Settings
from backend.core.exceptions import LLMError
from backend.observability.langfuse_client import litellm_trace_metadata

T = TypeVar("T", bound=BaseModel)

litellm.drop_params = True

# LiteLLM route per configured provider. Afrikia speaks the OpenAI
# chat-completions protocol, so its models go through LiteLLM's openai route
# against the Afrikia base URL. OpenRouter has a native LiteLLM route that
# also accepts its vendor-prefixed model ids (``anthropic/...``, ``qwen/...``).
PROVIDER_PREFIXES = {
    "afrikia": "openai/",
    "openrouter": "openrouter/",
    "mock": "mock/",
}

PROVIDER_DEFAULT_API_BASES = {
    "afrikia": "https://afrikia.neobytech.net/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}

# Role-to-model assignments follow the client guide's role split (routing,
# planning, analysis & synthesis). nemotron-3-nano and gemma4-e4b are reasoning
# models: reasoning is ON for analysis/synthesis (its ``reasoning_content``
# streams to the chat UI) and explicitly OFF for the router, where one
# classification call per question must stay fast. The provider caps reasoning
# server-side at 1024 tokens, so role max_tokens cover the final answer.
CLASSIFICATION_MODEL = "qwen2.5-7b"
PLANNER_MODEL = "qwen2.5-7b"
SYNTHESIS_MODEL = "nemotron-3-nano"
ROUTER_MODEL = "gemma4-e4b"

ROLE_MODEL_CONFIGS: dict[str, dict[str, Any]] = {
    "router": {
        "model": ROUTER_MODEL,
        "max_tokens": 2048,
        "temperature": 0.0,
        # Reasoning stays on (provider default): its thinking streams to the
        # UI like every other agent's.
    },
    "classification": {
        "model": CLASSIFICATION_MODEL,
        "max_tokens": 2048,
        "temperature": 0.0,
    },
    "planner": {
        "model": PLANNER_MODEL,
        "max_tokens": 2048,
        "temperature": 0.3,
    },
    "analysis": {
        "model": SYNTHESIS_MODEL,
        # 1024-token server reasoning cap + room for full case-analysis notes.
        "max_tokens": 8192,
        "temperature": 0.2,
        "timeout_seconds": 120.0,
    },
    "synthesis": {
        "model": SYNTHESIS_MODEL,
        # Legal answers must never be truncated; reasoning is capped
        # server-side, so this budget is essentially all answer. Requires a
        # model-server context of ~24k+ tokens per slot (32768 recommended).
        "max_tokens": 16384,
        # Near-deterministic drafting: at 0.7 the model drifted — repeating
        # conversation history and varying legal statements between runs.
        "temperature": 0.2,
    },
}


# Per-tier role models on multi-model providers (OpenRouter): DeepSeek v4
# Flash for every role on every tier for now. The Cabinet frontier synthesis
# (anthropic/claude-sonnet-4.5) is TEMPORARILY replaced by v4 Flash too:
# OpenAI/Google/Anthropic models are restricted on our OpenRouter account —
# restore Claude as the Cabinet synthesis once the restriction is lifted.
# These deltas apply AFTER the global env overrides, so Cabinet keeps its
# model even when LEGAL_AI_LLM_MODEL_SYNTHESIS is set.
_TIER_DEEPSEEK = {
    "router": "deepseek/deepseek-v4-flash",
    "classification": "deepseek/deepseek-v4-flash",
    "planner": "deepseek/deepseek-v4-flash",
    "analysis": "deepseek/deepseek-v4-flash",
    "synthesis": "deepseek/deepseek-v4-flash",
}
TIER_ROLE_MODELS: dict[str, dict[str, dict[str, str]]] = {
    "openrouter": {
        "gratuit": dict(_TIER_DEEPSEEK),
        "pro": dict(_TIER_DEEPSEEK),
        "cabinet": dict(_TIER_DEEPSEEK),
    },
}


def role_model_configs(settings: Settings, tier: Optional[str] = None) -> dict[str, dict[str, Any]]:
    """ROLE_MODEL_CONFIGS with model overrides applied, in precedence order:

    1. the built-in constants (Afrikia development defaults);
    2. the global ``LEGAL_AI_LLM_MODEL_*`` env overrides (the default lineup);
    3. the per-tier deltas of ``TIER_ROLE_MODELS`` (frontier synthesis stays a
       Cabinet privilege even when an env override sets a global synthesis);
    4. the operator's ``LEGAL_AI_LLM_TIER_MODELS_JSON`` tier remap.

    Only the model id is overridden — per-role token budgets, temperatures and
    timeouts stay as defined above.
    """
    overrides = {
        "router": settings.llm_model_router,
        "classification": settings.llm_model_classification,
        "planner": settings.llm_model_planner,
        "analysis": settings.llm_model_analysis,
        "synthesis": settings.llm_model_synthesis,
    }
    configs = {role: dict(config) for role, config in ROLE_MODEL_CONFIGS.items()}
    for role, model in overrides.items():
        if model and model.strip():
            configs[role]["model"] = model.strip()
    tier_key = (tier or "").strip().lower()
    if not tier_key:
        # System/background calls (ingestion classification, offline scripts)
        # carry no user tier: give them the provider's base-tier lineup so
        # they never fall back to the Afrikia-only dev defaults on providers
        # whose models live under different ids (OpenRouter).
        tier_key = "gratuit"
    if tier_key:
        provider = (settings.llm_provider or "").strip().lower()
        tier_models = dict(TIER_ROLE_MODELS.get(provider, {}).get(tier_key, {}))
        raw_remap = settings.llm_tier_models_json
        if raw_remap:
            try:
                remap = json.loads(raw_remap).get(tier_key, {})
            except ValueError:
                remap = {}
            if isinstance(remap, dict):
                tier_models.update(remap)
        for role, model in tier_models.items():
            if model and str(model).strip() and role in configs:
                configs[role]["model"] = str(model).strip()
    return configs


def default_llm_api_base() -> str:
    """Public Afrikia endpoint, reachable from the host and from Docker."""
    return PROVIDER_DEFAULT_API_BASES["afrikia"]


class LLMClient:
    """Thin async wrapper with JSON-mode parsing and one corrective retry."""

    def __init__(
        self,
        settings: Settings,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        role_options: Optional[dict[str, Any]] = None,
    ):
        self.settings = settings
        self.provider = (provider or settings.llm_provider).lower()
        if self.provider not in PROVIDER_PREFIXES:
            raise ValueError(f"unsupported chat provider: {self.provider}")
        raw_model = model if model is not None else SYNTHESIS_MODEL
        namespace = f"{self.provider}/"
        if raw_model.startswith(namespace):
            raw_model = raw_model[len(namespace):]
        self.model = f"{PROVIDER_PREFIXES[self.provider]}{raw_model}"
        self.api_key = settings.llm_api_key if api_key is None else api_key
        self.api_base = api_base if api_base is not None else settings.llm_api_base
        if self.provider == "afrikia":
            if not self.api_key:
                self.api_key = settings.afrikia_api_key
            if not self.api_base:
                self.api_base = default_llm_api_base()
        elif self.provider == "openrouter":
            if not self.api_key:
                self.api_key = settings.openrouter_api_key
            if not self.api_base:
                self.api_base = PROVIDER_DEFAULT_API_BASES["openrouter"]
        self.role_options = dict(role_options or {})
        self.timeout_seconds = self.role_options.get("timeout_seconds", settings.llm_timeout_seconds)
        # Cumulative token metering across calls on this instance. Read as a
        # delta around one request when the client is shared (mock mode).
        self.usage_totals: dict[str, int] = {"tokens_in": 0, "tokens_out": 0}
        # Same metering split by routed model id (role clients share this dict
        # like usage_totals): AI credits are priced per model.
        self.usage_by_model: dict[str, dict[str, int]] = {}
        # Subscription tier this client serves; set by model_router.resolve_llm
        # and read by model_roles for per-tier role models.
        self.user_tier: Optional[str] = None

    # ------------------------------------------------------------------
    @staticmethod
    def _estimate_tokens(text: str) -> int:
        """Offline heuristic (~4 chars/token) used for mock/usage-less calls."""
        return max(1, len(text) // 4) if text else 0

    def _record_usage(self, system: str, user: str, completion: str, usage: Any) -> None:
        """Accumulate one call's tokens (provider usage when available)."""
        tokens_in = getattr(usage, "prompt_tokens", None)
        tokens_out = getattr(usage, "completion_tokens", None)
        if tokens_in is None and isinstance(usage, dict):
            tokens_in = usage.get("prompt_tokens")
            tokens_out = usage.get("completion_tokens")
        try:
            tokens_in = int(tokens_in)  # type: ignore[arg-type]
            tokens_out = int(tokens_out)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            tokens_in = tokens_out = None  # absent/mocked usage -> estimate
        if tokens_in is not None and tokens_out is not None:
            self.usage_totals["tokens_in"] += tokens_in
            self.usage_totals["tokens_out"] += tokens_out
        else:
            tokens_in = self._estimate_tokens(system) + self._estimate_tokens(user)
            tokens_out = self._estimate_tokens(completion)
            self.usage_totals["tokens_in"] += tokens_in
            self.usage_totals["tokens_out"] += tokens_out
        bucket = self.usage_by_model.setdefault(self.model, {"tokens_in": 0, "tokens_out": 0})
        bucket["tokens_in"] += tokens_in
        bucket["tokens_out"] += tokens_out

    def _generation_kwargs(
        self,
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "temperature": (
                self.role_options.get("temperature", self.settings.llm_temperature)
                if temperature is None
                else temperature
            ),
            "max_tokens": max_tokens or self.role_options.get("max_tokens", self.settings.llm_max_tokens),
        }
        effort = self.role_options.get("reasoning_effort")
        if effort:
            kwargs["reasoning_effort"] = effort
        return kwargs

    # ------------------------------------------------------------------
    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
    ) -> str:
        if self.provider == "mock":
            result = self._mock_complete(system, user)
            self._record_usage(system, user, result, None)
            return result
        request_timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "timeout": request_timeout,
            "num_retries": 0,
            "metadata": litellm_trace_metadata(),
            **self._generation_kwargs(temperature, max_tokens),
        }
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.api_base:
            kwargs["api_base"] = self.api_base
        # One bounded retry on transient failures: the provider occasionally
        # stalls a single upstream request (connection open, no response) or
        # returns a retryable 5xx (Cloudflare 502/503 arrive wrapped as a
        # generic APIError with a status_code, NOT as litellm.BadGatewayError).
        # Without a retry that one blip fails the whole graph node. Same
        # policy as the embedding adapter in core/embeddings.py.
        # Use getattr(...) because litellm exception classes are lazily loaded
        # and some names differ across installed versions.
        transient = tuple(
            exc_cls
            for exc_cls in (
                asyncio.TimeoutError,
                getattr(litellm, "APIConnectionError", None),
                getattr(litellm, "Timeout", None),
                getattr(litellm, "InternalServerError", None),
                getattr(litellm, "BadGatewayError", None),
                getattr(litellm, "RateLimitError", None),
                getattr(litellm, "ServiceUnavailableError", None),
            )
            if exc_cls is not None
        )

        def _is_transient(exc: Exception) -> bool:
            if isinstance(exc, transient):
                return True
            status = getattr(exc, "status_code", None)
            return isinstance(status, int) and status >= 500

        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                resp = await asyncio.wait_for(
                    litellm.acompletion(**kwargs), timeout=request_timeout
                )
                content = resp.choices[0].message.content or ""
                self._record_usage(system, user, content, getattr(resp, "usage", None))
                return content
            except Exception as exc:
                if not _is_transient(exc):  # non-transient provider/request errors
                    raise LLMError(f"LLM call failed ({self.model}): {exc}") from exc
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(2.0)
        raise LLMError(f"LLM call failed ({self.model}): {last_exc}") from last_exc

    async def complete_stream(
        self,
        system: str,
        user: str,
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
    ) -> AsyncIterator[tuple[str, str]]:
        """Stream one completion as ``("reasoning" | "content", text)`` deltas.

        Reasoning-capable models emit their thinking as ``reasoning_content``
        chunks ahead of the answer; other models only yield ``content``. The
        mock provider yields its deterministic completion as a single content
        delta so offline runs stay byte-identical. No in-stream retry: once a
        delta has been emitted the caller owns the partial text, and on any
        failure it falls back to :meth:`complete`.
        """
        if self.provider == "mock":
            result = self._mock_complete(system, user)
            self._record_usage(system, user, result, None)
            if result:
                # A fixed reasoning chunk keeps the streaming/thinking pipeline
                # exercised in offline runs (the real reasoning models stream
                # their thinking ahead of the answer).
                yield ("reasoning", "Réflexion hors ligne.")
                yield ("content", result)
            return
        request_timeout = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        # The OpenAI client is used directly (not litellm.acompletion): with
        # openai>=3 installed, litellm's streaming parser drops reasoning-only
        # chunks, so reasoning_content never reached the caller (observed with
        # litellm 1.53.1 + openai 3.31 in the Docker image).
        from openai import AsyncOpenAI

        generation = self._generation_kwargs(temperature, max_tokens)
        request: dict[str, Any] = {
            "model": self.model.split("/", 1)[-1],  # strip the openai/ prefix
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": True,
            # Ask for a final usage chunk.
            "stream_options": {"include_usage": True},
            "temperature": generation["temperature"],
            "max_tokens": generation["max_tokens"],
        }
        if generation.get("reasoning_effort"):
            request["reasoning_effort"] = generation["reasoning_effort"]
        client = AsyncOpenAI(
            api_key=self.api_key or "unused",
            base_url=self.api_base or None,
            timeout=request_timeout,
            max_retries=0,
        )
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        usage: Any = None
        try:
            stream = await asyncio.wait_for(
                client.chat.completions.create(**request), timeout=request_timeout
            )
            iterator = stream.__aiter__()
            while True:
                try:
                    # Per-chunk deadline: a mid-stream stall must fail the node
                    # the same way a hung non-streaming call would.
                    chunk = await asyncio.wait_for(iterator.__anext__(), timeout=request_timeout)
                except StopAsyncIteration:
                    break
                if getattr(chunk, "usage", None):
                    usage = chunk.usage
                choices = getattr(chunk, "choices", None) or []
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue
                # Afrikia emits ``reasoning_content``; OpenRouter's
                # thinking-capable models emit ``reasoning`` instead.
                reasoning = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
                if reasoning:
                    reasoning_parts.append(reasoning)
                    yield ("reasoning", reasoning)
                content = getattr(delta, "content", None)
                if content:
                    content_parts.append(content)
                    yield ("content", content)
        except Exception as exc:
            raise LLMError(f"LLM stream failed ({self.model}): {exc}") from exc
        self._record_usage(system, user, "".join(content_parts) or "".join(reasoning_parts), usage)

    async def complete_json(self, system: str, user: str, schema: Type[T]) -> T:
        """Ask for JSON and validate against `schema`; one corrective retry (max retry = 1)."""
        json_system = (
            f"{system}\n\nYou MUST answer with a single valid JSON object matching this "
            f"JSON Schema, no prose, no markdown fences:\n{json.dumps(schema.model_json_schema(), default=str)}"
        )
        raw = await self.complete(json_system, user)
        try:
            return schema.model_validate(self._extract_json(raw))
        except Exception:
            fix = f"Your previous answer was not valid JSON. Return ONLY the JSON object.\nPrevious answer:\n{raw}"
            raw2 = await self.complete(json_system, fix)
            try:
                return schema.model_validate(self._extract_json(raw2))
            except Exception as exc:
                raise LLMError(f"LLM returned invalid JSON for {schema.__name__}: {exc}") from exc

    # ------------------------------------------------------------------
    # Tool-calling (function calling) support
    # ------------------------------------------------------------------

    class ToolCallResponse:
        """Result of a single completion: either final text or requested tool calls."""

        def __init__(
            self,
            final_text: Optional[str] = None,
            tool_calls: Optional[list[dict[str, Any]]] = None,
            raw: str = "",
        ):
            self.final_text = final_text
            self.tool_calls = tool_calls or []
            self.raw = raw

    async def complete_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> "LLMClient.ToolCallResponse":
        """Ask the LLM to either use a tool or return final text.

        Native OpenAI-compatible tool calling is attempted first; manual JSON
        mode remains the deterministic fallback if the native call fails.
        """
        if self.provider == "mock":
            return self._mock_complete_tools(messages, tools)

        if tools:
            try:
                return await self._native_tools(messages, tools, temperature, max_tokens)
            except Exception:
                pass

        return await self._manual_tool_completion(messages, tools, temperature, max_tokens)

    def _build_manual_tool_prompt(self, messages: list[dict[str, str]], tools: list[dict[str, Any]]) -> tuple[str, str]:
        """Return (system, user) for a manual JSON tool-calling prompt."""
        system_lines = [
            "You are a helpful assistant with access to tools.  You must decide whether to use a tool or answer directly.",
            "When you use a tool, output ONLY a JSON object: {\"tool_calls\": [{\"name\": \"...\", \"arguments\": {...}}]}.",
            "When you have enough information to answer, output ONLY a JSON object: {\"final_text\": \"...\"}.",
            "Do not include any prose, markdown fences or explanation outside the JSON.",
            "\nAvailable tools:\n",
        ]
        for tool in tools:
            fn = tool.get("function", tool)
            system_lines.append(f"- {fn.get('name')}: {fn.get('description')}")
            system_lines.append(f"  parameters: {json.dumps(fn.get('parameters', {}), ensure_ascii=False)}")
        system = "\n".join(system_lines)
        user_parts = []
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content", "")
            if role == "system":
                continue
            user_parts.append(f"[{role}] {content}")
        return system, "\n\n".join(user_parts)

    async def _manual_tool_completion(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> "LLMClient.ToolCallResponse":
        system, user = self._build_manual_tool_prompt(messages, tools)
        raw = await self.complete(system, user, temperature=temperature, max_tokens=max_tokens)
        return self._parse_tool_response(raw)

    def _parse_tool_response(self, raw: str) -> "LLMClient.ToolCallResponse":
        """Parse a JSON response that may contain tool_calls or final_text."""
        text = raw.strip()
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        start = min([i for i in (text.find("{"), text.find("[")) if i != -1], default=-1)
        if start == -1:
            # No JSON found; treat the whole response as final text.
            return self.ToolCallResponse(final_text=raw, raw=raw)
        try:
            payload = json.loads(text[start:])
        except Exception:
            return self.ToolCallResponse(final_text=raw, raw=raw)

        if isinstance(payload, dict):
            if "final_text" in payload and payload["final_text"] is not None:
                return self.ToolCallResponse(final_text=str(payload["final_text"]), raw=raw)
            if "tool_calls" in payload:
                return self.ToolCallResponse(tool_calls=list(payload["tool_calls"]), raw=raw)
        # If the payload is a bare list of tool calls, accept it too.
        if isinstance(payload, list):
            return self.ToolCallResponse(tool_calls=payload, raw=raw)
        return self.ToolCallResponse(final_text=raw, raw=raw)

    async def _native_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
        temperature: Optional[float],
        max_tokens: Optional[int],
    ) -> "LLMClient.ToolCallResponse":
        """Native OpenAI-compatible tool calling via LiteLLM."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "timeout": self.timeout_seconds,
            "num_retries": 0,
            "metadata": litellm_trace_metadata(),
            **self._generation_kwargs(temperature, max_tokens),
        }
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.api_base:
            kwargs["api_base"] = self.api_base
        try:
            response = await asyncio.wait_for(
                litellm.acompletion(**kwargs),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            raise LLMError(
                f"LLM tool call timed out after {self.timeout_seconds}s ({self.model})"
            ) from exc
        except Exception as exc:
            raise LLMError(f"LLM tool call failed ({self.model}): {exc}") from exc
        message = response.choices[0].message
        if getattr(message, "tool_calls", None):
            calls = []
            for tc in message.tool_calls:
                # OpenAI-style arguments are a JSON string; tool execution
                # validates them as a mapping, so parse here.
                arguments = getattr(tc.function, "arguments", "")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments) if arguments.strip() else {}
                    except ValueError:
                        arguments = {}
                calls.append({"name": tc.function.name, "arguments": arguments})
            return self.ToolCallResponse(tool_calls=calls, raw=str(message))
        content = message.content or ""
        return self.ToolCallResponse(final_text=content, raw=content)

    def _mock_complete_tools(
        self,
        messages: list[dict[str, str]],
        tools: list[dict[str, Any]],
    ) -> "LLMClient.ToolCallResponse":
        """Mock tool-calling: infer intent from the last user message and system.

        The planner is bounded: if the conversation already contains tool results,
        the mock produces a final plan JSON instead of calling tools forever.
        """
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last_user = m.get("content", "")
                break
        system = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
        s = system.lower()

        # Detect whether tool results have already been observed in the loop.
        has_tool_results = any(
            "tool results" in (m.get("content", "").lower())
            or m.get("role") == "tool"
            for m in messages
        )

        if "retrieval plan" in s or "plan" in s or "build_search_tasks" in s:
            if has_tool_results:
                # Produce a final structured plan after the tools have run.
                return self.ToolCallResponse(
                    final_text=json.dumps(
                        {
                            "sub_questions": [last_user[:200]],
                            "tasks": [
                                {"kind": "vector", "query": last_user[:200], "top_k": 8, "filters": {}},
                                {"kind": "keyword", "query": last_user[:200], "top_k": 8, "filters": {}},
                            ],
                            "legal_domains": [],
                            "retrieval_language": "fr",
                            "response_language": "fr",
                            "scenario_date": None,
                            "rationale": "mock planner: final plan after tools",
                        }
                    )
                )
            return self.ToolCallResponse(
                tool_calls=[{"name": "build_search_tasks", "arguments": {"query": last_user[:200], "top_k": 8}}],
            )
        if "reason" in s or "analyze" in s:
            return self.ToolCallResponse(
                final_text="Analyse fondée exclusivement sur les extraits de preuve fournis.",
            )
        if "reflect" in s or "self-critique" in s:
            return self.ToolCallResponse(
                final_text=json.dumps(
                    {
                        "complete": True,
                        "answered_all_questions": True,
                        "all_claims_cited": True,
                        "contradictions_found": False,
                        "issues": [],
                        "should_retry_retrieval": False,
                        "retry_query": None,
                    }
                ),
            )
        if "respond" in s or "answer" in s or "rédige" in s or "draft" in s:
            return self.ToolCallResponse(final_text="")
        # Default: if there are tools, call the first plausible one; otherwise final empty.
        if tools:
            first = tools[0].get("function", tools[0]).get("name", "")
            return self.ToolCallResponse(tool_calls=[{"name": first, "arguments": {}}])
        return self.ToolCallResponse(final_text="")

    # ------------------------------------------------------------------
    @staticmethod
    def _extract_json(raw: str) -> Any:
        text = raw.strip()
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        start = min([i for i in (text.find("{"), text.find("[")) if i != -1], default=-1)
        if start == -1:
            raise ValueError("no JSON found in LLM output")
        return json.loads(text[start:])

    # ------------------------------------------------------------------
    def _mock_complete(self, system: str, user: str) -> str:
        """Deterministic offline completions keyed off the system prompt.

        Lets the full graph run end-to-end in tests and demos without any
        API key, while never inventing legal content: the mock response
        generator only restates evidence it was actually given.
        """
        s = system.lower()
        top_k = self.settings.default_top_k
        if "traducteur" in s:
            # Language gate (QUERY_TRANSLATE_SYSTEM): no real translator
            # offline, so translation is a no-op echo — the pipeline keeps
            # running deterministically on the original query.
            return json.dumps({"language": "fr", "french": user[len("Texte: "):] if user.startswith("Texte: ") else user})
        if "conversation directe" in s:
            # Direct-route conversational answer (query router short-circuit,
            # RESPONSE_DIRECT_SYSTEM): a canned polite reply keeps offline
            # runs deterministic without inventing legal content.
            return (
                "Bonjour ! Je suis votre assistant de recherche juridique pour le "
                "Burkina Faso. Posez-moi une question juridique et je chercherai la "
                "réponse dans les sources officielles indexées (Constitution, codes, "
                "lois, Journal Officiel, OHADA). Mes réponses sont fournies à titre "
                "informatif et ne constituent pas un avis juridique."
            )
        if "retrieval plan" in s or "plan the searches" in s:
            return json.dumps(
                {
                    "sub_questions": [user[:200]],
                    "tasks": [
                        {"kind": "vector", "query": user[:200], "top_k": top_k, "filters": {}},
                        {"kind": "keyword", "query": user[:200], "top_k": top_k, "filters": {}},
                    ],
                    "legal_domains": [],
                    "retrieval_language": "fr",
                    "response_language": "fr",
                    "scenario_date": None,
                    "rationale": "mock planner: default hybrid retrieval",
                }
            )
        if "reflect" in s or "self-critique" in s:
            return json.dumps(
                {
                    "complete": True,
                    "answered_all_questions": True,
                    "all_claims_cited": True,
                    "contradictions_found": False,
                    "issues": [],
                    "should_retry_retrieval": False,
                    "retry_query": None,
                }
            )
        if "reason" in s:
            return "Analyse fondée exclusivement sur les extraits de preuve fournis."
        if "respond" in s or "answer" in s or "rédige" in s:
            # A minimal citation-grounded answer, so tests exercise the real
            # LLM-synthesis path — there is no template fallback anymore.
            return self._mock_grounded_answer(user)
        if "document personnel" in s or "documents personnels" in s:
            # Dossier analysis (routers/dossiers.py): restate the excerpt.
            return self._mock_dossier_answer(user)
        return json.dumps({}) if "json" in s else ""

    #: Cap on each quoted excerpt in the mock answer (excerpts can be long).
    _MOCK_QUOTE_CHARS = 1500

    def _mock_dossier_answer(self, user: str) -> str:
        """Offline dossier analysis: restate the provided document excerpt."""
        match = re.search(
            r"DÉBUT DU DOCUMENT.*?---\s*(.*?)--- FIN DU DOCUMENT", user, re.DOTALL
        )
        excerpt = " ".join(match.group(1).split()) if match else ""
        if not excerpt:
            return "Le document fourni ne contient aucun texte exploitable."
        return (
            "Voici ce que contient le document fourni : « "
            + excerpt[:800]
            + " ». Cette analyse est fournie à titre informatif et ne constitue "
            "pas un conseil juridique."
        )

    def _mock_grounded_answer(self, user: str) -> str:
        """Quote each numbered evidence excerpt with its [n] citation marker.

        The mock never invents legal content: it restates only what the prompt
        actually provided, which keeps the offline pipeline deterministic while
        letting answer-level evaluation metrics (keyword relevance, issue
        coverage) see the same legal terms a real synthesis would carry.
        Returns "" when the prompt contains no numbered excerpt.
        """
        if "[1]" not in user:
            return ""
        lines = [
            "Sur la base des preuves fournies, la réponse à la question est "
            "établie comme suit [1]."
        ]
        # Excerpts are "[n] label: content" lines, the first prefixed by the
        # "Preuves:" header — anchor on the numbered line starts instead of
        # splitting blocks so the header cannot swallow excerpt [1].
        entries = re.findall(
            r"(?ms)^\[(\d+)\][^\n]*?:\s*(.+?)(?=^\[\d+\]|\Z)", user
        )
        for index, content in entries:
            quote = " ".join(content.split())
            lines.append(f"- {quote[: self._MOCK_QUOTE_CHARS]} [{index}]")
        if len(lines) == 1:
            return ""
        return "\n".join(lines)


def get_llm(settings: Settings) -> LLMClient:
    if settings.llm_provider.lower() == "mock":
        return LLMClient(settings)
    synthesis = role_model_configs(settings)["synthesis"]
    return LLMClient(
        settings,
        model=synthesis["model"],
        role_options=synthesis,
    )
