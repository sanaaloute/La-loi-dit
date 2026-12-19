"""Tests for the cloud STT endpoint (backend/api/routers/stt.py)."""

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
    monkeypatch.setenv("LEGAL_AI_DEV_USERS", "admin:test:admin,viewer:test:viewer")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/legal_ai.db")
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c


def test_transcribe_returns_transcript(client, monkeypatch):
    from backend.api.routers import stt as stt_router

    async def fake_transcribe(settings, content, extension):
        assert content == b"audio-bytes"
        assert extension == ".m4a"
        return "bonjour le monde"

    monkeypatch.setattr(stt_router, "transcribe_audio", fake_transcribe)
    token = client.post("/api/v1/auth/token", json={"username": "admin", "password": "test"}).json()["access_token"]
    res = client.post(
        "/api/v1/stt/transcribe",
        files={"file": ("clip.m4a", b"audio-bytes", "audio/mp4")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["transcript"] == "bonjour le monde"


def test_transcribe_rejects_bad_extension(client):
    token = client.post("/api/v1/auth/token", json={"username": "admin", "password": "test"}).json()["access_token"]
    res = client.post(
        "/api/v1/stt/transcribe",
        files={"file": ("clip.exe", b"audio-bytes", "application/octet-stream")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 415


def test_transcribe_rejects_empty_file(client):
    token = client.post("/api/v1/auth/token", json={"username": "admin", "password": "test"}).json()["access_token"]
    res = client.post(
        "/api/v1/stt/transcribe",
        files={"file": ("clip.m4a", b"", "audio/mp4")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 400


@pytest.mark.asyncio
async def test_transcribe_uses_main_llm_key(monkeypatch):
    from backend.core.config import Settings
    from backend.core.stt import transcribe_audio

    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "bonjour"}}]}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, json, headers):
            captured["authorization"] = headers["Authorization"]
            captured["format"] = json["messages"][0]["content"][1]["input_audio"]["format"]
            return FakeResponse()

    async def fake_normalize(content, extension):
        assert content == b"audio"
        assert extension == ".m4a"
        return b"wav-bytes", "wav"

    monkeypatch.setattr("backend.core.stt.httpx.AsyncClient", FakeClient)
    monkeypatch.setattr("backend.core.stt._normalize_audio", fake_normalize)
    settings = Settings(
        _env_file=None,
        llm_provider="openrouter",
        llm_api_key="main-key",
        openrouter_api_key="",
    )
    assert await transcribe_audio(settings, b"audio", ".m4a") == "bonjour"
    assert captured["authorization"] == "Bearer main-key"
    assert captured["format"] == "wav"


def test_audio_format_preserves_container_names():
    from backend.core.stt import audio_format

    assert audio_format(".m4a") == "m4a"
    assert audio_format(".webm") == "webm"
    assert audio_format(".opus") == "opus"
    assert audio_format(".wav") == "wav"
