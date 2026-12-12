"""비서실 지시 중계 API — signal / send / pending / reply / ack / feed."""

from __future__ import annotations

import copy


def _send(client, headers, message="냉장고 청소 계획 짜줘", **extra):
    payload = {"message": message, **extra}
    response = client.post("/api/muse-chat/send", json=payload, headers=headers)
    return response


def test_send_creates_pending_item_with_full_field_set(client, api_headers):
    response = _send(client, api_headers, source="agent-room")
    assert response.status_code == 200, response.text
    item = response.json()["item"]
    assert item["status"] == "pending"
    assert item["source"] == "agent-room"
    assert item["message"] == "냉장고 청소 계획 짜줘"
    assert item["reply"] is None
    assert item["replied_at"] is None
    assert item["acked"] is False
    assert item["meeting_id"] is None
    assert item["turn_index"] is None
    assert item["max_turns"] is None
    assert item["turns_left"] is None
    assert len(item["id"]) == 12
    assert item["created_at"].endswith("Z")


def test_send_defaults_to_web_source(client, api_headers):
    response = _send(client, api_headers)
    assert response.json()["item"]["source"] == "web"


def test_send_rejects_unknown_source(client, api_headers):
    response = _send(client, api_headers, source="telegram")
    assert response.status_code == 422


def test_send_rejects_empty_message(client, api_headers):
    response = _send(client, api_headers, message="   ")
    assert response.status_code in (422,)
    assert response.json()["ok"] is False


def test_send_requires_auth(client):
    response = client.post("/api/muse-chat/send", json={"message": "hi"})
    assert response.status_code == 401


def test_signal_is_quiet_before_anything_is_sent(client, api_headers):
    response = client.get("/api/muse-chat/signal", headers=api_headers)
    body = response.json()
    assert body["has_pending"] is False
    assert body["pending"] == 0
    assert body["done"] == 0
    assert body["total"] == 0
    assert body["pending_by_source"] == {"web": 0, "agent-room": 0, "pickle": 0}


def test_signal_counts_pending_and_done(client, api_headers):
    first = _send(client, api_headers).json()["item"]
    _send(client, api_headers, source="pickle")
    client.post("/api/muse-chat/reply", json={"id": first["id"], "reply": "계획 초안입니다"}, headers=api_headers)

    body = client.get("/api/muse-chat/signal", headers=api_headers).json()
    assert body["has_pending"] is True
    assert body["pending"] == 1
    assert body["done"] == 1
    assert body["total"] == 2
    assert body["unacked"] == 2
    assert body["pending_by_source"]["pickle"] == 1


def test_pending_only_returns_pending_sorted(client, api_headers):
    ids = [ _send(client, api_headers, message=f"지시 {n}").json()["item"]["id"] for n in range(3) ]
    client.post("/api/muse-chat/reply", json={"id": ids[1], "reply": "완료"}, headers=api_headers)

    body = client.get("/api/muse-chat/pending", headers=api_headers).json()
    returned = [item["id"] for item in body["items"]]
    assert returned == [ids[0], ids[2]]
    assert all(item["status"] == "pending" for item in body["items"])


def test_pending_filters_by_source_and_excludes(client, api_headers):
    _send(client, api_headers, source="web")
    _send(client, api_headers, source="pickle")
    _send(client, api_headers, source="agent-room")

    only_pickle = client.get("/api/muse-chat/pending?source=pickle", headers=api_headers).json()
    assert [i["source"] for i in only_pickle["items"]] == ["pickle"]

    for_muse = client.get("/api/muse-chat/pending?exclude_source=pickle", headers=api_headers).json()
    assert {i["source"] for i in for_muse["items"]} == {"web", "agent-room"}

    both = client.get("/api/muse-chat/pending?source=web,agent-room", headers=api_headers).json()
    assert both["count"] == 2


def test_pending_respects_limit(client, api_headers):
    for n in range(5):
        _send(client, api_headers, message=f"지시 {n}")
    body = client.get("/api/muse-chat/pending?limit=2", headers=api_headers).json()
    assert body["count"] == 2


