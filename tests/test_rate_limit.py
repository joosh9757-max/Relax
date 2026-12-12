"""분당 요청 제한 — 429 와 Retry-After."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.security import RateLimiter


def test_rate_limit_returns_429_with_retry_after(make_app):
    app = make_app(rate_limit_per_minute=3)
    headers = {"X-API-Key": "test-shared-key-0123456789abcdef0123456789"}
    with TestClient(app) as client:
        for _ in range(3):
            assert client.get("/api/muse-chat/signal", headers=headers).status_code == 200
        blocked = client.get("/api/muse-chat/signal", headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["error"] == "rate_limited"
    retry_after = int(blocked.headers["Retry-After"])
    assert 1 <= retry_after <= 60


def test_rate_limit_counts_per_principal(make_app, session_headers):
    app = make_app(rate_limit_per_minute=2)
    api_headers = {"X-API-Key": "test-shared-key-0123456789abcdef0123456789"}
    with TestClient(app) as client:
        login = client.post("/api/auth/google", json={"id_token": "good-token"}).json()
        user_headers = {"Authorization": f"Bearer {login['session_token']}"}
        assert client.get("/api/muse-chat/signal", headers=api_headers).status_code == 200
        assert client.get("/api/muse-chat/signal", headers=api_headers).status_code == 200
        assert client.get("/api/muse-chat/signal", headers=api_headers).status_code == 429
        # 다른 주체(사람 세션)는 자기 한도를 새로 쓴다.
        assert client.get("/api/muse-chat/signal", headers=user_headers).status_code == 200


def test_rate_limiter_window_resets():
    now = [1000.0]
    limiter = RateLimiter(limit=2, window_seconds=60, clock=lambda: now[0])
    limiter.check("k")
    limiter.check("k")
    try:
        limiter.check("k")
    except Exception as exc:  # RateLimitError
        assert getattr(exc, "retry_after", 0) >= 1
    else:  # pragma: no cover
        raise AssertionError("한도를 넘겼는데 통과했다")
    now[0] += 61
    limiter.check("k")  # 창이 지나면 다시 허용


def test_rate_limit_can_be_disabled(make_app):
    app = make_app(rate_limit_per_minute=0)
    headers = {"X-API-Key": "test-shared-key-0123456789abcdef0123456789"}
    with TestClient(app) as client:
        for _ in range(30):
            assert client.get("/api/muse-chat/signal", headers=headers).status_code == 200
