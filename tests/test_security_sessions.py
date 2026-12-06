"""Session lifecycle security: password change revokes sessions, login
lockout triggers after repeated failures, and password policy minimums."""

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import get_settings

PASSWORD = "initial-pass-1"
NEW_PASSWORD = "rotated-pass-2"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/sec.db")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_SECOND", "100000")
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")
    # Fast lockout for the brute-force test.
    monkeypatch.setenv("LEGAL_AI_AUTH_LOCKOUT_THRESHOLD", "3")
    monkeypatch.setenv("LEGAL_AI_AUTH_LOCKOUT_MINUTES", "15")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _register(client: TestClient, email: str = "awa@example.bf") -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "name": "Awa"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_password_change_revokes_existing_session(client):
    headers = _register(client)

    change = client.post(
        "/api/v1/auth/me/password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert change.status_code == 204, change.text

    # The pre-change access token is dead (session poisoned server-side).
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 401

    # Re-login with the new password works.
    login = client.post(
        "/api/v1/auth/token",
        json={"username": "awa@example.bf", "password": NEW_PASSWORD},
    )
    assert login.status_code == 200, login.text


def test_short_password_rejected_on_register(client):
    res = client.post(
        "/api/v1/auth/register",
        json={"email": "short@example.bf", "password": "abc12", "name": "S"},
    )
    assert res.status_code == 422


def test_login_lockout_after_repeated_failures(client):
    _register(client)
    for attempt in range(3):
        res = client.post(
            "/api/v1/auth/token",
            json={"username": "awa@example.bf", "password": "wrong-password"},
        )
        assert res.status_code == 401, f"attempt {attempt}: {res.status_code}"

    # The identifier is now locked — even the CORRECT password gets a
    # generic 429 that reveals nothing about the account.
    locked = client.post(
        "/api/v1/auth/token",
        json={"username": "awa@example.bf", "password": PASSWORD},
    )
    assert locked.status_code == 429


def test_failed_login_without_lockout_still_401(client):
    """Below the threshold, a successful login clears the failure counter."""
    _register(client)
    bad = client.post(
        "/api/v1/auth/token",
        json={"username": "awa@example.bf", "password": "wrong-password"},
    )
    assert bad.status_code == 401
    good = client.post(
        "/api/v1/auth/token",
        json={"username": "awa@example.bf", "password": PASSWORD},
    )
    assert good.status_code == 200
    # Counter was cleared: two more failures must not lock (threshold is 3).
    for _ in range(2):
        res = client.post(
            "/api/v1/auth/token",
            json={"username": "awa@example.bf", "password": "wrong-password"},
        )
        assert res.status_code == 401
