"""Corpus browser grouping (GET /sources): internal staging/shard directory
names must never surface as legal categories, and older journal entries
without a path fall back to the crawler filename prefix."""

import json

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import get_settings


@pytest.fixture
def sources_client(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    monkeypatch.setenv("LEGAL_AI_DEV_USERS", "viewer:test:viewer")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/legal_ai.db")
    get_settings.cache_clear()

    versions = {did: {"version": 1} for did in ("a" * 16, "b" * 16, "c" * 16, "d" * 16, "e" * 16)}
    journal = {
        "a" * 16: {"path": "/app/data/legal_docs/shards3/rest/assemblee_x.pdf", "document_name": "assemblee_x.pdf"},
        "b" * 16: {"path": "/app/data/legal_docs/to_ingest/legiburkina_y.pdf", "document_name": "legiburkina_y.pdf"},
        "c" * 16: {"document_name": "assemblee_z.pdf"},  # legacy entry: no path
        "d" * 16: {"path": "/data/legal_docs/ohada/acte.pdf", "document_name": "acte.pdf"},
        "e" * 16: {},  # nothing known: stays unclassified
    }
    (tmp_path / "versions.json").write_text(json.dumps(versions), encoding="utf-8")
    (tmp_path / "ingestion_results.json").write_text(json.dumps(journal), encoding="utf-8")

    app = create_app()
    with TestClient(app) as client:
        res = client.post("/api/v1/auth/token", json={"username": "viewer", "password": "test"})
        assert res.status_code == 200, res.text
        client.headers.update({"Authorization": f"Bearer {res.json()['access_token']}"})
        yield client


def test_staging_dirs_and_filename_prefixes_map_to_bf(sources_client):
    res = sources_client.get("/api/v1/sources")
    assert res.status_code == 200, res.text
    folders = {item["document_id"]: item["folder"] for item in res.json()}
    assert folders["a" * 16] == "bf"  # shard staging dir
    assert folders["b" * 16] == "bf"  # to_ingest staging dir
    assert folders["c" * 16] == "bf"  # legacy no-path entry, assemblee_ prefix
    assert folders["d" * 16] == "ohada"
    assert folders["e" * 16] == ""
