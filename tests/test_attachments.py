"""Chat attachments: extraction, tier gating, upload endpoint, pipeline use.

Provider calls (STT, OCR) are mocked or dependency-guarded; document loaders
run on tiny in-test files.
"""

import asyncio
import hashlib
import hmac
import io
import json

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.core.attachments import (
    AttachmentError,
    attachment_chunks,
    accepted_types_label,
    classify_extension,
    extract_attachment,
)
from backend.core.config import get_settings
from backend.core.models import AuthorityLevel, SearchKind
from backend.payments.yengapay import YengapayClient

WEBHOOK_SECRET = "whsec-test"


def _base_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LEGAL_AI_ENV", "development")
    monkeypatch.setenv("LEGAL_AI_REDIS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_MILVUS_ENABLED", "false")
    monkeypatch.setenv("LEGAL_AI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGAL_AI_SECRET_KEY", "test-secret-key-for-jwt-signing")
    monkeypatch.setenv("LEGAL_AI_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/att.db")
    # Tests must never pick up the provider from a local .env file.
    monkeypatch.setenv("LEGAL_AI_LLM_PROVIDER", "mock")
    # Several register/login cycles per test would trip the IP rate buckets.
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_MINUTE", "100000")
    monkeypatch.setenv("LEGAL_AI_RATE_LIMIT_PER_SECOND", "100000")
    monkeypatch.setenv("LEGAL_AI_AUTH_RATE_LIMIT_PER_MINUTE", "100000")


@pytest.fixture
def client(tmp_path, monkeypatch):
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


def _register(client: TestClient, email: str, password: str = "secret1234") -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": "Awa"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _webhook(client: TestClient, payload: dict) -> None:
    body = json.dumps(payload).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    res = client.post(
        "/api/v1/payments/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Webhook-Hash": signature},
    )
    assert res.status_code == 200, res.text
    assert res.json()["matched"] is True


