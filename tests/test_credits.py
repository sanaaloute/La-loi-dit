"""AI credits: pricing math, per-tier lineups, credit lifecycle, enforcement.

The business contract: 1 credit = $0.01 of model list-price cost; monthly
allotments (60/500/1500) are sized for a ≥30% margin on the XOF subscription
prices. All tiers currently run DeepSeek v4 Flash on every role (OpenRouter
account restriction on OpenAI/Google/Anthropic models); Claude returns as the
Cabinet synthesis once the restriction lifts.
"""

import asyncio
from datetime import timedelta

import pytest

from backend.core import catalog, pricing
from backend.core.config import get_settings
from backend.core.exceptions import QuotaExceededError
from backend.core.llm import role_model_configs
from backend.core.model_router import check_budget


@pytest.fixture
def openrouter_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/credits.db")
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("LEGAL_AI_OPENROUTER_API_KEY", "sk-or-test")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


def _user(user_id: str = "u1", tier: str = "gratuit", role: str = "user"):
    from types import SimpleNamespace

    return SimpleNamespace(user_id=user_id, tier=tier, role=role)


# ---------------------------------------------------------------------------
# pricing math
# ---------------------------------------------------------------------------


def test_credit_value_matches_openrouter_prices(openrouter_settings):
    # Claude Sonnet (frontier fallback): 22k in / 4.9k out -> 0.066 + 0.0735 -> ~14.6 credits
    claude = pricing.credits_for_usage("openrouter/anthropic/claude-sonnet-4.5", 22000, 4900)
    assert 14.0 < claude < 15.5
    # DeepSeek v4 Flash: same volume -> ~0.30 credits (the volume engine on every tier)
    deepseek = pricing.credits_for_usage("openrouter/deepseek/deepseek-v4-flash", 22000, 4900)
    assert 0.25 < deepseek < 0.35
    # Unknown model bills at frontier prices: never under-charge.
    assert pricing.credits_for_usage("brand-new-model", 22000, 4900) == pytest.approx(claude)


def test_credits_enabled_auto_and_forced(openrouter_settings, monkeypatch):
    assert pricing.credits_enabled(openrouter_settings) is True  # openrouter -> auto on
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "afrikia")
    get_settings.cache_clear()
    assert pricing.credits_enabled(get_settings()) is False  # afrikia dev -> off
    monkeypatch.setenv("LEGAL_AI_CREDITS_ENABLED", "true")
    get_settings.cache_clear()
    assert pricing.credits_enabled(get_settings()) is True  # forced on
    get_settings.cache_clear()


def test_metered_credits_delta(openrouter_settings):
    before = {"openrouter/anthropic/claude-sonnet-4.5": {"tokens_in": 8000, "tokens_out": 1100}}
    after = {"openrouter/anthropic/claude-sonnet-4.5": {"tokens_in": 30000, "tokens_out": 6000}}
    delta = pricing.metered_credits(openrouter_settings, after, before)
    assert delta == pytest.approx(pricing.credits_for_usage("anthropic/claude-sonnet-4.5", 22000, 4900))
    assert pricing.metered_credits(openrouter_settings, before, after) == 0.0  # never negative


# ---------------------------------------------------------------------------
# per-tier role lineups
# ---------------------------------------------------------------------------


def test_tier_lineups(openrouter_settings):
    # DeepSeek v4 Flash on every role and every tier while the OpenRouter
    # account restriction on OpenAI/Google/Anthropic models lasts.
    for tier in ("gratuit", "pro", "cabinet"):
        configs = role_model_configs(openrouter_settings, tier)
        assert {role: cfg["model"] for role, cfg in configs.items()} == {
            role: "deepseek/deepseek-v4-flash" for role in configs
        }


def test_no_tier_uses_base_tier_lineup(openrouter_settings):
    # System/background calls (ingestion classification, offline scripts)
    # pass no user tier: they must get a valid provider model, not the
    # Afrikia-only dev defaults (qwen2.5-7b is invalid on OpenRouter).
    configs = role_model_configs(openrouter_settings, None)
    assert {role: cfg["model"] for role, cfg in configs.items()} == {
        role: "deepseek/deepseek-v4-flash" for role in configs
    }


def test_tier_allotments(openrouter_settings):
    assert catalog.get_tier("gratuit", settings=openrouter_settings)["monthly_credits"] == 60
    assert catalog.get_tier("pro", settings=openrouter_settings)["monthly_credits"] == 500
    assert catalog.get_tier("cabinet", settings=openrouter_settings)["monthly_credits"] == 1500
    assert catalog.get_tier("unknown", settings=openrouter_settings)["monthly_credits"] == 60


