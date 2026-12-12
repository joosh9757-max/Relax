"""테스트 공용 준비물.

실제 Google 호출은 httpx.MockTransport 로 바꿔 끼운다 — 네트워크 없이
tokeninfo 응답의 aud·email·email_verified·exp 경로를 그대로 검증한다.
"""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.security import GoogleVerifier, GOOGLE_TOKENINFO_URL  # noqa: E402

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
ALLOWED_EMAIL = "me@example.com"
SHARED_KEY = "test-shared-key-0123456789abcdef0123456789"
SESSION_SECRET = "test-session-secret-0123456789abcdef"

# 테스트용 가짜 Google 토큰 → tokeninfo 응답
TOKEN_RESPONSES: dict[str, dict] = {
    "good-token": {
        "aud": CLIENT_ID,
        "email": ALLOWED_EMAIL,
        "email_verified": "true",
        "name": "성현",
        "sub": "1234567890",
        "exp": int(time.time()) + 600,
    },
    "other-email": {
        "aud": CLIENT_ID,
        "email": "stranger@example.com",
        "email_verified": "true",
        "exp": int(time.time()) + 600,
    },
    "wrong-audience": {
        "aud": "someone-elses-client-id.apps.googleusercontent.com",
        "email": ALLOWED_EMAIL,
        "email_verified": "true",
        "exp": int(time.time()) + 600,
    },
    "unverified-email": {
        "aud": CLIENT_ID,
        "email": ALLOWED_EMAIL,
        "email_verified": "false",
        "exp": int(time.time()) + 600,
    },
    "expired": {
        "aud": CLIENT_ID,
        "email": ALLOWED_EMAIL,
        "email_verified": "true",
        "exp": int(time.time()) - 30,
    },
}

seen_requests: list[str] = []


async def tokeninfo_handler(request: httpx.Request) -> httpx.Response:
    assert str(request.url).startswith(GOOGLE_TOKENINFO_URL)
    token = request.url.params.get("id_token", "")
    seen_requests.append(str(request.url))
    payload = TOKEN_RESPONSES.get(token)
    if payload is None:
        return httpx.Response(400, json={"error": "invalid_token"})
    return httpx.Response(200, json=payload)


def _mock_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(tokeninfo_handler), timeout=5.0)


@pytest.fixture()
def make_app(tmp_path):
    """설정을 바꿔 가며 앱을 만들 수 있는 팩토리(데이터 파일은 테스트마다 새로)."""

    def _make(**overrides):
        data_file = overrides.pop("data_file", None) or (tmp_path / f"store-{uuid.uuid4().hex}.json")
        settings = Settings(
            google_client_id=overrides.pop("google_client_id", CLIENT_ID),
            allowed_emails=overrides.pop("allowed_emails", (ALLOWED_EMAIL,)),
            relay_shared_key=overrides.pop("relay_shared_key", SHARED_KEY),
            session_secret=overrides.pop("session_secret", SESSION_SECRET),
            data_file=str(data_file),
            session_ttl_seconds=overrides.pop("session_ttl_seconds", 24 * 60 * 60),
            rate_limit_per_minute=overrides.pop("rate_limit_per_minute", 1000),
            max_items=overrides.pop("max_items", 100),
            allowed_origins=overrides.pop("allowed_origins", ("*",)),
        )
        app = create_app(settings)
        app.state.google_verifier = GoogleVerifier(settings, client_factory=_mock_factory)
        return app

    return _make


@pytest.fixture()
def app(make_app):
    return make_app()


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def api_headers():
    return {"X-API-Key": SHARED_KEY}


@pytest.fixture()
def session_headers(client):
    response = client.post("/api/auth/google", json={"id_token": "good-token"})
    assert response.status_code == 200, response.text
    token = response.json()["session_token"]
    return {"Authorization": f"Bearer {token}"}