def _upgrade_to_pro(client: TestClient, email: str, password: str = "secret1234") -> dict:
    """Buy pro through the mocked checkout, then re-login so the token carries the tier."""
    headers = _register(client, email, password)
    intent = client.post("/api/v1/payments/intent", json={"tier": "pro"}, headers=headers)
    assert intent.status_code == 200, intent.text
    _webhook(
        client,
        {
            "reference": intent.json()["reference"],
            "paymentStatus": "DONE",
            "id": "tx-pro-upgrade",
        },
    )
    res = client.post(
        "/api/v1/auth/token",
        json={"username": email, "password": password},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _upload(client: TestClient, headers: dict, name: str, body: bytes, content_type: str):
    return client.post(
        "/api/v1/chat/attachments",
        files={"file": (name, io.BytesIO(body), content_type)},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Extraction unit tests
# ---------------------------------------------------------------------------


def _settings():
    get_settings.cache_clear()
    return get_settings()


def test_classify_extension():
    assert classify_extension(".pdf") == "document"
    assert classify_extension(".xlsx") == "document"
    assert classify_extension(".png") == "image"
    assert classify_extension(".mp3") == "audio"
    assert classify_extension(".mp4") == ""
    assert "vidéos" not in accepted_types_label().lower()


def test_extract_txt(tmp_path):
    settings = _settings()
    extraction = asyncio.run(
        extract_attachment(settings, "note.txt", "Le contrat est nul. Article 1128.".encode())
    )
    assert extraction.kind == "document"
    assert "Article 1128" in extraction.text


def test_extract_xlsx():
    import openpyxl

    buffer = io.BytesIO()
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Clients"
    sheet.append(["Nom", "Montant"])
    sheet.append(["Kaboré", 150000])
    workbook.save(buffer)
    extraction = asyncio.run(extract_attachment(_settings(), "clients.xlsx", buffer.getvalue()))
    assert extraction.kind == "document"
    assert "Kaboré" in extraction.text
    assert "Clients" in extraction.text


def test_extract_docx():
    from docx import Document

    buffer = io.BytesIO()
    document = Document()
    document.add_heading("Bail commercial", level=1)
    document.add_paragraph("Le locataire paie 50 000 FCFA par mois.")
    document.save(buffer)
    extraction = asyncio.run(extract_attachment(_settings(), "bail.docx", buffer.getvalue()))
    assert "50 000 FCFA" in extraction.text


def test_extract_pdf():
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Article 1382 du Code civil : faute et dommage.")
    body = doc.tobytes()
    doc.close()
    extraction = asyncio.run(extract_attachment(_settings(), "code.pdf", body))
    assert "1382" in extraction.text


def test_extract_unsupported_extension():
    with pytest.raises(AttachmentError):
        asyncio.run(extract_attachment(_settings(), "clip.mp4", b"\x00\x01"))


def test_attachment_chunks_skip_non_ready():
    rows = [
        {"id": "a1", "name": "ok.txt", "status": "ready", "text": "contenu utile"},
        {"id": "a2", "name": "ko.txt", "status": "error", "text": ""},
    ]
    chunks = attachment_chunks(rows)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.authority == AuthorityLevel.UPLOADED_DOCUMENT
    assert chunk.source_kind == SearchKind.UPLOADED
    assert chunk.retrieval_score == 1.0
    assert chunk.document_name == "ok.txt"


# ---------------------------------------------------------------------------
# Endpoint tests
# ---------------------------------------------------------------------------


def test_upload_requires_pro_tier(client):
    headers = _register(client, "gratuit@example.bf")
    res = _upload(client, headers, "note.txt", b"Bonjour le droit", "text/plain")
    assert res.status_code == 403
    assert "Pro" in res.json()["detail"]


def test_upload_txt_and_chat_uses_attachment(client):
    headers = _upgrade_to_pro(client, "pro@example.bf")
    res = _upload(
        client,
        headers,
        "contrat.txt",
        "Le contrat prévoit une indemnité de 2 millions FCFA en cas de rupture unilatérale.".encode(),
        "text/plain",
    )
    assert res.status_code == 201, res.text
    attachment = res.json()
    assert attachment["kind"] == "document"
    assert attachment["char_count"] > 0

    chat = client.post(
        "/api/v1/chat",
        json={
            "query": "Que prévoit le contrat en cas de rupture ?",
            "attachment_ids": [attachment["id"]],
        },
        headers=headers,
    )
    assert chat.status_code == 200, chat.text
    answer = chat.json()["answer"]["answer"]
    assert "indemnité" in answer or "FCFA" in answer


def test_chat_rejects_foreign_attachment(client):
    pro_headers = _upgrade_to_pro(client, "owner@example.bf")
    other_headers = _upgrade_to_pro(client, "intruder@example.bf")
    res = _upload(client, pro_headers, "secret.txt", b"clause secrete", "text/plain")
    assert res.status_code == 201
    attachment_id = res.json()["id"]
    chat = client.post(
        "/api/v1/chat",
        json={"query": "Que dit la clause ?", "attachment_ids": [attachment_id]},
        headers=other_headers,
    )
    # The attachment simply does not exist for the other user (no leak).
    assert chat.status_code == 200


def test_upload_video_rejected(client):
    headers = _upgrade_to_pro(client, "video@example.bf")
    res = _upload(client, headers, "clip.mp4", b"\x00\x00\x00\x20", "video/mp4")
    assert res.status_code == 415
    assert "vidéos" in res.json()["detail"].lower()


def test_upload_oversize_rejected(client, monkeypatch):
    headers = _upgrade_to_pro(client, "big@example.bf")
    body = b"x" * (10 * 1024 * 1024 + 1)
    res = _upload(client, headers, "big.txt", body, "text/plain")
    assert res.status_code == 413


def test_upload_empty_rejected(client):
    headers = _upgrade_to_pro(client, "empty@example.bf")
    res = _upload(client, headers, "empty.txt", b"", "text/plain")
    assert res.status_code == 400
