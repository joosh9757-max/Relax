"""FastAPI 앱 — 비서실 지시 중계, 자동 회의 턴 넘기기, 에이전트 채팅 피드.

엔드포인트는 두 갈래의 인증을 모두 받는다.
- 사람(웹): Authorization: Bearer <24시간 세션 토큰>
- 서버·에이전트(유즈·피클): X-API-Key: <RELAY_SHARED_KEY>
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__
from .config import Settings
from .errors import ApiError
from .meetings import (
    MEETING_MAX_TURNS,
    SOURCE_MUSE,
    SOURCE_WEB,
    build_next_turn,
    meeting_header,
    new_item_id,
    new_meeting_id,
    topic_of,
)
from .schemas import AckRequest, GoogleLoginRequest, ReplyRequest, SendRequest
from .security import GoogleVerifier, RateLimiter, issue_session_token, require_auth
from .store import ItemStore
from .timeutil import created_key, utc_now_iso


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="AI Office Relay",
        description="피클 × 메타 뮤즈 AI 비서실 중계 서버",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    app.state.settings = settings
    app.state.store = ItemStore(settings.data_file, max_items=settings.max_items)
    app.state.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
    app.state.google_verifier = GoogleVerifier(settings)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.allowed_origins) or ["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key"],
        max_age=600,
    )

    # -- 오류 응답 통일 ---------------------------------------------------- #
    @app.exception_handler(ApiError)
    async def _api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"ok": False, "error": exc.code, "detail": exc.detail},
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "error": "validation_error",
                "detail": jsonable_encoder(exc.errors()),
            },
        )

    # -- 상태 확인 --------------------------------------------------------- #
    @app.get("/")
    async def root() -> dict[str, Any]:
        return {"ok": True, "service": "ai-office-relay", "version": __version__}

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "service": "ai-office-relay", "server_time": utc_now_iso()}

    # -- 인증 -------------------------------------------------------------- #
    @app.post("/api/auth/google")
    async def auth_google(payload: GoogleLoginRequest, request: Request) -> dict[str, Any]:
        claims = await request.app.state.google_verifier(payload.id_token)
        issued = issue_session_token(settings, claims["email"], claims.get("name"))
        return {"ok": True, **issued}

    @app.get("/api/auth/session")
    async def auth_session(principal=Depends(require_auth)) -> dict[str, Any]:
        return {"ok": True, "kind": principal.kind, "email": principal.email, "identity": principal.identity}

    # -- 비서실 지시 / 중계 ------------------------------------------------ #
    @app.get("/api/muse-chat/signal")
    async def muse_signal(request: Request, principal=Depends(require_auth)) -> dict[str, Any]:
        items = request.app.state.store.items()
        pending = [i for i in items if i.get("status") == "pending"]
        done = [i for i in items if i.get("status") == "done"]
        by_source = {SOURCE_WEB: 0, SOURCE_MUSE: 0, "pickle": 0}
        for item in pending:
            key = str(item.get("source") or SOURCE_WEB)
            by_source[key] = by_source.get(key, 0) + 1
        return {
            "ok": True,
            "has_pending": bool(pending),
            "pending": len(pending),
            "done": len(done),
            "total": len(items),
            "unacked": sum(1 for i in items if not i.get("acked", False)),
            "pending_by_source": by_source,
            "server_time": utc_now_iso(),
        }

    @app.post("/api/muse-chat/send")
    async def muse_send(payload: SendRequest, request: Request, principal=Depends(require_auth)) -> dict[str, Any]:
        store: ItemStore = request.app.state.store
        now = utc_now_iso()
        message = payload.message.strip()
        if not message:
            raise ApiError(422, "empty_message", "보낼 내용이 비어 있습니다.")

        item: dict[str, Any] = {
            "id": new_item_id(),
            "message": message,
            "source": payload.source,
            "status": "pending",
            "reply": None,
            "created_at": now,
            "replied_at": None,
            "acked": False,
            "meeting_id": None,
            "topic": None,
            "turn_index": None,
            "max_turns": None,
            "turns_left": None,
        }

        if payload.meeting_turns >= 2:
            # 2턴 이상이면 자동 회의 — 첫 턴은 유즈(agent-room)가 연다.
            max_turns = min(payload.meeting_turns, MEETING_MAX_TURNS)
            item.update(
                {
                    "source": SOURCE_MUSE,
                    "message": meeting_header(1, max_turns, message),
                    "meeting_id": new_meeting_id(),
                    "topic": topic_of(message),
                    "turn_index": 1,
                    "max_turns": max_turns,
                    "turns_left": max_turns - 1,
                }
            )

        store.add(item)
        return {"ok": True, "item": item, "counts": store.counts()}

    @app.get("/api/muse-chat/pending")
    async def muse_pending(
        request: Request,
        source: str | None = Query(default=None, description="쉼표로 구분한 source 필터(web,agent-room,pickle)"),
        exclude_source: str | None = Query(default=None, description="제외할 source(쉼표 구분)"),
        limit: int = Query(default=20, ge=1, le=100),
        principal=Depends(require_auth),
    ) -> dict[str, Any]:
        items = [i for i in request.app.state.store.items() if i.get("status") == "pending"]
        if source:
            wanted = {part.strip() for part in source.split(",") if part.strip()}
            items = [i for i in items if i.get("source") in wanted]
        if exclude_source:
            blocked = {part.strip() for part in exclude_source.split(",") if part.strip()}
            items = [i for i in items if i.get("source") not in blocked]
        items.sort(key=created_key)
        items = items[:limit]
        return {"ok": True, "count": len(items), "items": items, "server_time": utc_now_iso()}

    @app.post("/api/muse-chat/reply")
    async def muse_reply(payload: ReplyRequest, request: Request, principal=Depends(require_auth)) -> dict[str, Any]:
        store: ItemStore = request.app.state.store
        now = utc_now_iso()
        reply_text = payload.reply.strip()
        if not reply_text:
            raise ApiError(422, "empty_reply", "답변이 비어 있습니다.")

        duplicate = False
        item_out: dict[str, Any] | None = None
        next_turn: dict[str, Any] | None = None

        with store.transaction() as items:
            item = next((i for i in items if i.get("id") == payload.id), None)
            if item is None:
                raise ApiError(404, "item_not_found", "해당 id의 항목이 없습니다.")

            if item.get("status") == "done":
                # 규칙 2: 같은 항목에 다시 답해도 다음 턴을 만들지 않는다.
                duplicate = True
                item_out = dict(item)
            else:
                item["status"] = "done"
                item["reply"] = reply_text
                item["replied_at"] = now
                item_out = dict(item)
                candidate = build_next_turn(item, items, now)
                if candidate is not None:
                    items.append(candidate)
                    next_turn = dict(candidate)

        return {
            "ok": True,
            "duplicate": duplicate,
            "item": item_out,
            "next_turn": next_turn,
            "counts": store.counts(),
        }

    @app.post("/api/muse-chat/replies/ack")
    async def muse_ack(payload: AckRequest, request: Request, principal=Depends(require_auth)) -> dict[str, Any]:
        store: ItemStore = request.app.state.store
        wanted = {i for i in payload.ids if i}
        acked: list[str] = []
        with store.transaction() as items:
            for item in items:
                if item.get("acked"):
                    continue
                if payload.all_done and item.get("status") == "done":
                    item["acked"] = True
                    acked.append(str(item["id"]))
                elif item.get("id") in wanted:
                    item["acked"] = True
                    acked.append(str(item["id"]))
        return {"ok": True, "acked": acked, "count": len(acked), "counts": store.counts()}

    # -- 에이전트 채팅방 피드(읽기 전용) ----------------------------------- #
    @app.get("/api/agent-chat/feed")
    async def agent_feed(
        request: Request,
        limit: int = Query(default=100, ge=1, le=200),
        principal=Depends(require_auth),
    ) -> dict[str, Any]:
        items = sorted(request.app.state.store.items(), key=created_key)
        if len(items) > limit:
            items = items[-limit:]
        waiting = [i for i in items if i.get("status") == "pending"]
        done = [i for i in items if i.get("status") == "done"]
        return {
            "ok": True,
            "items": items,
            "waiting": waiting,
            "done": done,
            "counts": {
                "total": len(items),
                "pending": len(waiting),
                "done": len(done),
                "unacked": sum(1 for i in items if not i.get("acked", False)),
            },
            "server_time": utc_now_iso(),
            "read_only": True,
        }

    return app


# uvicorn app.main:app 로 띄운다.
app = create_app()
