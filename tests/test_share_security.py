"""Share-link hardening: server-side snapshots, legacy-body sanitization,
per-user quota and owner-scoped deletion."""

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import get_settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/share.db")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_SECOND", "100000")
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_SHARE_MAX_PER_USER", "2")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def _register(client: TestClient, email: str) -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password-123", "name": "S"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _share(client: TestClient, headers: dict, payload: dict) -> str:
    res = client.post("/api/v1/share", json=payload, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()["token"]


def _chat(client: TestClient, headers: dict) -> str:
    res = client.post("/api/v1/chat", json={"query": "Bonjour le droit burkinabè"}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["session_id"]


def test_legacy_body_is_sanitized(client):
    headers = _register(client, "legacy@example.bf")
    token = _share(
        client,
        headers,
        {
            "query": "Q?",
            "answer": 'Réponse <script>alert("xss")</script> <b>utile</b>',
            "citations": [],
        },
    )
    public = client.get(f"/api/v1/share/{token}")
    assert public.status_code == 200
    answer = public.json()["answer"]
    assert "<script>" not in answer and "<b>" not in answer
    assert "utile" in answer


def test_session_snapshot_flow(client):
    headers = _register(client, "snap@example.bf")
    session_id = _chat(client, headers)

    token = _share(client, headers, {"session_id": session_id, "index": 1})
    public = client.get(f"/api/v1/share/{token}")
    assert public.status_code == 200
    data = public.json()
    assert data["answer"].strip() != ""
    assert data["query"] == "Bonjour le droit burkinabè"


def test_session_snapshot_defaults_to_latest_answer(client):
    headers = _register(client, "latest@example.bf")
    session_id = _chat(client, headers)

    # No index: the latest assistant message of the session is snapshotted.
    token = _share(client, headers, {"session_id": session_id})
    public = client.get(f"/api/v1/share/{token}")
    assert public.status_code == 200
    assert public.json()["answer"].strip() != ""


def test_snapshot_rejects_foreign_session(client):
    owner = _register(client, "owner@example.bf")
    intruder = _register(client, "intruder@example.bf")
    session_id = _chat(client, owner)

    res = client.post(
        "/api/v1/share",
        json={"session_id": session_id, "index": 1},
        headers=intruder,
    )
    assert res.status_code == 404


def test_share_quota_enforced(client):
    headers = _register(client, "quota@example.bf")
    _share(client, headers, {"answer": "premier"})
    _share(client, headers, {"answer": "deuxième"})
    res = client.post("/api/v1/share", json={"answer": "troisième"}, headers=headers)
    assert res.status_code == 400
    assert "partage" in res.json()["detail"].lower()


def test_delete_share_owner_scoped(client):
    owner = _register(client, "deleter@example.bf")
    other = _register(client, "other@example.bf")
    token = _share(client, owner, {"answer": "à supprimer"})

    # Another user cannot delete it (404 — no existence leak).
    foreign = client.delete(f"/api/v1/share/{token}", headers=other)
    assert foreign.status_code == 404
    assert client.get(f"/api/v1/share/{token}").status_code == 200

    # The owner can; afterwards the public link is gone.
    deleted = client.delete(f"/api/v1/share/{token}", headers=owner)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/share/{token}").status_code == 404
