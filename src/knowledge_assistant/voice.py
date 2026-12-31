"""Authenticated transcription. Saving a transcript is a separate user action."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from openai import APIError, APIStatusError, OpenAI

from knowledge_assistant.auth import get_settings
from knowledge_assistant.config import Settings
from knowledge_assistant.llm import GROQ_BASE_URL

router = APIRouter()
FORMATS = {"wav", "mp3", "m4a", "ogg", "flac", "webm", "mp4", "mpeg", "mpga"}


@router.post("/voice/transcribe")
def transcribe(file: UploadFile, settings: Settings = Depends(get_settings)) -> dict[str, str]:
    extension = Path(file.filename or "").suffix.lower().lstrip(".")
    if extension not in FORMATS:
        raise HTTPException(415, "Unsupported audio format.")
    data = file.file.read(settings.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "The recording is empty.")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "Audio exceeds the upload limit. Use a shorter recording.")
    if not settings.whisper_api_key:
        raise HTTPException(503, "Voice transcription is not configured.")
    try:
        with OpenAI(api_key=settings.whisper_api_key.get_secret_value(), base_url=GROQ_BASE_URL,
                    timeout=settings.llm_timeout_seconds, max_retries=0) as client:
            result = client.audio.transcriptions.create(
                model=settings.whisper_model, file=(f"note.{extension}", data),
                response_format="json", temperature=0)
    except APIStatusError as exc:
        if exc.status_code == 429:
            raise HTTPException(429, "Transcription limit reached. Try again later.") from None
        if exc.status_code in (400, 413, 415, 422):
            raise HTTPException(422, "Whisper could not process this audio. Try a shorter WAV or MP3.") from None
        raise HTTPException(503, "Groq transcription unavailable. Check the Whisper key and model.") from None
    except APIError:
        raise HTTPException(503, "Unable to reach Groq transcription. Try again later.") from None
    text = (result.text or "").strip()
    if not text:
        raise HTTPException(422, "No speech detected. Try recording again.")
    return {"text": text}
