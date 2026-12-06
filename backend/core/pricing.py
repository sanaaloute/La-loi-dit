"""AI-credit pricing: model token prices, credit math, enforcement gate.

1 crédit IA = ``CREDIT_VALUE_USD`` of model list-price cost. Prices below are
OpenRouter list prices per 1M tokens plus the ~5% credit top-up fee, so a
burned credit always covers real provider spend. Monthly allotments per tier
live in ``core.catalog`` (``monthly_credits``); they are sized so a full burn
costs ~64% of the subscription's net revenue, keeping the margin ≥30% after
~3% mobile-money aggregator fees.

Enforcement is automatic on multi-model paid providers (OpenRouter) and off
elsewhere (Afrikia dev runs on flat own-infra costs); ``credits_enabled`` in
settings forces either behaviour.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.core.config import Settings

#: Dollar value of one AI credit.
CREDIT_VALUE_USD = 0.01

#: USD per 1M tokens (input, output) by bare model id (no provider prefix).
MODEL_PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    # Cabinet frontier synthesis once the account restriction on
    # OpenAI/Google/Anthropic models lifts (also the DEFAULT fallback below).
    "anthropic/claude-sonnet-4.5": (3.15, 15.75),
    # Current lineup on every tier (OpenRouter-restriction fallback).
    "deepseek/deepseek-v4-flash": (0.0945, 0.189),
}

#: Unknown models are billed at frontier prices: never under-charge when a new
#: model id lands before this table is updated.
DEFAULT_PRICE_PER_MTOK: tuple[float, float] = (3.15, 15.75)

#: LiteLLM route prefixes that may wrap the bare model id in metered buckets.
_ROUTE_PREFIXES = ("openrouter/", "openai/")


def credits_enabled(settings: Settings) -> bool:
    """True when credit enforcement applies (auto-on for OpenRouter)."""
    if settings.credits_enabled is not None:
        return settings.credits_enabled
    return (settings.llm_provider or "").strip().lower() == "openrouter"


def bare_model(model: str) -> str:
    """Strip the LiteLLM route prefix (``openrouter/``, ``openai/``)."""
    for prefix in _ROUTE_PREFIXES:
        if model.startswith(prefix):
            return model[len(prefix):]
    return model


def credits_for_usage(model: str, tokens_in: int, tokens_out: int) -> float:
    """AI credits for one model's token usage."""
    price_in, price_out = MODEL_PRICES_PER_MTOK.get(bare_model(model), DEFAULT_PRICE_PER_MTOK)
    cost_usd = (tokens_in * price_in + tokens_out * price_out) / 1_000_000
    return cost_usd / CREDIT_VALUE_USD


def snapshot_usage_by_model(llm: Any) -> dict[str, dict[str, int]]:
    """Copy of the client's per-model usage buckets for a before/after delta."""
    return {model: dict(bucket) for model, bucket in getattr(llm, "usage_by_model", {}).items()}


def metered_credits(
    settings: Settings,
    after: dict[str, dict[str, int]],
    before: dict[str, dict[str, int]],
) -> float:
    """Credits consumed between two per-model snapshots (0 when disabled)."""
    if not credits_enabled(settings):
        return 0.0
    total = 0.0
    for model, bucket in after.items():
        prior = before.get(model, {})
        tokens_in = max(0, bucket.get("tokens_in", 0) - prior.get("tokens_in", 0))
        tokens_out = max(0, bucket.get("tokens_out", 0) - prior.get("tokens_out", 0))
        if tokens_in or tokens_out:
            total += credits_for_usage(model, tokens_in, tokens_out)
    return round(total, 4)


async def meter_request(
    user_store: Any,
    user: Any,
    llm: Any,
    before: dict[str, int],
    before_by_model: Optional[dict[str, dict[str, int]]],
    *,
    settings: Settings,
    query: str = "",
    answer: str = "",
) -> None:
    """Record one request's token usage and debit its AI credits.

    Shared by every endpoint's metering block. Never raises: metering must
    not break the answer path.
    """
    if not getattr(user, "user_id", None) or user_store is None or llm is None:
        return
    from backend.core.llm import LLMClient  # local: avoids an import cycle

    tokens_in = llm.usage_totals["tokens_in"] - before.get("tokens_in", 0)
    tokens_out = llm.usage_totals["tokens_out"] - before.get("tokens_out", 0)
    if tokens_in <= 0 and tokens_out <= 0:
        # Offline/mock runs short-circuit the LLM; keep metering realistic.
        tokens_in = LLMClient._estimate_tokens(query)
        tokens_out = LLMClient._estimate_tokens(answer)
    credits = metered_credits(settings, getattr(llm, "usage_by_model", {}), before_by_model or {})
    try:
        await user_store.record_usage(user.user_id, tokens_in, tokens_out, credits=credits)
    except Exception:
        pass
