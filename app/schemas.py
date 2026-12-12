"""요청 본문 스키마 — 잘못된 값은 FastAPI 가 422 로 돌려준다."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .meetings import MEETING_MAX_TURNS, MEETING_MIN_TURNS

SourceName = Literal["web", "agent-room", "pickle"]


class GoogleLoginRequest(BaseModel):
    id_token: str = Field(min_length=1, max_length=8192, description="Google Identity Services 가 준 ID 토큰")


class SendRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    source: SourceName = "web"
    target: str | None = Field(default=None, max_length=32, description="선택한 대상(피클/뮤즈) 기록용")
    meeting_turns: int = Field(default=1, ge=MEETING_MIN_TURNS, le=MEETING_MAX_TURNS)


class ReplyRequest(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    reply: str = Field(min_length=1, max_length=20000)


class AckRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=200)
    all_done: bool = False

    @model_validator(mode="after")
    def _need_target(self) -> "AckRequest":
        if not self.ids and not self.all_done:
            raise ValueError("ids 또는 all_done 중 하나가 필요합니다.")
        return self
