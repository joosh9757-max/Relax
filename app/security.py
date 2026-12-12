"""인증·세션·요청 제한.

- Google ID 토큰: Google tokeninfo 엔드포인트에 물어 서명·만료를 확인하고,
  `aud` 를 GOOGLE_CLIENT_ID 와, `email` 을 ALLOWED_EMAILS 와 대조한다.
- 세션 토큰: HMAC-SHA256 서명을 붙인 24시간 토큰(무상태).
- 공유키: 서버·에이전트는 X-API-Key 헤더로 RELAY_SHARED_KEY 를 보낸다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx
from fastapi import Request

from .config import Settings
from .errors import AuthError, RateLimitError
from .timeutil import iso_from_ts

GOOGLE_TOKENINFO_URL = "https://oauth2.googleapis.com/tokeninfo"


@dataclass(frozen=True)
class Principal:
    """요청을 보낸 주체 — 세션(사람) 또는 공유키(서버·에이전트)."""

    kind: str  # "session" | "api"
    identity: str
    email: str | None = None


# --------------------------------------------------------------------------- #
# 세션 토큰
# --------------------------------------------------------------------------- #


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _sign(secret: str, body: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return _b64u_encode(digest)


def issue_session_token(
    settings: Settings,
    email: str,
    name: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """24시간짜리 HMAC 세션 토큰을 발급한다."""
    issued_at = int(time.time() if now is None else now)
    expires_at = issued_at + int(settings.session_ttl_seconds)
    payload = {
        "sub": email,
        "email": email,
        "name": name or email.split("@")[0],
        "iat": issued_at,
        "exp": expires_at,
    }
    body = _b64u_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    token = f"{body}.{_sign(settings.session_secret, body)}"
    return {
        "session_token": token,
        "email": payload["email"],
        "name": payload["name"],
        "expires_at": iso_from_ts(expires_at),
        "expires_in": expires_at - issued_at,
    }


def verify_session_token(settings: Settings, token: str, now: float | None = None) -> dict[str, Any]:
    if not token or "." not in token:
        raise AuthError(401, "invalid_session", "세션 토큰 형식이 올바르지 않습니다.")
    body, _, signature = token.partition(".")
    expected = _sign(settings.session_secret, body)
    if not hmac.compare_digest(signature, expected):
        raise AuthError(401, "invalid_session", "세션 토큰 서명이 올바르지 않습니다.")
    try:
        payload = json.loads(_b64u_decode(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AuthError(401, "invalid_session", "세션 토큰을 해석하지 못했습니다.") from exc
    if not isinstance(payload, dict) or not payload.get("email"):
        raise AuthError(401, "invalid_session", "세션 토큰에 사용자 정보가 없습니다.")
    current = int(time.time() if now is None else now)
    if int(payload.get("exp") or 0) <= current:
        raise AuthError(401, "session_expired", "세션이 만료되었습니다. 다시 로그인해 주세요.")
    return payload


# --------------------------------------------------------------------------- #
# Google ID 토큰
# --------------------------------------------------------------------------- #


class GoogleVerifier:
    """Google ID 토큰 검증기.

    tokeninfo 응답에서 aud·email·email_verified·exp 를 확인한다.
    테스트는 client_factory 로 가짜 httpx 클라이언트를 넣어 네트워크 없이 검증한다.
    """

    def __init__(
        self,
        settings: Settings,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings
        self._client_factory = client_factory
        self._now = now or time.time

    async def _lookup(self, id_token: str) -> httpx.Response:
        if self._client_factory is not None:
            client = self._client_factory()
            try:
                return await client.get(GOOGLE_TOKENINFO_URL, params={"id_token": id_token})
            finally:
                await client.aclose()
        async with httpx.AsyncClient(timeout=10.0) as client:
            return await client.get(GOOGLE_TOKENINFO_URL, params={"id_token": id_token})

    async def __call__(self, id_token: str) -> dict[str, Any]:
        settings = self.settings
        if not settings.google_client_id:
            raise AuthError(503, "google_not_configured", "GOOGLE_CLIENT_ID가 설정되지 않았습니다.")
        if not isinstance(id_token, str) or not id_token.strip():
            raise AuthError(401, "invalid_google_token", "Google ID 토큰이 비어 있습니다.")
        try:
            response = await self._lookup(id_token.strip())
        except httpx.HTTPError as exc:
            raise AuthError(502, "google_unreachable", "Google 토큰 검증 서버에 연결하지 못했습니다.") from exc
        if response.status_code != 200:
            raise AuthError(401, "invalid_google_token", "Google ID 토큰을 검증하지 못했습니다.")
        try:
            data = response.json()
        except ValueError as exc:
            raise AuthError(401, "invalid_google_token", "Google 응답을 해석하지 못했습니다.") from exc
        if not isinstance(data, dict):
            raise AuthError(401, "invalid_google_token", "Google 응답 형식이 올바르지 않습니다.")

        audience = str(data.get("aud") or "")
        if not hmac.compare_digest(audience, settings.google_client_id):
            raise AuthError(401, "audience_mismatch", "이 앱의 클라이언트 ID로 발급된 토큰이 아닙니다.")

        verified = str(data.get("email_verified", "")).lower()
        if verified not in {"true", "1"}:
            raise AuthError(401, "email_unverified", "이메일이 확인되지 않은 Google 계정입니다.")

        email = str(data.get("email") or "").strip().lower()
        if not email:
            raise AuthError(401, "invalid_google_token", "Google 계정 이메일을 찾지 못했습니다.")

        expires = int(data.get("exp") or 0)
        if expires and expires <= int(self._now()):
            raise AuthError(401, "google_token_expired", "Google ID 토큰이 만료되었습니다.")

        if not settings.allowed_emails:
            raise AuthError(503, "allowed_emails_not_configured", "ALLOWED_EMAILS가 설정되지 않았습니다.")
        if email not in settings.allowed_emails:
            raise AuthError(403, "email_not_allowed", "허용 목록에 없는 계정입니다.")

        name = str(data.get("name") or data.get("given_name") or "").strip() or email.split("@")[0]
        return {"email": email, "name": name, "sub": data.get("sub"), "expires_at": expires}


# --------------------------------------------------------------------------- #
# 분당 요청 제한
# --------------------------------------------------------------------------- #


class RateLimiter:
    """1분 슬라이딩 윈도 한도. 주체별로 센다."""

    def __init__(
        self,
        limit: int,
        window_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.limit = int(limit)
        self.window = int(window_seconds)
        self.clock = clock or time.monotonic
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        if self.limit <= 0:
            return
        now = self.clock()
        with self._lock:
            hits = [t for t in self._hits.get(key, ()) if now - t < self.window]
            if len(hits) >= self.limit:
                wait = max(1, math.ceil(self.window - (now - hits[0])))
                self._hits[key] = hits
                raise RateLimitError(wait)
            hits.append(now)
            self._hits[key] = hits
            if len(self._hits) > 4096:  # 오래된 빈 버킷 정리
                self._hits = {k: v for k, v in self._hits.items() if v and now - v[-1] < self.window}

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# --------------------------------------------------------------------------- #
# FastAPI 의존성
# --------------------------------------------------------------------------- #


async def require_auth(request: Request) -> Principal:
    """X-API-Key(공유키) 또는 Authorization: Bearer(세션) 중 하나를 요구한다."""
    settings: Settings = request.app.state.settings
    limiter: RateLimiter = request.app.state.rate_limiter

    provided_key = request.headers.get("x-api-key", "")
    principal: Principal | None = None
    if provided_key:
        if settings.relay_shared_key and hmac.compare_digest(provided_key, settings.relay_shared_key):
            principal = Principal(kind="api", identity="shared-key")
        else:
            raise AuthError(401, "invalid_api_key", "X-API-Key가 올바르지 않습니다.")

    if principal is None:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AuthError(401, "missing_credentials", "세션 토큰이나 X-API-Key가 필요합니다.")
        claims = verify_session_token(settings, token.strip())
        principal = Principal(kind="session", identity=str(claims["email"]), email=str(claims["email"]))

    limiter.check(principal.identity)
    return principal
