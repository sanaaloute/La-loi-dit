"""Payments: plans catalog, hosted-checkout intents, Yengapay webhook, status.

The webhook contract (HMAC-SHA256 hex of the raw body in the X-Webhook-Hash
header, payload {"reference", "paymentStatus", "id"}) follows the official
Yengapay WooCommerce plugin; all provider HTTP calls are mocked.
"""

import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import get_settings
from backend.payments.yengapay import YengapayClient

WEBHOOK_SECRET = "whsec-test"


def _base_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/pay.db")
    # Repeated register/login cycles must not trip the credential rate bucket.
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")


@pytest.fixture
def client(tmp_path, monkeypatch):
    """TestClient with Yengapay merchant credentials configured."""
    _base_env(tmp_path, monkeypatch)
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_API_KEY", "yg-test-key")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_GROUP_ID", "group-1")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_PROJECT_ID", "project-1")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_WEBHOOK_SECRET", WEBHOOK_SECRET)
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture
def client_unconfigured(tmp_path, monkeypatch):
    """Same app without merchant credentials (checkout disabled)."""
    _base_env(tmp_path, monkeypatch)
    # Blank overrides win over any credentials present in a local .env file.
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_API_KEY", "")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_GROUP_ID", "")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_PROJECT_ID", "")
    monkeypatch.setenv("LEGAL_AI_YENGAPAY_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def mock_provider(monkeypatch):
    """No test ever reaches the real Yengapay API."""

    async def fake_create(self, *, amount_xof, reference, articles, timeout=30.0):
        return {
            "checkoutPageUrlWithPaymentToken": f"https://checkout.yengapay.com/pay/{reference}",
            "paymentIntentId": f"pi_{reference}",
        }

    async def fake_get(self, intent_id, timeout=15.0):
        return None

    monkeypatch.setattr(YengapayClient, "create_payment_intent", fake_create)
    monkeypatch.setattr(YengapayClient, "get_payment_intent", fake_get)


def _register(client: TestClient, email: str = "jean@example.bf", password: str = "secret1234") -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": "Jean"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _webhook(client: TestClient, payload: dict, secret: str = WEBHOOK_SECRET) -> object:
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/v1/payments/webhook",
        content=body,
        headers={"X-Webhook-Hash": signature, "Content-Type": "application/json"},
    )


def _intent(client: TestClient, headers: dict, tier: str = "pro") -> dict:
    res = client.post("/api/v1/payments/intent", json={"tier": tier}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Plans catalog
# ---------------------------------------------------------------------------


def test_plans_public_catalog(client):
    res = client.get("/api/v1/payments/plans")  # no auth: public pricing page
    assert res.status_code == 200
    data = res.json()
    assert data["payments_enabled"] is True
    assert data["currency"] == "XOF"
    plans = {p["tier"]: p for p in data["plans"]}
    assert [p["tier"] for p in data["plans"]] == ["gratuit", "pro", "cabinet"]
    assert plans["gratuit"]["price_xof"] == 0
    assert plans["pro"]["price_xof"] == 5000
    assert plans["cabinet"]["price_xof"] == 15000
    assert plans["gratuit"]["purchasable"] is False
    assert plans["pro"]["highlight"] is True
    # Entitlements come live from core.catalog.
    assert plans["gratuit"]["monthly_credits"] == 60
    assert plans["pro"]["monthly_credits"] == 500
    assert plans["cabinet"]["monthly_credits"] == 1500
    # No daily request-count limit: credits are the only usage cap.
    assert all("daily_request_budget" not in p for p in data["plans"])


def test_plans_report_disabled_without_credentials(client_unconfigured):
    res = client_unconfigured.get("/api/v1/payments/plans")
    assert res.status_code == 200
    assert res.json()["payments_enabled"] is False


# ---------------------------------------------------------------------------
# Intent creation
# ---------------------------------------------------------------------------


def test_intent_creates_pending_payment(client):
    headers = _register(client)
    data = _intent(client, headers, "pro")
    assert data["tier"] == "pro"
    assert data["amount_xof"] == 5000
    assert data["reference"] in data["checkout_url"]

    history = client.get("/api/v1/payments/me", headers=headers).json()["payments"]
    assert len(history) == 1
    assert history[0]["status"] == "pending"
    assert history[0]["tier_target"] == "pro"
    assert history[0]["checkout_url"] == data["checkout_url"]
    assert history[0]["intent_id"] == f"pi_{data['reference']}"


def test_intent_rejects_free_and_unknown_tiers(client):
    headers = _register(client)
    for tier in ("gratuit", "gold", ""):
        res = client.post("/api/v1/payments/intent", json={"tier": tier}, headers=headers)
        assert res.status_code == 400, tier


def test_intent_503_when_unconfigured(client_unconfigured):
    headers = _register(client_unconfigured)
    res = client_unconfigured.post("/api/v1/payments/intent", json={"tier": "pro"}, headers=headers)
    assert res.status_code == 503


def test_intent_502_and_marks_failed_when_provider_fails(client, monkeypatch):
    async def failing_create(self, *, amount_xof, reference, articles, timeout=30.0):
        return None

    monkeypatch.setattr(YengapayClient, "create_payment_intent", failing_create)
    headers = _register(client)
    res = client.post("/api/v1/payments/intent", json={"tier": "pro"}, headers=headers)
    assert res.status_code == 502
    history = client.get("/api/v1/payments/me", headers=headers).json()["payments"]
    assert history[0]["status"] == "failed"


# ---------------------------------------------------------------------------
# Webhook
# ---------------------------------------------------------------------------


def test_webhook_bad_signature_rejected(client):
    res = _webhook(client, {"reference": "yaw-x", "paymentStatus": "DONE"}, secret="wrong")
    assert res.status_code == 401


def test_webhook_marks_paid_and_grants_tier(client):
    headers = _register(client)
    data = _intent(client, headers, "pro")

    res = _webhook(client, {"reference": data["reference"], "paymentStatus": "DONE", "id": "tx-1"})
    assert res.status_code == 200
    assert res.json() == {"received": True, "matched": True}

    status = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers).json()
    assert status["status"] == "paid"
    assert status["paid_at"]
    assert status["current_tier"] == "pro"  # tier granted by the webhook
    assert status["checkout_url"] == ""  # no longer payable