def test_reply_marks_item_done(client, api_headers):
    item = _send(client, api_headers).json()["item"]
    response = client.post(
        "/api/muse-chat/reply",
        json={"id": item["id"], "reply": "초안을 정리했어요"},
        headers=api_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["duplicate"] is False
    assert body["item"]["status"] == "done"
    assert body["item"]["reply"] == "초안을 정리했어요"
    assert body["item"]["replied_at"].endswith("Z")
    assert body["next_turn"] is None


def test_reply_unknown_id_returns_404(client, api_headers):
    response = client.post("/api/muse-chat/reply", json={"id": "doesnotexist", "reply": "x"}, headers=api_headers)
    assert response.status_code == 404
    assert response.json()["error"] == "item_not_found"


def test_reply_rejects_empty_text(client, api_headers):
    item = _send(client, api_headers).json()["item"]
    response = client.post("/api/muse-chat/reply", json={"id": item["id"], "reply": "   "}, headers=api_headers)
    assert response.status_code == 422


def test_ack_marks_listed_items(client, api_headers, session_headers):
    first = _send(client, api_headers).json()["item"]
    second = _send(client, api_headers).json()["item"]
    client.post("/api/muse-chat/reply", json={"id": first["id"], "reply": "a"}, headers=api_headers)
    client.post("/api/muse-chat/reply", json={"id": second["id"], "reply": "b"}, headers=api_headers)

    response = client.post(
        "/api/muse-chat/replies/ack",
        json={"ids": [first["id"]]},
        headers=session_headers,
    )
    body = response.json()
    assert response.status_code == 200
    assert body["acked"] == [first["id"]]

    feed = client.get("/api/agent-chat/feed", headers=session_headers).json()
    acked = {i["id"]: i["acked"] for i in feed["items"]}
    assert acked[first["id"]] is True
    assert acked[second["id"]] is False


def test_ack_all_done(client, api_headers):
    item = _send(client, api_headers).json()["item"]
    client.post("/api/muse-chat/reply", json={"id": item["id"], "reply": "완료"}, headers=api_headers)
    body = client.post("/api/muse-chat/replies/ack", json={"all_done": True}, headers=api_headers).json()
    assert body["count"] == 1
    # 두 번째 호출은 확인할 것이 없다
    again = client.post("/api/muse-chat/replies/ack", json={"all_done": True}, headers=api_headers).json()
    assert again["count"] == 0


def test_ack_requires_ids_or_all_done(client, api_headers):
    response = client.post("/api/muse-chat/replies/ack", json={"ids": []}, headers=api_headers)
    assert response.status_code == 422


def test_feed_lists_waiting_and_done_sorted(client, api_headers, session_headers):
    first = _send(client, api_headers, message="첫 번째").json()["item"]
    second = _send(client, api_headers, message="두 번째").json()["item"]
    client.post("/api/muse-chat/reply", json={"id": first["id"], "reply": "답1"}, headers=api_headers)

    body = client.get("/api/agent-chat/feed", headers=session_headers).json()
    assert body["read_only"] is True
    assert [i["id"] for i in body["items"]] == [first["id"], second["id"]]
    assert [i["id"] for i in body["waiting"]] == [second["id"]]
    assert [i["id"] for i in body["done"]] == [first["id"]]
    assert body["counts"] == {"total": 2, "pending": 1, "done": 1, "unacked": 2}


def test_feed_respects_limit_keeping_newest(client, api_headers):
    for n in range(4):
        _send(client, api_headers, message=f"지시 {n}")
    body = client.get("/api/agent-chat/feed?limit=2", headers=api_headers).json()
    assert len(body["items"]) == 2
    assert body["items"][-1]["message"] == "지시 3"


def test_items_persist_across_app_restart(make_app, tmp_path):
    data_file = tmp_path / "persist.json"
    app = make_app(data_file=data_file)
    from fastapi.testclient import TestClient

    with TestClient(app) as client:
        item = client.post(
            "/api/muse-chat/send",
            json={"message": "저장 확인", "source": "web"},
            headers={"X-API-Key": "test-shared-key-0123456789abcdef0123456789"},
        ).json()["item"]

    app2 = make_app(data_file=data_file)
    with TestClient(app2) as client2:
        feed = client2.get(
            "/api/agent-chat/feed",
            headers={"X-API-Key": "test-shared-key-0123456789abcdef0123456789"},
        ).json()
    assert [i["id"] for i in feed["items"]] == [item["id"]]


def test_payload_is_not_mutated_by_client_side_fields(client, api_headers):
    item = _send(client, api_headers, target="pickle").json()["item"]
    snapshot = copy.deepcopy(item)
    client.get("/api/muse-chat/pending", headers=api_headers)
    again = client.get("/api/agent-chat/feed", headers=api_headers).json()["items"][0]
    assert again == snapshot
