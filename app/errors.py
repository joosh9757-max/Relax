"""API 오류 타입 — 모든 오류 응답을 같은 모양으로 돌려주기 위한 것."""

from __future__ import annotations


class ApiError(Exception):
    """상태 코드·오류 코드·설명을 함께 들고 다니는 예외."""

    def __init__(self, status_code: int, code: str, detail: str = "", headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or code)
        self.status_code = status_code
        self.code = code
        self.detail = detail or code
        self.headers = headers or {}


class AuthError(ApiError):
    """인증·인가 실패."""

    def __init__(self, status_code: int = 401, code: str = "unauthorized", detail: str = "") -> None:
        headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else {}
        super().__init__(status_code, code, detail, headers)


class RateLimitError(ApiError):
    """분당 요청 한도 초과 — Retry-After 초를 함께 알려 준다."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            429,
            "rate_limited",
            f"요청이 너무 많아요. {retry_after}초 뒤에 다시 시도해 주세요.",
            {"Retry-After": str(max(1, int(retry_after)))},
        )
        self.retry_after = max(1, int(retry_after))
