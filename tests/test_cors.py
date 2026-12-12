"""CORS — GitHub Pages 주소에서 브라우저가 실제로 호출할 수 있는지."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_preflight_allows_authorization_header(client):
    response = client.options(
        "/api/muse-chat/send",
        headers={
            "Origin": "https://joosh9757-max.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "authorization" in allowed
    assert "content-type" in allowed


def test_simple_request_carries_cors_header(client):
    response = client.get(
        "/healthz",
        headers={"Origin": "https://joosh9757-max.github.io"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"


def test_restricted_origin_is_echoed_only_for_allowed_site(make_app):
    app = make_app(allowed_origins=("https://joosh9757-max.github.io",))
    with TestClient(app) as client:
        allowed = client.get("/healthz", headers={"Origin": "https://joosh9757-max.github.io"})
        blocked = client.get("/healthz", headers={"Origin": "https://evil.example"})
    assert allowed.headers["access-control-allow-origin"] == "https://joosh9757-max.github.io"
    assert "access-control-allow-origin" not in blocked.headers
