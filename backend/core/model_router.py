"""Fixed role-model resolution and shared daily-budget / credit enforcement.

The request synthesis model and the structured graph roles are assigned from
``core.llm.role_model_configs(settings, tier)`` — built-in Afrikia constants
in development, OpenRouter lineups per subscription tier in production.
Caller-supplied model IDs are ignored: there is no catalog selection,
cheap-model routing, or external provider failover. Offline mock processes
keep ``ctx.llm`` for deterministic tests.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.core import catalog, pricing
from backend.core.config import Settings
from backend.core.exceptions import QuotaExceededError
from backend.core.llm import LLMClient, role_model_configs

DEFAULT_TIER = "gratuit"


def _user_tier(user: Any) -> str:
    tier = (getattr(user, "tier", "") or "").strip().lower()
    return tier if tier in catalog.TIER_ORDER else DEFAULT_TIER


def _is_admin(user: Any) -> bool:
    return str(getattr(user, "role", "")).lower().endswith("admin")


def resolve_model_entry(
    ctx: Any,
    user: Any,
    requested_model: Optional[str] = None,
    query: Optional[str] = None,
) -> Optional[catalog.ModelEntry]:
    """Return the caller's tier synthesis model; legacy selection inputs are inert."""
    _ = (requested_model, query)
    settings: Settings = ctx.settings
    provider = (settings.llm_provider or "").strip().lower()
    model = role_model_configs(settings, _user_tier(user))["synthesis"]["model"]
    return catalog.find_model(None, f"{provider}/{model}", settings=settings)


def resolve_llm(
    ctx: Any,
    user: Any,
    requested_model: Optional[str] = None,
    query: Optional[str] = None,
) -> LLMClient:
    """Build the caller's tier synthesis client, or preserve the injected mock.

    The fresh client shares ``ctx.llm``'s usage dicts so callers that meter
    against ``ctx.llm`` (the dossier endpoints) still see every token, and
    carries the user tier so graph role resolution picks the tier's models.
    """
    settings: Settings = ctx.settings
    if settings.llm_provider.lower() == "mock":
        return ctx.llm
    tier = _user_tier(user)
    config = role_model_configs(settings, tier)["synthesis"]
    client = LLMClient(settings, model=config["model"], role_options=config)
    client.user_tier = tier
    base = getattr(ctx, "llm", None)
    if base is not None:
        if hasattr(base, "usage_totals"):
            client.usage_totals = base.usage_totals
        if hasattr(base, "usage_by_model"):
            client.usage_by_model = base.usage_by_model
    return client


async def check_budget(user_store: Any, user: Any, settings: Settings) -> None:
    """Raise QuotaExceededError when the caller exhausted a budget.

    Enforces the tier's daily request count, the shared daily token ceiling,
    and — on credit-enabled providers — the monthly AI-credit balance (this
    call also lazily initialises/refreshes the caller's credit cycle). Only
    authenticated DB users (user_id claim) are metered; platform admins are
    unmetered. A metering backend outage never blocks the answer path.
    """
    if user is None or not getattr(user, "user_id", None) or user_store is None:
        return
    if _is_admin(user):
        return
    await catalog.refresh_budget_overrides(user_store)
    tier_cfg = catalog.get_tier(_user_tier(user), settings=settings)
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
    if pricing.credits_enabled(settings):
        try:
            state = await user_store.get_credit_state(user.user_id)
        except Exception:
            state = None
        if state is not None and state.get("balance", 0) <= 0:
            raise QuotaExceededError(
                "Crédits IA épuisés pour cette période. Passez au forfait "
                "supérieur ou attendez leur renouvellement mensuel."
            )
