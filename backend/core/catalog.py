"""Configured role-model descriptors and shared daily usage budget.

Users cannot select models or replace this catalog at runtime. The exposed
provider/models reflect ``settings.llm_provider`` and the per-role models from
``core.llm.role_model_configs`` (Afrikia constants in development, OpenRouter
ids in production). Legacy tier names remain only for old tokens and database
rows; quotas derive exclusively from the subscription tier.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from pydantic import BaseModel

from backend.core.config import Settings, get_settings
from backend.core.llm import CLASSIFICATION_MODEL, role_model_configs

logger = logging.getLogger(__name__)

TIER_ORDER = ["gratuit", "pro", "cabinet"]
DEFAULT_TIER = "gratuit"


class ModelEntry(BaseModel):
    """One fixed local role model exposed for read-only status."""

    id: str
    provider: str
    label: str = ""


_ALL_PROVIDERS = ["afrikia"]
_ALL_MODELS: list[dict[str, str]] = [
    {
        "id": f"afrikia/{CLASSIFICATION_MODEL}",
        "provider": "afrikia",
        "label": "Afrikia role model",
    },
]


def _configured_providers_models(settings: Settings) -> tuple[list[str], list[dict[str, str]]]:
    """Providers/models exposed for read-only status, derived from settings.

    The mock provider reports the Afrikia constants (its historical display)
    since there is no real model identity offline.
    """
    provider = (settings.llm_provider or "").strip().lower()
    if provider in ("", "mock"):
        return _ALL_PROVIDERS, _ALL_MODELS
    configs = role_model_configs(settings)
    models: dict[str, dict[str, str]] = {}
    for role in ("synthesis", "analysis", "router", "classification", "planner"):
        model = configs[role]["model"]
        models.setdefault(
            f"{provider}/{model}",
            {"id": f"{provider}/{model}", "provider": provider, "label": f"{provider} role model"},
        )
    return [provider], list(models.values())

_SHARED_CONFIG: dict[str, Any] = {
    "providers": _ALL_PROVIDERS,
    "models": _ALL_MODELS,
    "features": {"export": ["md", "pdf", "word", "csv"], "drafting": True, "priority": True},
}
# Per-tier budgets. ``monthly_credits`` is the AI-credit allotment for one
# 30-day cycle (1 credit = $0.01 of model list-price cost, see core.pricing);
# allotments are sized for a ≥30% margin on the subscription price. The daily
# token ceiling is a shared anti-abuse backstop only — credits are the real cap
# and there is deliberately no daily request-count limit.
_TIER_BUDGETS: dict[str, dict[str, int]] = {
    "gratuit": {"daily_token_budget": 5_000_000, "monthly_credits": 60},
    "pro": {"daily_token_budget": 5_000_000, "monthly_credits": 500},
    "cabinet": {"daily_token_budget": 5_000_000, "monthly_credits": 1500},
}
_RATE_LIMITS: dict[str, dict[str, int]] = {
    "gratuit": {"rate_limit_per_minute": 120, "rate_limit_per_second": 3},
    "pro": {"rate_limit_per_minute": 120, "rate_limit_per_second": 3},
    "cabinet": {"rate_limit_per_minute": 600, "rate_limit_per_second": 10},
}
_TIER_CONFIG: dict[str, dict[str, Any]] = {
    tier: {**_SHARED_CONFIG, **_TIER_BUDGETS[tier], **_RATE_LIMITS[tier]} for tier in TIER_ORDER
}

_DEV_RATE_LIMIT_PER_MINUTE = 10_000
_DEV_RATE_LIMIT_PER_SECOND = 10_000

TIER_CATALOG: dict[str, dict[str, Any]] = {
    tier: {
        "providers": cfg["providers"],
        "models": cfg["models"],
        "features": cfg["features"],
        "daily_token_budget": cfg["daily_token_budget"],
        "monthly_credits": cfg["monthly_credits"],
        "rate_limit_per_minute": _DEV_RATE_LIMIT_PER_MINUTE,
        "rate_limit_per_second": _DEV_RATE_LIMIT_PER_SECOND,
    }
    for tier, cfg in _TIER_CONFIG.items()
}


def _catalog(settings: Optional[Settings] = None) -> dict[str, dict[str, Any]]:
    """Return configured providers/models with optional rate-limit overrides only."""
    settings = settings or get_settings()
    providers, models = _configured_providers_models(settings)
    base: dict[str, dict[str, Any]] = {
        tier: {**cfg, "providers": providers, "models": models}
        for tier, cfg in TIER_CATALOG.items()
    }
    raw = settings.tier_catalog_json
    if not raw:
        return base
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        logger.warning("invalid LEGAL_AI_TIER_CATALOG_JSON; using built-in rate limits")
        return base

    catalog: dict[str, dict[str, Any]] = {}
    for tier, cfg in base.items():
        override = parsed.get(tier, {})
        catalog[tier] = dict(cfg)
        if not isinstance(override, dict):
            continue
        for field in ("rate_limit_per_minute", "rate_limit_per_second"):
            value = override.get(field)
            if isinstance(value, int) and value > 0:
                catalog[tier][field] = value
        for field in ("daily_token_budget", "monthly_credits"):
            value = override.get(field)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                catalog[tier][field] = value
    return catalog


def get_tier(tier: Optional[str], *, settings: Optional[Settings] = None) -> dict[str, Any]:
    """Return the tier's entitlements: features, models, budgets and credits.

    Budgets (daily token backstop, monthly AI credits) and anti-abuse rate
    limits derive exclusively from the subscription tier; unknown tiers fall
    back to ``gratuit``.
    """
    catalog = _catalog(settings)
    key = tier if tier in TIER_ORDER else DEFAULT_TIER
    return dict(catalog.get(key) or catalog.get(DEFAULT_TIER, {}))


def allowed_models(tier: Optional[str], *, settings: Optional[Settings] = None) -> list[ModelEntry]:
    """Every configured model, deduplicated in catalog order; tier is ignored."""
    catalog = _catalog(settings)
    models: dict[str, ModelEntry] = {}
    for known_tier in TIER_ORDER:
        cfg = catalog.get(known_tier) or (catalog.get(DEFAULT_TIER, {}) if known_tier == DEFAULT_TIER else {})
        for entry in cfg.get("models", []):
            model = ModelEntry(**entry)
            models.setdefault(model.id, model)
    return list(models.values())


def is_model_allowed(tier: Optional[str], model_id: str, *, settings: Optional[Settings] = None) -> bool:
    return any(entry.id == model_id for entry in allowed_models(None, settings=settings))


def find_model(tier: Optional[str], model_id: str, *, settings: Optional[Settings] = None) -> Optional[ModelEntry]:
    """Return any configured catalog entry for `model_id`; tier is ignored."""
    for entry in allowed_models(None, settings=settings):
        if entry.id == model_id:
            return entry
    return None


def default_model(tier: Optional[str], *, settings: Optional[Settings] = None) -> str:
    """The shared default model, preferring Afrikia then the configured provider."""
    models = allowed_models(None, settings=settings)
    if not models:
        return ""
    for entry in models:
        if entry.provider == "afrikia":
            return entry.id
    provider = (settings.llm_provider if settings is not None else "").strip().lower()
    if provider:
        for entry in models:
            if entry.provider == provider:
                return entry.id
    return models[len(models) // 2].id


def all_models_with_access(tier: Optional[str], *, settings: Optional[Settings] = None) -> list[dict[str, Any]]:
    """Every catalog model, always allowed; legacy response shape is retained."""
    return [
        {
            **entry.model_dump(),
            "allowed": True,
            "tier_required": DEFAULT_TIER,
        }
        for entry in allowed_models(None, settings=settings)
    ]
