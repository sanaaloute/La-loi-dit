"""WebSocket chat security: auth required outside development, token in the
first message (preferred) or legacy query param, and anonymous dev access."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.api.main import create_app
from backend.core.config import get_settings

PASSWORD = "ws-password-1"


def _make_client(tmp_path, monkeypatch, env: str) -> TestClient:
    monkeypatch.setenv("LEGAL_AI_ENV", env)
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/ws.db")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    monkeypatch.setenv("LEGAL_AI_DEV_USERS", "admin:test:admin")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_SECOND", "100000")
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")
    get_settings.cache_clear()
    app = create_app()
    return TestClient(app)


@pytest.fixture
def prod_client(tmp_path, monkeypatch):
    """Non-development env: anonymous WS access must be rejected."""
    monkeypatch.setenv("LEGAL_AI_ENV", "staging")
    with _make_client(tmp_path, monkeypatch, "staging") as client:
        yield client
    get_settings.cache_clear()


@pytest.fixture
def dev_client(tmp_path, monkeypatch):
    with _make_client(tmp_path, monkeypatch, "development") as client:
        yield client
    get_settings.cache_clear()


def _login(client: TestClient) -> str:
    res = client.post("/api/v1/auth/token", json={"username": "admin", "password": "test"})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _recv_until_close(ws) -> int:
    """Receive frames until the server closes; return the close code."""
    try:
        while True:
            ws.receive_json()
    except WebSocketDisconnect as exc:
        return exc.code


def test_ws_anonymous_rejected_outside_development(prod_client):
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with prod_client.websocket_connect("/api/v1/ws/chat") as ws:
            ws.send_json({"query": "bonjour"})
            ws.receive_json()
    assert exc_info.value.code == 4401


def test_ws_invalid_token_rejected_outside_development(prod_client):
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with prod_client.websocket_connect("/api/v1/ws/chat") as ws:
            ws.send_json({"token": "not.a.real.token", "query": "bonjour"})
            ws.receive_json()
    assert exc_info.value.code == 4401


def test_ws_first_message_token_accepted(prod_client):
    token = _login(prod_client)
    with prod_client.websocket_connect("/api/v1/ws/chat") as ws:
        ws.send_json({"token": token, "query": "bonjour"})
        frame = ws.receive_json()
        # The run started (update/delta frames), it was NOT an auth close.
        assert frame["type"] in ("update", "delta", "final", "error")
        assert frame.get("detail") != "authentication required"


def test_ws_legacy_query_param_token_still_accepted(prod_client):
    token = _login(prod_client)
    with prod_client.websocket_connect(f"/api/v1/ws/chat?token={token}") as ws:
        ws.send_json({"query": "bonjour"})
        frame = ws.receive_json()
        assert frame["type"] in ("update", "delta", "final", "error")


def test_ws_anonymous_allowed_in_development(dev_client):
    with dev_client.websocket_connect("/api/v1/ws/chat") as ws:
        ws.send_json({"query": "bonjour"})
        frame = ws.receive_json()
        assert frame["type"] in ("update", "delta", "final", "error")
