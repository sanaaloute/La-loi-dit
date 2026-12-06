"""Upload content security: capped streaming reads, magic-byte sniffing,
ZIP-bomb guards and optional ClamAV scanning.

Shared by every upload endpoint (chat attachments, dossiers, corpus
documents, admin legal-docs, avatars) so the policy lives in exactly one
place. The checks are layered, cheapest first:

1. ``read_capped`` — chunked read that aborts at the size cap instead of
   buffering the whole request body (``Content-Length`` is client-controlled
   and absent under chunked transfer encoding, so it is never trusted).
2. ``sniff_content`` — the bytes must look like the declared extension
   (``evil.exe`` renamed ``.pdf`` is rejected) and must not carry an
   executable signature regardless of extension.
3. ``check_zip_safe`` — docx/xlsx archives are inspected via their central
   directory *before* python-docx/openpyxl parse them: member count, total
   uncompressed size and compression ratio are bounded (zip bombs).
4. ``scan_malware`` — optional ClamAV INSTREAM scan, fail-closed in
   production when enabled.

Routers translate the exceptions: ``UploadTooLargeError`` -> 413,
``UploadRejectedError`` -> 415, ``UploadScannerUnavailableError`` -> 503.
"""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from fastapi import UploadFile

    from backend.core.config import Settings

logger = logging.getLogger(__name__)

_READ_CHUNK = 64 * 1024
_AV_CHUNK = 256 * 1024


class UploadTooLargeError(Exception):
    """The stream exceeded the caller's size cap (-> HTTP 413)."""


class UploadRejectedError(Exception):
    """The content failed a security check (-> HTTP 415)."""


class UploadScannerUnavailableError(Exception):
    """The AV scanner was unreachable in fail-closed mode (-> HTTP 503)."""


async def read_capped(file: "UploadFile", max_bytes: int) -> bytes:
    """Read an upload in chunks, raising the moment it exceeds ``max_bytes``.

    Unlike ``await file.read()`` followed by a length check, the buffer never
    grows past the cap + one chunk, so a client streaming gigabytes (no
    Content-Length, chunked encoding) cannot exhaust server memory.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise UploadTooLargeError(
                f"Fichier trop volumineux (max {max_bytes // (1024 * 1024)} Mo)"
            )
        chunks.append(chunk)
    return b"".join(chunks)


# ---------------------------------------------------------------------------
# Magic-byte sniffing
# ---------------------------------------------------------------------------

#: Executable/container signatures rejected regardless of declared type.
#: MZ (Windows PE), ELF, Mach-O (32/64-bit, both endians), fat Mach-O / Java
#: class, and shebang scripts. None of these ever starts a legitimate
#: document, image or audio upload.
_EXEC_SIGNATURES = (
    b"MZ",
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"#!",
)

_ZIP_MAGIC = b"PK\x03\x04"
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".html", ".htm"}
_ZIP_OOXML_EXTENSIONS = {".docx", ".xlsx"}


def _matches_any(content: bytes, signatures: tuple[bytes, ...], offset: int = 0) -> bool:
    return any(content.startswith(sig, offset) for sig in signatures)


def _is_text_like(content: bytes) -> bool:
    """Heuristic for txt/md/csv/html: no NUL bytes and decodable."""
    sample = content[:8192]
    if b"\x00" in sample:
        return False
    for encoding in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            sample.decode(encoding)
            return True
        except UnicodeDecodeError:
            continue
    return False


def _sniff_ok(content: bytes, extension: str) -> bool:
    """True when the leading bytes are consistent with ``extension``."""
    ext = extension.lower()
    head = content[:16]
    if ext == ".pdf":
        # The PDF spec allows the %PDF- header anywhere in the first 1024 B
        # (leading junk); PyMuPDF — the real boundary — is just as tolerant.
        return b"%PDF-" in content[:1024]
    if ext in _ZIP_OOXML_EXTENSIONS:
        return head.startswith(_ZIP_MAGIC)
    if ext == ".xls":
        return head.startswith(_OLE2_MAGIC)
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return head.startswith(b"RIFF") and content[8:12] == b"WEBP"
    if ext == ".mp3":
        return head.startswith(b"ID3") or (
            len(head) >= 2 and head[0] == 0xFF and bool(head[1] & 0xE0)
        )
    if ext in (".m4a", ".aac"):
        return content[4:8] == b"ftyp" or (
            len(head) >= 2 and head[0] == 0xFF and bool(head[1] & 0xE0)
        )
    if ext == ".wav":
        return head.startswith(b"RIFF") and content[8:12] == b"WAVE"
    if ext in (".ogg", ".opus"):
        return head.startswith(b"OggS")
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")  # EBML
    if ext == ".flac":
        return head.startswith(b"fLaC")
    if ext == ".aiff":
        return head.startswith(b"FORM") and content[8:12] in (b"AIFF", b"AIFC")
    if ext in _TEXT_EXTENSIONS:
        return _is_text_like(content)
    # Unknown extension: the caller's allowlist decides, sniffing abstains.
    return True


def sniff_content(content: bytes, extension: str) -> None:
    """Reject content that is not what its extension claims (-> 415).

    Also rejects executable signatures in ANY upload, independent of the
    declared type.
    """
    if not content:
        return  # empty files are rejected by the callers' own validation
    if _matches_any(content, _EXEC_SIGNATURES):
        raise UploadRejectedError(
            "Le contenu du fichier ressemble à un programme exécutable, "
            "pas à un document. Téléversement refusé."
        )
    if not _sniff_ok(content, extension):
        raise UploadRejectedError(
            f"Le contenu du fichier ne correspond pas au format déclaré ({extension}). "
            "Téléversement refusé."
        )


# ---------------------------------------------------------------------------
# ZIP-bomb guard (docx/xlsx are ZIP archives)
# ---------------------------------------------------------------------------


def inspect_zip(content: bytes, settings: "Settings") -> list[str]:
    """Validate ZIP metadata and return the member names.

    Only the central directory is read — nothing is decompressed — so this
    safely precedes python-docx/openpyxl, which WOULD decompress on parse.
    Raises UploadRejectedError on bombs and malformed archives.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
        infos = archive.infolist()
    except (zipfile.BadZipFile, RuntimeError) as exc:
        raise UploadRejectedError("Archive Office illisible ou corrompue.") from exc
    if len(infos) > settings.upload_zip_max_members:
        raise UploadRejectedError("Archive Office trop complexe (trop d'entrées).")
    total_uncompressed = sum(info.file_size for info in infos)
    if total_uncompressed > settings.upload_zip_max_uncompressed_bytes:
        raise UploadRejectedError("Archive Office trop volumineuse une fois décompressée.")
    if len(content) > 0 and total_uncompressed / len(content) > settings.upload_zip_max_ratio:
        raise UploadRejectedError(
            "Archive Office suspecte (taux de compression anormal)."
        )
    return [info.filename for info in infos]


