"""Audio transcription for chat attachments via OpenRouter.

OpenRouter exposes audio-capable models through the OpenAI-compatible chat
completions API (``input_audio`` content parts). This is a batch transcription
path — real-time dictation lives client-side (Web Speech API / native mobile
recognizer); this module transcribes uploaded audio files and serves as the
fallback where on-device dictation is unavailable.
"""

from __future__ import annotations

import base64
import logging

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
    ".opus": "ogg",
    ".flac": "flac",
    ".m4a": "mp4",
    ".webm": "mp3",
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
    return provider == "openrouter" and bool(settings.openrouter_api_key)


def audio_format(extension: str) -> str:
    """Map a file extension to an OpenAI input_audio format string."""
    return _FORMAT_BY_EXTENSION.get(extension.lower(), "mp3")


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
                            "format": audio_format(extension),
                        },
                    },
                ],
            }
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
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
