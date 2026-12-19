"""Audio transcription for chat attachments via OpenRouter.

OpenRouter exposes audio-capable models through the OpenAI-compatible chat
completions API (``input_audio`` content parts). This batch transcription path
serves both uploaded audio attachments and mobile dictation, so devices do not
need an on-device speech-recognition model.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path
import tempfile

import httpx

from backend.core.config import Settings
from backend.core.llm import PROVIDER_DEFAULT_API_BASES

logger = logging.getLogger(__name__)

#: OpenAI input_audio format per file extension (what OpenRouter accepts).
_FORMAT_BY_EXTENSION = {
    ".mp3": "mp3",
    ".wav": "wav",
    ".aiff": "aiff",
    ".aac": "aac",
    ".ogg": "ogg",
    ".opus": "opus",
    ".flac": "flac",
    ".m4a": "m4a",
    ".webm": "webm",
}

_TRANSCRIBE_PROMPT = (
    "Transcris fidèlement cet enregistrement audio en français, sans commentaire "
    "ni reformulation. Si l'audio est dans une autre langue, transcris dans la "
    "langue parlée. Réponds uniquement avec la transcription."
)


class SttUnavailableError(RuntimeError):
    """Audio transcription is not configured on this environment."""


def stt_available(settings: Settings) -> bool:
    """True when the configured provider can transcribe audio."""
    provider = (settings.llm_provider or "").strip().lower()
    return provider == "openrouter" and bool(settings.llm_api_key or settings.openrouter_api_key)


def audio_format(extension: str) -> str:
    """Map a file extension to an OpenAI input_audio format string."""
    return _FORMAT_BY_EXTENSION.get(extension.lower(), "mp3")


async def _normalize_audio(audio_bytes: bytes, extension: str) -> tuple[bytes, str]:
    extension = extension.lower()
    if extension not in {".m4a", ".aiff", ".aac", ".ogg", ".opus", ".flac", ".webm"}:
        return audio_bytes, audio_format(extension)
    with tempfile.TemporaryDirectory(prefix="yawoto-stt-") as directory:
        source = Path(directory) / f"input{extension}"
        target = Path(directory) / "output.wav"
        await asyncio.to_thread(source.write_bytes, audio_bytes)
        try:
            process = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(source),
                "-vn",
                "-map_metadata",
                "-1",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                "-threads",
                "1",
                str(target),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise SttUnavailableError("La conversion audio nécessite ffmpeg.") from exc
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=60.0)
        except TimeoutError:
            process.kill()
            await process.communicate()
            raise RuntimeError("audio conversion timed out")
        if process.returncode != 0:
            detail = stderr.decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"audio conversion failed: {detail}")
        return await asyncio.to_thread(target.read_bytes), "wav"


async def transcribe_audio(
    settings: Settings,
    audio_bytes: bytes,
    extension: str,
    *,
    timeout: float = 120.0,
) -> str:
    """Transcribe one audio file through the configured STT model.

    Raises SttUnavailableError when audio transcription is not configured, and
    httpx errors when the provider call itself fails.
    """
    if not stt_available(settings):
        raise SttUnavailableError(
            "La transcription audio nécessite le provider OpenRouter."
        )
    audio_bytes, provider_format = await _normalize_audio(audio_bytes, extension)
    base = (settings.llm_api_base or "").strip() or PROVIDER_DEFAULT_API_BASES["openrouter"]
    payload = {
        "model": settings.stt_model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _TRANSCRIBE_PROMPT},
                    {
                        "type": "input_audio",
                        "input_audio": {
                            "data": base64.b64encode(audio_bytes).decode("ascii"),
                            "format": provider_format,
                        },
                    },
                ],
            }
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key or settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(f"{base}/chat/completions", json=payload, headers=headers)
    if response.status_code != 200:
        logger.warning("stt transcription failed", extra={"status": response.status_code})
        raise httpx.HTTPStatusError(
            f"stt provider returned {response.status_code}",
            request=response.request,
            response=response,
        )
    body = response.json()
    try:
        text = body["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("stt provider returned an empty transcript") from exc
    if not text:
        raise RuntimeError("stt provider returned an empty transcript")
    return text
