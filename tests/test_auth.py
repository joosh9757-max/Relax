"""Google 로그인·세션 토큰·공유키 인증 테스트."""

from __future__ import annotations

import time

from app.config import Settings
from app.security import issue_session_token, verify_session_token


def test_health_needs_no_auth(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_google_login_issues_24h_session(client, session_headers):
    response = client.post("/api/auth/google", json={"id_token": "good-token"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["email"] == "me@example.com"
    assert body["expires_in"] == 24 * 60 * 60
    assert body["session_token"].count(".") == 1

    me = client.get("/api/auth/session", headers=session_headers)
    assert me.status_code == 200
    assert me.json()["email"] == "me@example.com"
    assert me.json()["kind"] == "session"


def test_google_login_rejects_unknown_token(client):
    response = client.post("/api/auth/google", json={"id_token": "not-a-real-token"})
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_google_token"


def test_google_login_rejects_wrong_audience(client):
    response = client.post("/api/auth/google", json={"id_token": "wrong-audience"})
    assert response.status_code == 401
    assert response.json()["error"] == "audience_mismatch"


def test_google_login_rejects_email_outside_allow_list(client):
    response = client.post("/api/auth/google", json={"id_token": "other-email"})
    assert response.status_code == 403
    assert response.json()["error"] == "email_not_allowed"


def test_google_login_rejects_unverified_email(client):
    response = client.post("/api/auth/google", json={"id_token": "unverified-email"})
    assert response.status_code == 401
    assert response.json()["error"] == "email_unverified"


def test_google_login_rejects_expired_google_token(client):
    response = client.post("/api/auth/google", json={"id_token": "expired"})
    assert response.status_code == 401
    assert response.json()["error"] == "google_token_expired"


def test_google_login_requires_client_id(make_app):
    app = make_app(google_client_id="")
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        response = client.post("/api/auth/google", json={"id_token": "good-token"})
    assert response.status_code == 503
    assert response.json()["error"] == "google_not_configured"


def test_google_login_requires_allowed_emails(make_app):
    app = make_app(allowed_emails=())
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        response = client.post("/api/auth/google", json={"id_token": "good-token"})
    assert response.status_code == 503
    assert response.json()["error"] == "allowed_emails_not_configured"


def test_google_login_rejects_empty_token(client):
    response = client.post("/api/auth/google", json={"id_token": ""})
    assert response.status_code == 422


def test_tampered_session_token_is_rejected(client, session_headers):
    token = session_headers["Authorization"].split(" ", 1)[1]
    body, signature = token.split(".", 1)
    forged = body + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    response = client.get("/api/auth/session", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_session"


def test_expired_session_token_is_rejected():
    settings = Settings(
        google_client_id="x",
        allowed_emails=("me@example.com",),
        relay_shared_key="k" * 32,
        session_secret="s" * 32,
        data_file="/tmp/does-not-matter.json",
        session_ttl_seconds=-10,
    )
    issued = issue_session_token(settings, "me@example.com", "성현")
    import pytest

    with pytest.raises(Exception) as excinfo:
        verify_session_token(settings, issued["session_token"])
    assert getattr(excinfo.value, "code", "") == "session_expired"


def test_api_key_opens_agent_endpoints(client, api_headers):
    response = client.get("/api/muse-chat/pending", headers=api_headers)
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_missing_credentials_are_rejected(client):
    response = client.get("/api/muse-chat/pending")
    assert response.status_code == 401
    assert response.json()["error"] == "missing_credentials"
    assert response.headers.get("www-authenticate") == "Bearer"


def test_wrong_api_key_is_rejected(client):
    response = client.get("/api/muse-chat/pending", headers={"X-API-Key": "wrong-key"})
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_api_key"


def test_empty_shared_key_never_matches(make_app):
    app = make_app(relay_shared_key="")
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        response = client.get("/api/muse-chat/pending", headers={"X-API-Key": ""})
    assert response.status_code == 401


def test_session_page_requires_bearer_not_query_param(client, session_headers):
    token = session_headers["Authorization"].split(" ", 1)[1]
    response = client.get(f"/api/agent-chat/feed?token={token}")
    assert response.status_code == 401


def test_session_token_expiry_uses_settings_ttl():
    settings = Settings(
        google_client_id="x",
        allowed_emails=("me@example.com",),
        relay_shared_key="k" * 32,
        session_secret="s" * 32,
        data_file="/tmp/does-not-matter.json",
    )
    issued = issue_session_token(settings, "me@example.com", now=time.time())
    assert issued["expires_in"] == 24 * 60 * 60
    claims = verify_session_token(settings, issued["session_token"])
    assert claims["email"] == "me@example.com"
