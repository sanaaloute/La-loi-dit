"""Upload content security: capped reads, magic-byte sniffing, ZIP-bomb
guard, executable blocklist and ClamAV scan behavior.

Unit-level: the routers' wiring is covered by the attachment/dossier
endpoint tests (renamed-executable and oversized cases here use the helpers
directly).
"""

import asyncio
import io
import zipfile

import pytest

from backend.core.config import get_settings
from backend.core.upload_security import (
    UploadRejectedError,
    UploadScannerUnavailableError,
    UploadTooLargeError,
    check_zip_safe,
    read_capped,
    scan_malware,
    sniff_content,
)


def _settings(**overrides):
    get_settings.cache_clear()
    settings = get_settings()
    if overrides:
        settings = settings.model_copy(update=overrides)
    return settings


def _zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _ooxml_bytes() -> bytes:
    return _zip_bytes({"[Content_Types].xml": b"<Types/>", "doc.xml": b"x" * 100})


class _FakeUpload:
    """Minimal async-upload stand-in served in fixed-size chunks."""

    def __init__(self, body: bytes, chunk_size: int = 4096):
        self._body = body
        self._chunk_size = chunk_size
        self._pos = 0

    async def read(self, n: int = -1) -> bytes:
        if self._pos >= len(self._body):
            return b""
        end = min(self._pos + self._chunk_size, len(self._body))
        chunk = self._body[self._pos : end]
        self._pos = end
        return chunk


# ---------------------------------------------------------------------------
# read_capped
# ---------------------------------------------------------------------------


def test_read_capped_under_limit_returns_everything():
    body = b"abcdef" * 1000
    assert asyncio.run(read_capped(_FakeUpload(body), len(body))) == body


def test_read_capped_aborts_at_limit():
    body = b"x" * (5 * 1024 * 1024)
    with pytest.raises(UploadTooLargeError):
        asyncio.run(read_capped(_FakeUpload(body), 1024 * 1024))


# ---------------------------------------------------------------------------
# sniff_content: magic bytes + executable blocklist
# ---------------------------------------------------------------------------


def test_sniff_accepts_real_pdf():
    sniff_content(b"%PDF-1.7\nbody", ".pdf")


def test_sniff_accepts_pdf_with_leading_junk():
    sniff_content(b"\x00" * 100 + b"%PDF-1.4", ".pdf")


def test_sniff_rejects_executable_renamed_pdf():
    with pytest.raises(UploadRejectedError):
        sniff_content(b"MZ\x90\x00\x03\x00\x00\x00", ".pdf")


def test_sniff_rejects_junk_as_pdf():
    with pytest.raises(UploadRejectedError):
        sniff_content(b"definitely not a pdf at all", ".pdf")


def test_sniff_rejects_elf_and_script_anywhere():
    for payload in (b"\x7fELF\x02\x01\x01\x00", b"#!/bin/bash\necho pwned"):
        with pytest.raises(UploadRejectedError):
            sniff_content(payload, ".txt")


def test_sniff_image_matrix():
    sniff_content(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, ".png")
    sniff_content(b"\xff\xd8\xff\xe0" + b"\x00" * 8, ".jpg")
    sniff_content(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 4, ".webp")
    with pytest.raises(UploadRejectedError):
        sniff_content(b"GIF89a animated", ".png")


def test_sniff_accepts_ooxml_zip():
    sniff_content(_ooxml_bytes(), ".docx")


def test_sniff_rejects_text_with_nul_bytes():
    with pytest.raises(UploadRejectedError):
        sniff_content(b"hello\x00world", ".txt")


def test_sniff_accepts_plain_text():
    sniff_content("Le contrat est nul.".encode("utf-8"), ".txt")


# ---------------------------------------------------------------------------
# check_zip_safe
# ---------------------------------------------------------------------------


def test_zip_guard_accepts_normal_ooxml():
    check_zip_safe(_ooxml_bytes(), ".docx", _settings())


def test_zip_guard_rejects_missing_content_types():
    body = _zip_bytes({"payload.bin": b"x" * 64})
    with pytest.raises(UploadRejectedError):
        check_zip_safe(body, ".xlsx", _settings())


def test_zip_guard_rejects_member_flood():
    body = _zip_bytes({f"f{i}.txt": b"x" for i in range(10)} | {"[Content_Types].xml": b"<T/>"})
    with pytest.raises(UploadRejectedError):
        check_zip_safe(body, ".docx", _settings(upload_zip_max_members=5))


def test_zip_guard_rejects_compression_bomb():
    # 5 MB of zeros compress to a few KB — a classic decompression bomb ratio.
    body = _zip_bytes({"[Content_Types].xml": b"<T/>", "big.xml": b"\x00" * (5 * 1024 * 1024)})
    with pytest.raises(UploadRejectedError):
        check_zip_safe(body, ".docx", _settings())


def test_zip_guard_ignores_non_zip_content():
    check_zip_safe(b"plain text, not a zip", ".txt", _settings())


# ---------------------------------------------------------------------------
# scan_malware (fake clamd over asyncio)
# ---------------------------------------------------------------------------


def _run_server(handler):
    """Run a one-shot fake clamd; returns (port, server task) via a starter."""

    async def _start():
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        asyncio.create_task(server.serve_forever())
        return port, server

    return _start


async def _fake_clamd_ok(reader, writer):
    await _read_instream(reader)
    writer.write(b"stream: OK\n")
    await writer.drain()
    writer.close()


async def _fake_clamd_found(reader, writer):
    await _read_instream(reader)
    writer.write(b"stream: Eicar-Test-Signature FOUND\n")
    await writer.drain()
    writer.close()


async def _read_instream(reader):
    header = await reader.readexactly(10)  # "zINSTREAM\0" — no trailing newline
    assert header == b"zINSTREAM\x00"
    while True:
        size = int.from_bytes(await reader.readexactly(4), "big")
        if size == 0:
            return
        await reader.readexactly(size)


def _scan(content, **overrides):
    return asyncio.run(scan_malware(content, _settings(**overrides)))


def test_scan_disabled_is_noop():
    _scan(b"MZ anything", upload_av_enabled=False)


def test_scan_ok_verdict_passes():
    async def scenario():
        port, server = await _run_server(_fake_clamd_ok)()
        try:
            await scan_malware(
                b"clean file",
                _settings(upload_av_enabled=True, clamav_host="127.0.0.1", clamav_port=port),
            )
        finally:
            server.close()

    asyncio.run(scenario())


def test_scan_found_verdict_rejected():
    async def scenario():
        port, server = await _run_server(_fake_clamd_found)()
        try:
            with pytest.raises(UploadRejectedError):
                await scan_malware(
                    b"evil file",
                    _settings(upload_av_enabled=True, clamav_host="127.0.0.1", clamav_port=port),
                )
        finally:
            server.close()

    asyncio.run(scenario())


def test_scan_unreachable_fail_closed():
    with pytest.raises(UploadScannerUnavailableError):
        _scan(
            b"anything",
            upload_av_enabled=True,
            upload_av_fail_closed=True,
            clamav_host="127.0.0.1",
            clamav_port=1,  # nothing listens there
            clamav_timeout_seconds=2,
        )


def test_scan_unreachable_fail_open_allows():
    _scan(
        b"anything",
        upload_av_enabled=True,
        upload_av_fail_closed=False,
        clamav_host="127.0.0.1",
        clamav_port=1,
        clamav_timeout_seconds=2,
    )