def test_webhook_replay_does_not_regrant(client, monkeypatch):
    headers = _register(client)
    data = _intent(client, headers, "cabinet")
    assert _webhook(client, {"reference": data["reference"], "paymentStatus": "DONE"}).status_code == 200

    store = client.app.state.ctx.user_store
    calls: list[str] = []
    original = store.set_tier

    async def spy(user_id, tier, *, days=30):
        calls.append(tier)
        return await original(user_id, tier, days=days)

    monkeypatch.setattr(store, "set_tier", spy)
    res = _webhook(client, {"reference": data["reference"], "paymentStatus": "DONE"})
    assert res.status_code == 200
    assert calls == []  # replay: row already paid, no second grant


def test_webhook_unknown_reference_acked(client):
    res = _webhook(client, {"reference": "yaw-nope", "paymentStatus": "DONE"})
    assert res.status_code == 200
    assert res.json() == {"received": True, "matched": False}


def test_failed_then_done_still_pays(client):
    headers = _register(client)
    data = _intent(client, headers, "pro")
    assert _webhook(client, {"reference": data["reference"], "paymentStatus": "FAILED"}).status_code == 200
    status = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers).json()
    assert status["status"] == "failed"

    # The user retried on the same checkout link and succeeded.
    assert _webhook(client, {"reference": data["reference"], "paymentStatus": "DONE"}).status_code == 200
    status = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers).json()
    assert status["status"] == "paid"
    assert status["current_tier"] == "pro"


def test_paid_is_terminal(client):
    headers = _register(client)
    data = _intent(client, headers, "pro")
    assert _webhook(client, {"reference": data["reference"], "paymentStatus": "DONE"}).status_code == 200
    assert _webhook(client, {"reference": data["reference"], "paymentStatus": "FAILED"}).status_code == 200
    status = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers).json()
    assert status["status"] == "paid"


# ---------------------------------------------------------------------------
# Status endpoint (owner scoping + live reconciliation)
# ---------------------------------------------------------------------------


def test_status_is_owner_scoped(client):
    headers_a = _register(client, "a@example.bf")
    headers_b = _register(client, "b@example.bf")
    data = _intent(client, headers_a, "pro")
    res = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers_b)
    assert res.status_code == 404


def test_status_live_reconcile_after_missed_webhook(client, monkeypatch):
    async def live_done(self, intent_id, timeout=15.0):
        return {"paymentStatus": "DONE", "id": "tx-live-1"}

    monkeypatch.setattr(YengapayClient, "get_payment_intent", live_done)
    headers = _register(client)
    data = _intent(client, headers, "cabinet")

    status = client.get(f"/api/v1/payments/{data['payment_id']}/status", headers=headers).json()
    assert status["status"] == "paid"
    assert status["current_tier"] == "cabinet"