def check_zip_safe(content: bytes, extension: str, settings: "Settings") -> None:
    """ZIP guard for the OOXML formats; no-op for non-ZIP content."""
    if not content.startswith(_ZIP_MAGIC):
        return
    names = inspect_zip(content, settings)
    if extension.lower() in _ZIP_OOXML_EXTENSIONS and "[Content_Types].xml" not in names:
        raise UploadRejectedError(
            f"Le fichier n'est pas un vrai document Office ({extension})."
        )


# ---------------------------------------------------------------------------
# ClamAV scanning (optional, clamd INSTREAM)
# ---------------------------------------------------------------------------


def _av_fail_closed(settings: "Settings") -> bool:
    if settings.upload_av_fail_closed is not None:
        return settings.upload_av_fail_closed
    return settings.is_production


async def scan_malware(content: bytes, settings: "Settings") -> None:
    """Scan one upload with clamd's INSTREAM protocol.

    Disabled unless ``upload_av_enabled``; when the scanner is unreachable
    the upload is rejected (fail-closed, the production default) or allowed
    with a warning (explicit opt-out).
    """
    if not settings.upload_av_enabled:
        return
    fail_closed = _av_fail_closed(settings)
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(settings.clamav_host, settings.clamav_port),
            timeout=settings.clamav_timeout_seconds,
        )
        writer.write(b"zINSTREAM\x00")
        for start in range(0, len(content), _AV_CHUNK):
            chunk = content[start : start + _AV_CHUNK]
            writer.write(len(chunk).to_bytes(4, "big") + chunk)
        writer.write((0).to_bytes(4, "big"))
        await writer.drain()
        response = await asyncio.wait_for(
            reader.readline(), timeout=settings.clamav_timeout_seconds
        )
    except (OSError, asyncio.TimeoutError) as exc:
        if fail_closed:
            raise UploadScannerUnavailableError(
                "L'analyse antivirus est indisponible ; réessayez plus tard."
            ) from exc
        logger.warning("ClamAV unreachable, upload allowed (fail-open): %s", exc)
        return
    finally:
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except OSError:
                pass

    verdict = response.decode("utf-8", errors="replace").strip()
    if verdict.endswith("FOUND"):
        signature = verdict.rsplit(" ", 2)[-2] if " " in verdict else "unknown"
        logger.warning("malware upload rejected", extra={"signature": signature})
        raise UploadRejectedError(
            "Le fichier a été identifié comme malveillant par l'antivirus. "
            "Téléversement refusé."
        )
    if not verdict.endswith("OK"):
        if fail_closed:
            raise UploadScannerUnavailableError(
                "L'analyse antivirus a échoué ; réessayez plus tard."
            )
        logger.warning("ClamAV returned an unexpected verdict, upload allowed: %s", verdict)


# ---------------------------------------------------------------------------
# One-call policy used by the routers
# ---------------------------------------------------------------------------


async def validate_upload(content: bytes, extension: str, settings: "Settings") -> None:
    """Full upload policy: executable blocklist + magic bytes + ZIP + AV."""
    sniff_content(content, extension)
    check_zip_safe(content, extension, settings)
    await scan_malware(content, settings)
