"""Tests for the life-event procedures endpoint (backend/api/routers/procedures.py)."""

import json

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
        yield c, tmp_path


def _token(c: TestClient) -> str:
    res = c.post("/api/v1/auth/token", json={"username": "admin", "password": "test"})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _write_procedures(data_dir):
    data = {
        "version": 1,
        "guides": [
            {
                "slug": "je-construis-ma-maison",
                "title": "Je construis ma maison",
                "subtitle": "Guide complet",
                "url": "https://example.com/guide",
                "procedure_urls": ["https://example.com/fiche-a", "https://example.com/fiche-missing"],
            }
        ],
        "procedures": [
            {
                "slug": "permis-a",
                "title": "Permis de construire",
                "theme": "Catégorie A",
                "public": "Tout public",
                "cost": "Gratuit",
                "delay": "Variable",
                "description": "Formalité préalable",
                "updated_at": "17/12/2026",
                "url": "https://example.com/fiche-a",
            }
        ],
    }
    (data_dir / "procedures.json").write_text(json.dumps(data), encoding="utf-8")


def test_procedures_nests_fiches_under_guides(client):
    c, data_dir = client
    _write_procedures(data_dir)
    res = c.get("/api/v1/procedures", headers={"Authorization": f"Bearer {_token(c)}"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total_procedures"] == 1
    assert len(body["guides"]) == 1
    guide = body["guides"][0]
    assert guide["title"] == "Je construis ma maison"
    assert len(guide["procedures"]) == 1  # the missing fiche URL is skipped
    proc = guide["procedures"][0]
    assert proc["title"] == "Permis de construire"
    assert proc["cost"] == "Gratuit"


def test_procedures_empty_without_file(client):
    c, _ = client
    res = c.get("/api/v1/procedures", headers={"Authorization": f"Bearer {_token(c)}"})
    assert res.status_code == 200, res.text
    assert res.json() == {"guides": [], "total_procedures": 0, "themes": []}


def test_procedures_includes_thematic_catalog(client):
    c, data_dir = client
    (data_dir / "thematic_procedures.json").write_text(
        json.dumps({
            "version": 1,
            "themes": [{"slug": "urbanisme", "url": "https://example.com/t", "procedure_urls": ["https://example.com/p1"]}],
            "procedures": [
                {"slug": "p1", "title": "Permis de construire", "theme": "urbanisme", "summary": "Formalité", "url": "https://example.com/p1"}
            ],
        }),
        encoding="utf-8",
    )
    res = c.get("/api/v1/procedures", headers={"Authorization": f"Bearer {_token(c)}"})
    assert res.status_code == 200, res.text
    themes = res.json()["themes"]
    assert len(themes) == 1
    assert themes[0]["slug"] == "urbanisme"
    assert themes[0]["procedures"][0]["title"] == "Permis de construire"


def test_procedures_dev_mode_allows_anonymous_read(client):
    # Development mode degrades a missing token to an anonymous USER payload
    # (explorable API); production enforces authentication strictly.
    c, _ = client
    assert c.get("/api/v1/procedures").status_code == 200
