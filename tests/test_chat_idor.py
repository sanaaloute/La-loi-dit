"""IDOR regression: a forged ``ChatRequest.user_id`` must never redirect a
turn into another user's memory/history — the JWT identity always wins."""

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.api.routers.chat import _make_state
from backend.core.config import get_settings
from backend.core.models import ChatRequest


def test_make_state_ignores_client_user_id():
    """Unit-level: state user_id is the JWT-derived identity, verbatim."""
    state = _make_state(ChatRequest(query="question", user_id="victim-id"), "attacker-id")
    assert state["user_id"] == "attacker-id"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/idor.db")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_SECOND", "100000")
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _register(client: TestClient, email: str) -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password-123", "name": "X"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _victim_id(client: TestClient, headers: dict) -> str:
    res = client.get("/api/v1/auth/me", headers=headers)
    assert res.status_code == 200
    return res.json()["id"]


def test_forged_user_id_cannot_write_into_victim_history(client):
    attacker = _register(client, "attacker@example.bf")
    victim = _register(client, "victim@example.bf")
    victim_id = _victim_id(client, victim)

    chat = client.post(
        "/api/v1/chat",
        json={"query": "Bonjour, parle-moi du droit.", "user_id": victim_id},
        headers=attacker,
    )
    assert chat.status_code == 200, chat.text

    # The turn is listed in the ATTACKER's history…
    attacker_sessions = client.get("/api/v1/chat/sessions", headers=attacker)
    assert attacker_sessions.status_code == 200
    assert len(attacker_sessions.json()["sessions"]) >= 1

    # …and the victim's history stays empty (the forged id was ignored).
    victim_sessions = client.get("/api/v1/chat/sessions", headers=victim)
    assert victim_sessions.status_code == 200
    assert victim_sessions.json()["sessions"] == []


def test_session_takeover_rejected(client):
    """Knowing a victim's session id must not grant access to its history."""
    owner = _register(client, "owner2@example.bf")
    attacker = _register(client, "attacker2@example.bf")

    chat = client.post("/api/v1/chat", json={"query": "Bonjour"}, headers=owner)
    assert chat.status_code == 200, chat.text
    session_id = chat.json()["session_id"]

    stolen = client.post(
        "/api/v1/chat",
        json={"query": "Résume notre conversation", "session_id": session_id},
        headers=attacker,
    )
    assert stolen.status_code == 403

    # The owner keeps using their session normally.
    again = client.post(
        "/api/v1/chat",
        json={"query": "Et maintenant ?", "session_id": session_id},
        headers=owner,
    )
    assert again.status_code == 200, again.text
