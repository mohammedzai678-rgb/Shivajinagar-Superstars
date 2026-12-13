"""AI Assistant REST & Voice endpoints (API_CONTRACT.md §2 — Assistant)."""
from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.deps import (
    assert_ai_history_access,
    assert_astronaut_read_access,
    get_current_user,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import AIConversation, User
from backend.app.schemas.api import AssistantAskRequest
from backend.app.services.assistant_service import (
    ask_assistant,
    resolve_tts_audio_path,
    transcribe_voice_bytes,
    wrap_pcm16_to_wav,
)
from backend.app.services.serializers import serialize_ai_conversation

router = APIRouter(prefix="/assistant", tags=["assistant"])


@router.post("/ask")
def assistant_ask(
    body: AssistantAskRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target_ast_id = body.astronaut_id
    if user.role == "astronaut":
        if target_ast_id and target_ast_id != user.astronaut_id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users can only query their own physiological context.",
                code="forbidden_astronaut_scope",
            )
        target_ast_id = user.astronaut_id
    elif target_ast_id:
        assert_astronaut_read_access(user, target_ast_id)

    return ask_assistant(
        db=db,
        question=body.question,
        astronaut_id=target_ast_id,
        asked_by_user_id=user.id,
        channel=body.channel,
        speak=body.speak,
    )


@router.post("/voice")
async def assistant_voice(
    request: Request,
    astronaut_id: str | None = Query(default=None),
    speak: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target_ast_id = astronaut_id
    if user.role == "astronaut":
        if target_ast_id and target_ast_id != user.astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Forbidden astronaut scope.", code="forbidden")
        target_ast_id = user.astronaut_id
    elif target_ast_id:
        assert_astronaut_read_access(user, target_ast_id)

    content_type = (request.headers.get("content-type") or "").lower()
    wav_bytes: bytes

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("audio")
        if upload is None or not hasattr(upload, "read"):
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                "Multipart form must contain an 'audio' WAV file field.",
                code="missing_audio_field",
            )
        wav_bytes = await upload.read()  # type: ignore[misc]
    elif "audio/l16" in content_type:
        raw_pcm = await request.body()
        if not raw_pcm:
            raise AppError(status.HTTP_400_BAD_REQUEST, "Empty PCM audio body.", code="empty_audio")
        rate_match = re.search(r"rate=(\d+)", content_type)
        rate = int(rate_match.group(1)) if rate_match else 16000
        wav_bytes = wrap_pcm16_to_wav(raw_pcm, sample_rate=rate)
    else:
        raw_body = await request.body()
        if not raw_body:
            raise AppError(status.HTTP_400_BAD_REQUEST, "Empty audio payload.", code="empty_audio")
        if raw_body[:4] == b"RIFF":
            wav_bytes = raw_body
        else:
            wav_bytes = wrap_pcm16_to_wav(raw_body, sample_rate=16000)

    transcript, stt_ms = transcribe_voice_bytes(wav_bytes)
    result = ask_assistant(
        db=db,
        question=transcript,
        astronaut_id=target_ast_id,
        asked_by_user_id=user.id,
        channel="voice",
        speak=speak,
        transcript=transcript,
    )
    result["latency_ms"]["stt"] = stt_ms
    result["transcript"] = transcript
    return result


@router.get("/audio/{audio_id}.wav")
def get_assistant_audio(
    audio_id: str,
    fmt: str = Query(default="pcm16", pattern=r"^(pcm16|u8_16k)$"),
) -> FileResponse:
    wav_path = resolve_tts_audio_path(audio_id=audio_id, fmt=fmt)
    return FileResponse(path=str(wav_path), media_type="audio/wav", filename=f"{audio_id}.wav")


@router.get("/history")
def get_assistant_history(
    astronaut_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    target_ast_id = astronaut_id
    if user.role == "astronaut":
        if target_ast_id and target_ast_id != user.astronaut_id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users may only access their own AI conversation history.",
                code="forbidden_astronaut_scope",
            )
        target_ast_id = user.astronaut_id

    if not target_ast_id:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "Query parameter 'astronaut_id' is required.",
            code="missing_astronaut_id",
        )

    assert_ai_history_access(db, user, target_ast_id)
    rows = db.scalars(
        select(AIConversation)
        .where(AIConversation.astronaut_id == target_ast_id)
        .order_by(AIConversation.created_at.desc())
        .limit(limit)
    ).all()
    return [serialize_ai_conversation(r) for r in rows]