# ---------------------------------------------------------------------------
# credit lifecycle on a real (sqlite) store
# ---------------------------------------------------------------------------


def _make_store(settings):
    import backend.users.service as svc

    return svc.UserStore(settings)


def test_credit_cycle_open_debit_renew(openrouter_settings):
    store = _make_store(openrouter_settings)
    record = asyncio.run(store.create_user("alice@example.com", "password123"))
    uid = record.id

    state = asyncio.run(store.get_credit_state(uid))
    assert state["balance"] == 60.0  # gratuit allotment, cycle opened
    assert state["tier"] == "gratuit"

    asyncio.run(store.record_usage(uid, 1000, 500, credits=2.5))
    state = asyncio.run(store.get_credit_state(uid))
    assert state["balance"] == pytest.approx(57.5)

    # Debit floors at 0, never negative.
    asyncio.run(store.record_usage(uid, 1000, 500, credits=999.0))
    state = asyncio.run(store.get_credit_state(uid))
    assert state["balance"] == 0.0

    # An elapsed cycle renews at the allotment.
    import backend.users.service as svc

    async def _expire():
        async with store._session_factory() as session:
            from sqlalchemy import update

            t = svc.TABLES["users"]
            past = (svc._utcnow_dt() - timedelta(days=1)).isoformat()
            await session.execute(update(t).where(t.c.id == uid).values(credits_reset_at=past))
            await session.commit()

    asyncio.run(_expire())
    state = asyncio.run(store.get_credit_state(uid))
    assert state["balance"] == 60.0


def test_set_tier_opens_paid_cycle_and_expiry_downgrades(openrouter_settings):
    import backend.users.service as svc

    store = _make_store(openrouter_settings)
    record = asyncio.run(store.create_user("bob@example.com", "password123"))
    uid = record.id

    asyncio.run(store.set_tier(uid, "cabinet"))
    state = asyncio.run(store.get_credit_state(uid))
    assert state["tier"] == "cabinet"
    assert state["balance"] == 1500.0

    async def _expire_tier():
        async with store._session_factory() as session:
            from sqlalchemy import update

            t = svc.TABLES["users"]
            past = (svc._utcnow_dt() - timedelta(days=1)).isoformat()
            await session.execute(update(t).where(t.c.id == uid).values(tier_expires_at=past))
            await session.commit()

    asyncio.run(_expire_tier())
    state = asyncio.run(store.get_credit_state(uid))
    assert state["tier"] == "gratuit"  # expired paid tier falls back
    assert state["balance"] == 60.0  # gratuit allotment, fresh cycle


def test_credit_state_none_for_unknown_user(openrouter_settings):
    store = _make_store(openrouter_settings)
    asyncio.run(store._ensure_db())
    assert asyncio.run(store.get_credit_state("nobody")) is None


# ---------------------------------------------------------------------------
# enforcement
# ---------------------------------------------------------------------------


def test_check_budget_blocks_empty_balance(openrouter_settings):
    store = _make_store(openrouter_settings)
    record = asyncio.run(store.create_user("carol@example.com", "password123"))
    uid = record.id
    asyncio.run(store.record_usage(uid, 10, 10, credits=9999.0))  # drain to 0

    with pytest.raises(QuotaExceededError):
        asyncio.run(check_budget(store, _user(uid, "gratuit"), openrouter_settings))


def test_check_budget_allows_loaded_balance_and_admins(openrouter_settings):
    store = _make_store(openrouter_settings)
    record = asyncio.run(store.create_user("dan@example.com", "password123"))
    uid = record.id

    asyncio.run(check_budget(store, _user(uid, "gratuit"), openrouter_settings))  # no raise
    asyncio.run(store.record_usage(uid, 10, 10, credits=9999.0))
    # Admin role is unmetered even with a drained balance.
    asyncio.run(check_budget(store, _user(uid, "gratuit", role="admin"), openrouter_settings))


def test_check_budget_has_no_daily_request_cap(openrouter_settings):
    """Requests are unlimited: only credits and the token backstop cap usage."""
    store = _make_store(openrouter_settings)
    record = asyncio.run(store.create_user("eve@example.com", "password123"))
    uid = record.id

    for _ in range(300):  # far above any former per-tier daily cap
        asyncio.run(store.record_usage(uid, 1, 1))
    asyncio.run(check_budget(store, _user(uid, "gratuit"), openrouter_settings))  # no raise
