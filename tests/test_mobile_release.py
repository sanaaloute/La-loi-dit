import json

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.config import get_settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A TestClient with a fresh app and a tmp data dir for the release file."""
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


def test_app_version_is_public_and_reads_release_file(client):
    c, data_dir = client
    (data_dir / "mobile_release.json").write_text(
        json.dumps({"latest_version": "1.2.3", "release_notes": "Corrections de bogues."}),
        encoding="utf-8",
    )
    res = c.get("/api/v1/app/version")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["latest_version"] == "1.2.3"
    assert body["release_notes"] == "Corrections de bogues."
    assert body["store_url_ios"].endswith("6826883491")
    assert "net.neobytech.yawoto" in body["store_url_android"]


def test_app_version_without_release_file_reports_no_update(client):
    c, _ = client
    res = c.get("/api/v1/app/version")
    assert res.status_code == 200, res.text
    assert res.json()["latest_version"] == ""


def test_app_version_with_corrupt_file_reports_no_update(client):
    c, data_dir = client
    (data_dir / "mobile_release.json").write_text("not json", encoding="utf-8")
    res = c.get("/api/v1/app/version")
    assert res.status_code == 200, res.text
    assert res.json()["latest_version"] == ""


# ---------------------------------------------------------------------------
# Admin dashboard: GET/PUT /admin/app-release
# ---------------------------------------------------------------------------


def _token(c: TestClient, username: str = "admin") -> str:
    res = c.post("/api/v1/auth/token", json={"username": username, "password": "test"})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_admin_app_release_roundtrip_updates_public_endpoint(client):
    c, data_dir = client
    token = _token(c)
    res = c.put(
        "/api/v1/admin/app-release",
        headers=_auth(token),
        json={"latest_version": "1.2.1", "release_notes": "Nouveautés."},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["latest_version"] == "1.2.1"
    assert body["store_url_ios"].endswith("6826883491")  # defaults applied

    # Persisted to the file the public endpoint serves.
    saved = json.loads((data_dir / "mobile_release.json").read_text(encoding="utf-8"))
    assert saved == {"latest_version": "1.2.1", "release_notes": "Nouveautés."}
    public = c.get("/api/v1/app/version").json()
    assert public["latest_version"] == "1.2.1"

    # The admin read endpoint reflects the same effective payload.
    seen = c.get("/api/v1/admin/app-release", headers=_auth(token))
    assert seen.status_code == 200, seen.text
    assert seen.json() == public


def test_admin_app_release_empty_version_disables_prompt(client):
    c, _ = client
    token = _token(c)
    res = c.put(
        "/api/v1/admin/app-release",
        headers=_auth(token),
        json={"latest_version": "", "release_notes": ""},
    )
    assert res.status_code == 200, res.text
    assert c.get("/api/v1/app/version").json()["latest_version"] == ""


def test_admin_app_release_rejects_invalid_version_and_url(client):
    c, _ = client
    token = _token(c)
    for payload in (
        {"latest_version": "1.x"},
        {"latest_version": "1.2.1", "store_url_ios": "http://example.com"},
        {"latest_version": "1.2.1", "store_url_android": "not-a-url"},
    ):
        res = c.put("/api/v1/admin/app-release", headers=_auth(token), json=payload)
        assert res.status_code == 400, (payload, res.text)


def test_admin_app_release_requires_admin_role(client):
    c, _ = client
    viewer = _token(c, "viewer")
    assert c.get("/api/v1/admin/app-release", headers=_auth(viewer)).status_code == 403
    res = c.put(
        "/api/v1/admin/app-release",
        headers=_auth(viewer),
        json={"latest_version": "9.9.9"},
    )
    assert res.status_code == 403
    # Unauthenticated calls are rejected too.
    assert c.get("/api/v1/admin/app-release").status_code in (401, 403)
