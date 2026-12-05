"""Fixed role-model resolution and shared daily-budget enforcement.

The request synthesis model and the structured graph roles are assigned from
``core.llm.role_model_configs(settings)`` — built-in Afrikia constants in
development, per-role settings overrides (OpenRouter ids) in production.
Caller-supplied model IDs are ignored: there is no catalog selection,
cheap-model routing, or external provider failover. Offline mock processes
keep ``ctx.llm`` for deterministic tests.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.core import catalog
from backend.core.config import Settings
from backend.core.exceptions import QuotaExceededError
from backend.core.llm import LLMClient, role_model_configs

DEFAULT_TIER = "gratuit"


def resolve_model_entry(
    ctx: Any,
    user: Any,
    requested_model: Optional[str] = None,
    query: Optional[str] = None,
) -> Optional[catalog.ModelEntry]:
    """Return the configured synthesis model; legacy selection inputs are inert."""
    _ = (user, requested_model, query)
    settings: Settings = ctx.settings
    provider = (settings.llm_provider or "").strip().lower()
    model = role_model_configs(settings)["synthesis"]["model"]
    return catalog.find_model(None, f"{provider}/{model}", settings=settings)


def resolve_llm(
    ctx: Any,
    user: Any,
    requested_model: Optional[str] = None,
    query: Optional[str] = None,
) -> LLMClient:
    """Build the configured synthesis client, or preserve the injected mock client.

    The fresh client shares ``ctx.llm``'s ``usage_totals`` dict so callers that
    meter against ``ctx.llm`` (the dossier endpoints) still see every token.
    """
    settings: Settings = ctx.settings
    if settings.llm_provider.lower() == "mock":
        return ctx.llm
    config = role_model_configs(settings)["synthesis"]
    client = LLMClient(settings, model=config["model"], role_options=config)
    base = getattr(ctx, "llm", None)
    if base is not None and hasattr(base, "usage_totals"):
        client.usage_totals = base.usage_totals
    return client


async def check_budget(user_store: Any, user: Any, settings: Settings) -> None:
    """Raise QuotaExceededError when the caller reached today's budget.

    Enforces both the daily token budget and the daily request count. Only
    authenticated DB users (user_id claim) are metered. A metering backend
    outage never blocks the answer path.
    """
    if user is None or not getattr(user, "user_id", None) or user_store is None:
        return
    await catalog.refresh_budget_overrides(user_store)
    tier_cfg = catalog.get_tier(None, settings=settings)
    token_budget = tier_cfg.get("daily_token_budget")
    request_budget = tier_cfg.get("daily_request_budget")
    try:
        today = await user_store.get_today_usage(user.user_id)
    except Exception:
        return
    tokens = today.get("tokens_in", 0) + today.get("tokens_out", 0)
    requests = today.get("requests", 0)
    if token_budget and tokens >= token_budget:
        raise QuotaExceededError("Quota journalier de tokens atteint. Réessayez demain.")
    if request_budget and requests >= request_budget:
        raise QuotaExceededError("Quota journalier de requêtes atteint. Réessayez demain.")
