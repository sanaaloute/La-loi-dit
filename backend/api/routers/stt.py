"""Speech-to-text endpoint: transcribe an audio file via the cloud STT model.

Accepts one audio file (m4a/mp3/wav/ogg) and returns its transcript using
backend.core.stt.transcribe_audio (OpenRouter Voxtral). Used by the mobile
dictation flow instead of on-device recognition, so no on-device language
model is required and French works out of the box on any device.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from pydantic import BaseModel

from backend.api.deps import get_ctx
from backend.core.models import Role
from backend.core.stt import SttUnavailableError, transcribe_audio
from backend.security.jwt import TokenPayload
from backend.security.rbac import require_role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stt", tags=["stt"])

_ALLOWED_EXTENSIONS = {".m4a", ".mp3", ".wav", ".ogg", ".aac", ".flac", ".webm", ".aiff", ".opus"}
_MAX_BYTES = 12 * 1024 * 1024


class TranscribeOut(BaseModel):
    transcript: str


@router.post("/transcribe", response_model=TranscribeOut)
async def transcribe(
    request: Request,
    file: UploadFile,
    user: TokenPayload = Depends(require_role(Role.VIEWER)),
) -> TranscribeOut:
    """Transcribe one audio file to text via the cloud STT model."""
    if not user.user_id:
        raise HTTPException(status_code=400, detail="registered account required")
    original = file.filename or "audio.m4a"
    extension = "." + original.rsplit(".", 1)[-1].lower() if "." in original else ".m4a"
    if extension not in _ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=415, detail=f"Format audio non pris en charge ({extension}).")
    content = await file.read()
    if len(content) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail="Fichier audio trop volumineux (max 12 Mo).")
    if not content:
        raise HTTPException(status_code=400, detail="Fichier audio vide.")
    settings = get_ctx(request).settings
    try:
        transcript = await transcribe_audio(settings, content, extension)
    except SttUnavailableError as exc:
        raise HTTPException(status_code=503, detail="La transcription audio n'est pas configurée.") from exc
    except Exception as exc:
        logger.warning("stt transcription failed", extra={"error": str(exc)})
        raise HTTPException(status_code=502, detail="La transcription a échoué côté fournisseur.") from exc
    return TranscribeOut(transcript=transcript)
