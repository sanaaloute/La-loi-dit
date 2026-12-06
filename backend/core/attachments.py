"""Chat attachment handling: format policy and content extraction.

Documents go through the ingestion loaders (pdf/docx/txt/md/csv/html),
spreadsheets through openpyxl (converted to markdown tables), images through
the OCR worker, and audio through the OpenRouter STT path. Video is never
accepted. Extracted text feeds the chat pipeline as ``UPLOADED_DOCUMENT``
evidence (see ``core.constants.AUTHORITY_WEIGHTS`` — legal sources always win
conflicts against user documents).
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.core.config import Settings

logger = logging.getLogger(__name__)

DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".markdown", ".csv", ".xlsx", ".xls"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
AUDIO_EXTENSIONS = {".mp3", ".m4a", ".wav", ".ogg", ".opus", ".webm", ".aac", ".flac", ".aiff"}
ALLOWED_EXTENSIONS = DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS | AUDIO_EXTENSIONS

#: Hard cap on stored extracted text; pipeline injection truncates further.
MAX_EXTRACTED_CHARS = 200_000

#: Per-document content cap when injecting into the chat prompt.
MAX_INJECTED_CHARS_PER_DOC = 20_000


@dataclass
class AttachmentExtraction:
    """Outcome of extracting one uploaded file."""

    kind: str  # "document" | "image" | "audio"
    text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


def attachment_chunks(rows: list[dict[str, Any]]) -> list["EvidenceChunk"]:
    """Convert stored attachment rows to UPLOADED_DOCUMENT evidence chunks.

    Chunks carry retrieval_score=1.0 so they survive evidence_ranking, and
    their authority (0.50, below every legal source) guarantees that law wins
    conflicts against user-provided content. Content is capped per document
    so several attachments cannot exhaust the prompt budget.
    """
    from backend.core.models import AuthorityLevel, EvidenceChunk, SearchKind

    chunks: list[EvidenceChunk] = []
    for row in rows:
        if row.get("status") != "ready" or not row.get("text"):
            continue
        content = row["text"][:MAX_INJECTED_CHARS_PER_DOC]
        if len(row["text"]) > MAX_INJECTED_CHARS_PER_DOC:
            content += "\n… [document tronqué]"
        chunks.append(
            EvidenceChunk(
                chunk_id=f"attachment-{row['id']}",
                document_id=str(row["id"]),
                document_name=row.get("name") or "Document utilisateur",
                content=content,
                source_kind=SearchKind.UPLOADED,
                authority=AuthorityLevel.UPLOADED_DOCUMENT,
                retrieval_score=1.0,
            )
        )
    return chunks


class AttachmentError(ValueError):
    """User-facing extraction failure (message is safe to display)."""


def classify_extension(extension: str) -> str:
    """Return the attachment kind for a file extension, or '' when unsupported."""
    ext = extension.lower()
    if ext in DOCUMENT_EXTENSIONS:
        return "document"
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    return ""


def accepted_types_label() -> str:
    return "PDF, Word (docx), Excel, CSV, TXT, MD, images (PNG, JPEG, WebP) et audio (MP3, M4A, WAV, OGG)"


def _enforce_pdf_page_cap(path: Path, settings: Settings) -> None:
    """Reject over-long PDF uploads before any extraction work starts.

    A cheap probe open (xref read only — no rendering) so a crafted
    thousand-page attachment cannot burn the OCR/render budget. The loader
    gets the same cap as defense in depth; an unreadable file falls through
    to the loader, which produces its own error.
    """
    cap = settings.attachment_pdf_max_pages
    if cap <= 0:
        return
    try:
        import pymupdf
    except ImportError:
        return
    try:
        with pymupdf.open(str(path)) as probe:
            page_total = probe.page_count
    except Exception:
        return
    if page_total > cap:
        raise AttachmentError(
            f"PDF trop long ({page_total} pages, maximum {cap}). "
            "Découpez le document ou joignez un extrait."
        )


def _extract_xlsx(path: Path) -> str:
    """Convert each worksheet to a markdown-style table (openpyxl, values only)."""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise AttachmentError("Lecture Excel indisponible sur ce serveur (openpyxl manquant).") from exc
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise AttachmentError("Le fichier Excel n'a pas pu être lu.") from exc
    sheets: list[str] = []
    max_rows = 500  # never dump a whole spreadsheet into the prompt
    for sheet in workbook.worksheets:
        rows: list[str] = []
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index >= max_rows:
                rows.append(f"… ({len(rows)} premières lignes affichées)")
                break
            cells = ["" if value is None else str(value).strip() for value in row]
            while cells and cells[-1] == "":
                cells.pop()
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            sheets.append(f"### Feuille « {sheet.title} »\n" + "\n".join(rows))
    workbook.close()
    if not sheets:
        raise AttachmentError("Le fichier Excel ne contient aucune donnée.")
    return "\n\n".join(sheets)


async def extract_attachment(
    settings: Settings,
    filename: str,
    content: bytes,
) -> AttachmentExtraction:
    """Extract text from one uploaded file, dispatched by extension.

    Raises AttachmentError with a displayable French message on failure.
    """
    extension = Path(filename).suffix.lower()
    kind = classify_extension(extension)
    if not kind:
        raise AttachmentError(
            f"Format non pris en charge ({extension or 'inconnu'}). "
            f"Formats acceptés : {accepted_types_label()}. Les vidéos ne sont pas acceptées."
        )

    if kind == "audio":
        from backend.core.stt import SttUnavailableError, transcribe_audio

        try:
            text = await transcribe_audio(settings, content, extension)
        except SttUnavailableError as exc:
            raise AttachmentError(
                "La transcription audio n'est pas activée sur cet environnement."
            ) from exc
        except Exception as exc:
            logger.warning("audio transcription failed", extra={"error": str(exc)})
            raise AttachmentError("L'audio n'a pas pu être transcrit.") from exc
        return AttachmentExtraction(kind=kind, text=text[:MAX_EXTRACTED_CHARS])

    with tempfile.TemporaryDirectory(prefix="yawoto-attach-") as tmp_dir:
        temp_path = Path(tmp_dir) / f"upload{extension}"
        temp_path.write_bytes(content)
        try:
            if kind == "document" and extension == ".pdf":
                _enforce_pdf_page_cap(temp_path, settings)
            if kind == "document" and extension in {".xlsx", ".xls"}:
                text = _extract_xlsx(temp_path)
            elif kind == "document":
                from backend.ingestion.loaders import load_any

                document = await load_any(
                    temp_path,
                    max_pages=settings.attachment_pdf_max_pages or None,
                    ocr_max_pages=settings.attachment_ocr_max_pages,
                )
                text = document.text or "\n\n".join(document.pages)
                if not text.strip():
                    raise AttachmentError(
                        "Aucun texte extractible (document scanné illisible ou vide)."
                    )
            else:  # image
                from backend.ingestion.ocr import ocr_available, ocr_images

                if not ocr_available():
                    raise AttachmentError("L'OCR des images n'est pas disponible sur ce serveur.")
                results = ocr_images([temp_path])
                text = next(iter(results.values()), "").strip()
                if not text:
                    raise AttachmentError("Aucun texte lisible sur l'image.")
        except AttachmentError:
            raise
        except Exception as exc:
            logger.warning("attachment extraction failed", extra={"error": str(exc), "kind": kind})
            raise AttachmentError("Le contenu du fichier n'a pas pu être extrait.") from exc
    return AttachmentExtraction(kind=kind, text=text[:MAX_EXTRACTED_CHARS])
