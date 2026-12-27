"""Voice API endpoints for audio transcription and speech generation."""
import asyncio
import base64
from io import BytesIO
import logging
from pathlib import Path
import wave

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from openai import APIError, AsyncOpenAI

from app.auth import get_current_user_email
from app.config import (
    OPENAI_API_KEY,
    OPENAI_TRANSCRIPTION_MODEL,
    OPENAI_TTS_MODEL,
)
from app.schemas import SpeechRequest, TranscriptionResponse


router = APIRouter(
    prefix="/voice",
    tags=["voice"],
    dependencies=[Depends(get_current_user_email)],
)
logger = logging.getLogger(__name__)

MAX_AUDIO_FILE_SIZE = 25 * 1024 * 1024
ALLOWED_AUDIO_EXTENSIONS = {
    ".flac",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".mpga",
    ".m4a",
    ".ogg",
    ".wav",
    ".webm",
}
REALTIME_TIMEOUT_SECONDS = 60


class _VoiceProviderError(Exception):
    pass


def _require_openai_api_key() -> str:
    if not OPENAI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="OpenAI API is not configured",
        )
    return OPENAI_API_KEY


def _pcm_to_wav(pcm_audio: bytes) -> bytes:
    if not pcm_audio or len(pcm_audio) % 2:
        raise HTTPException(
            status_code=502,
            detail="Voice provider returned invalid audio",
        )

    output = BytesIO()
    with wave.open(output, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(24000)
        wav_file.writeframes(pcm_audio)
    return output.getvalue()


@router.post("/transcriptions/v1", response_model=TranscriptionResponse)
async def transcribe_audio(file: UploadFile = File(...)):
    """Transcribe an uploaded audio file."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="Audio file is required")

    extension = Path(file.filename).suffix.lower()
    if extension not in ALLOWED_AUDIO_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format. Allowed: {', '.join(sorted(ALLOWED_AUDIO_EXTENSIONS))}",
        )

    content = await file.read(MAX_AUDIO_FILE_SIZE + 1)
    if not content:
        raise HTTPException(status_code=400, detail="Audio file is empty")
    if len(content) > MAX_AUDIO_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Audio file exceeds the 25 MB limit")

    try:
        async with AsyncOpenAI(api_key=_require_openai_api_key()) as client:
            transcription = await client.audio.transcriptions.create(
                model=OPENAI_TRANSCRIPTION_MODEL,
                file=(
                    file.filename,
                    content,
                    file.content_type or "application/octet-stream",
                ),
            )
    except APIError as exc:
        logger.exception("OpenAI transcription request failed")
        raise HTTPException(
            status_code=502,
            detail="Audio transcription failed",
        ) from exc

    return TranscriptionResponse(text=transcription.text)


@router.post("/speech/v1")
async def generate_speech(request: SpeechRequest):
    """Generate an AI-voiced WAV file from text."""
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="Text is required")

    pcm_audio = bytearray()
    try:
        async with asyncio.timeout(REALTIME_TIMEOUT_SECONDS):
            async with AsyncOpenAI(api_key=_require_openai_api_key()) as client:
                async with client.realtime.connect(model=OPENAI_TTS_MODEL) as connection:
                    await connection.send(
                        {
                            "type": "session.update",
                            "session": {
                                "type": "realtime",
                                "output_modalities": ["audio"],
                                "instructions": (
                                    "Speak the user's text exactly as written. "
                                    "Do not add, omit, or paraphrase words."
                                ),
                                "audio": {
                                    "output": {
                                        "format": {
                                            "type": "audio/pcm",
                                            "rate": 24000,
                                        },
                                        "voice": request.voice,
                                    }
                                },
                            },
                        }
                    )

                    async for event in connection:
                        if event.type == "error":
                            raise _VoiceProviderError(
                                "Realtime session configuration failed"
                            )
                        if event.type == "session.updated":
                            break
                    else:
                        raise _VoiceProviderError(
                            "Realtime session closed before configuration"
                        )

                    await connection.send(
                        {
                            "type": "conversation.item.create",
                            "item": {
                                "type": "message",
                                "role": "user",
                                "content": [
                                    {"type": "input_text", "text": request.text}
                                ],
                            },
                        }
                    )
                    await connection.send(
                        {
                            "type": "response.create",
                            "response": {"output_modalities": ["audio"]},
                        }
                    )

                    async for event in connection:
                        if event.type == "error":
                            raise _VoiceProviderError(
                                "Realtime speech generation failed"
                            )
                        if event.type == "response.output_audio.delta":
                            pcm_audio.extend(base64.b64decode(event.delta))
                        elif event.type == "response.done":
                            if event.response.status != "completed":
                                raise _VoiceProviderError(
                                    "Realtime speech generation did not complete"
                                )
                            break
                    else:
                        raise _VoiceProviderError(
                            "Realtime session closed before speech completed"
                        )
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail="Speech generation timed out",
        ) from exc
    except (APIError, _VoiceProviderError) as exc:
        logger.exception("OpenAI speech generation request failed")
        raise HTTPException(
            status_code=502,
            detail="Speech generation failed",
        ) from exc

    audio = _pcm_to_wav(bytes(pcm_audio))
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={
            "Content-Disposition": 'attachment; filename="speech.wav"',
            "X-AI-Generated": "true",
        },
    )
