"""Deterministic per-node-role model resolution.

Role-to-model assignments come from ``core.llm.role_model_configs(settings)``:
the built-in Afrikia constants by default, with optional per-role overrides
from settings (``LEGAL_AI_LLM_MODEL_*``) for production providers such as
OpenRouter. There is no request-level override: only the test-only mock
provider bypasses this mapping. Role clients share the base client's
``usage_totals`` dict so API token metering covers every model call in the
request.
"""

from __future__ import annotations

import logging

from backend.core.config import Settings
from backend.core.llm import PROVIDER_PREFIXES, LLMClient, role_model_configs

logger = logging.getLogger(__name__)


def resolve_role_llm(role: str, base_llm: LLMClient, settings: Settings) -> LLMClient:
    """Return the configured client for one graph role.

    Lightweight custom/mock wrappers without a concrete model identity pass
    through unchanged; fully specified clients always get the role model.
    """
    provider = getattr(base_llm, "provider", "mock")
    base_model = getattr(base_llm, "model", "")
    if provider == "mock" or not base_model:
        return base_llm

    configs = role_model_configs(settings, getattr(base_llm, "user_tier", None))
    config = configs.get(role, configs["synthesis"])
    model = config["model"]
    prefixed = f"{PROVIDER_PREFIXES.get(provider, provider + '/')}{model}"
    if base_model == prefixed and getattr(base_llm, "role_options", {}) == config:
        return base_llm

    role_client = LLMClient(
        settings,
        provider=provider,
        model=model,
        # Empty strings must not block the constructor's settings fallback.
        api_key=getattr(base_llm, "api_key", "") or None,
        api_base=getattr(base_llm, "api_base", "") or None,
        role_options=config,
    )
    role_client.usage_totals = base_llm.usage_totals
    logger.debug("role routing: %s -> %s", role, role_client.model)
    return role_client
