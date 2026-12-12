"""자동 회의 — 4턴 완주, 중복 답변, 대기 턴 중복 방지, 턴 수 제한."""

from __future__ import annotations

import pytest

from app.store import ItemStore


def _send_meeting(client, headers, message="고양이 굿즈 라인업 기획", turns=4):
    response = client.post(
        "/api/muse-chat/send",
        json={"message": message, "meeting_turns": turns},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()["item"]


def _reply(client, headers, item, text):
    response = client.post("/api/muse-chat/reply", json={"id": item["id"], "reply": text}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_meeting_first_turn_is_muse_with_topic_header(client, api_headers):
    item = _send_meeting(client, api_headers)
    assert item["source"] == "agent-room"
    assert item["meeting_id"].startswith("mtg_")
    assert item["turn_index"] == 1
    assert item["max_turns"] == 4
    assert item["turns_left"] == 3
    assert item["message"] == "[자동 회의 1/4] 주제: 고양이 굿즈 라인업 기획"
    assert item["topic"] == "고양이 굿즈 라인업 기획"


def test_meeting_four_turns_run_to_completion(client, api_headers):
    turn1 = _send_meeting(client, api_headers)

    result1 = _reply(client, api_headers, turn1, "굿즈 3종 기획안을 만들었어요: 스티커, 키링, 에코백")
    turn2 = result1["next_turn"]
    assert turn2 is not None
    assert turn2["source"] == "pickle"
    assert turn2["turn_index"] == 2
    assert turn2["max_turns"] == 4
    assert turn2["turns_left"] == 2
    assert turn2["status"] == "pending"
    assert turn2["meeting_id"] == turn1["meeting_id"]
    assert turn2["message"].startswith("[자동 회의 2/4] 주제: 고양이 굿즈 라인업 기획")
    assert "[직전 답변 · 유즈]" in turn2["message"]
    assert "스티커, 키링, 에코백" in turn2["message"]

    result2 = _reply(client, api_headers, turn2, "키링은 제작 단가가 높아서 스티커·에코백부터 시작하는 게 좋겠어요")
    turn3 = result2["next_turn"]
    assert turn3["source"] == "agent-room"
    assert turn3["turn_index"] == 3
    assert turn3["turns_left"] == 1
    assert "[직전 답변 · 피클]" in turn3["message"]
    assert "제작 단가가 높아서" in turn3["message"]

    result3 = _reply(client, api_headers, turn3, "좋아요. 스티커·에코백 2종으로 확정하고 카피를 다듬을게요")
    turn4 = result3["next_turn"]
    assert turn4["source"] == "pickle"
    assert turn4["turn_index"] == 4
    assert turn4["turns_left"] == 0

    result4 = _reply(client, api_headers, turn4, "최종 정리: 스티커 1종, 에코백 1종. 발주는 다음 주.")
    assert result4["next_turn"] is None

    feed = client.get("/api/agent-chat/feed", headers=api_headers).json()
    meeting = [i for i in feed["items"] if i["meeting_id"] == turn1["meeting_id"]]
    assert len(meeting) == 4
    assert [i["turn_index"] for i in meeting] == [1, 2, 3, 4]
    assert [i["source"] for i in meeting] == ["agent-room", "pickle", "agent-room", "pickle"]
    assert all(i["status"] == "done" for i in meeting)
    assert [i["turns_left"] for i in meeting] == [3, 2, 1, 0]


def test_two_turn_meeting_stops_after_second(client, api_headers):
    turn1 = _send_meeting(client, api_headers, turns=2)
    assert turn1["turns_left"] == 1
    result1 = _reply(client, api_headers, turn1, "기획")
    turn2 = result1["next_turn"]
    assert turn2["turn_index"] == 2 and turn2["turns_left"] == 0
    result2 = _reply(client, api_headers, turn2, "마무리")
    assert result2["next_turn"] is None


@pytest.mark.parametrize("turns", [0, -1, 11, 99])
def test_out_of_range_meeting_turns_returns_422(client, api_headers, turns):
    response = client.post(
        "/api/muse-chat/send",
        json={"message": "회의", "meeting_turns": turns},
        headers=api_headers,
    )
    assert response.status_code == 422
    assert response.json()["ok"] is False


@pytest.mark.parametrize("turns", [1, 10])
def test_boundary_meeting_turns_accepted(client, api_headers, turns):
    response = client.post(
        "/api/muse-chat/send",
        json={"message": "회의", "meeting_turns": turns},
        headers=api_headers,
    )
    assert response.status_code == 200


def test_single_turn_request_is_plain_message(client, api_headers):
    response = client.post(
        "/api/muse-chat/send",
        json={"message": "한 번만 물어볼게요", "meeting_turns": 1},
        headers=api_headers,
    )
    item = response.json()["item"]
    assert item["meeting_id"] is None
    assert item["message"] == "한 번만 물어볼게요"


def test_duplicate_reply_does_not_create_another_turn(client, api_headers):
    turn1 = _send_meeting(client, api_headers)
    first = _reply(client, api_headers, turn1, "첫 답변")
    assert first["next_turn"]["turn_index"] == 2

    again = _reply(client, api_headers, turn1, "두 번째 답변")
    assert again["duplicate"] is True
    assert again["next_turn"] is None
    assert again["item"]["reply"] == "첫 답변"  # 첫 답변을 덮어쓰지 않는다

    feed = client.get("/api/agent-chat/feed", headers=api_headers).json()
    meeting = [i for i in feed["items"] if i["meeting_id"] == turn1["meeting_id"]]
    assert len(meeting) == 2


def test_no_new_turn_when_same_meeting_already_has_pending_turn(client, api_headers, app):
    turn1 = _send_meeting(client, api_headers)
    _reply(client, api_headers, turn1, "첫 답변")  # turn2 대기 생성

    store: ItemStore = app.state.store
    # 규칙 3만 따로 확인하기 위해 turn1 을 억지로 다시 pending 으로 되돌린다.
    with store.transaction() as items:
        for item in items:
            if item["id"] == turn1["id"]:
                item["status"] = "pending"
                item["reply"] = None

    conflict = _reply(client, api_headers, turn1, "다시 답변")
    assert conflict["duplicate"] is False
    assert conflict["next_turn"] is None

    feed = client.get("/api/agent-chat/feed", headers=api_headers).json()
    meeting = [i for i in feed["items"] if i["meeting_id"] == turn1["meeting_id"]]
    assert len(meeting) == 2  # turn1 + 이미 대기 중이던 turn2


def test_quote_is_truncated_for_next_turn(client, api_headers):
    turn1 = _send_meeting(client, api_headers, turns=2)
    long_reply = "가" * 3000
    turn2 = _reply(client, api_headers, turn1, long_reply)["next_turn"]
    assert turn2["message"].endswith("…")
    assert len(turn2["message"]) < 3000


def test_topic_is_first_line_and_truncated(client, api_headers):
    message = "첫 줄 주제\n둘째 줄은 세부 내용\n셋째 줄"
    item = _send_meeting(client, api_headers, message=message, turns=2)
    assert item["topic"] == "첫 줄 주제"
    assert item["message"].startswith("[자동 회의 1/2] 주제: 첫 줄 주제")

    long_topic = "주" * 400
    item2 = _send_meeting(client, api_headers, message=long_topic, turns=2)
    assert len(item2["topic"]) <= 200
    assert item2["topic"].endswith("…")
