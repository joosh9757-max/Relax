"""자동 회의 — 턴을 넘기고 다음 발화자를 정하는 규칙만 모아 둔 모듈.

규칙(2중 안전장치 포함):
1) 턴 수는 1~10 으로 제한한다(요청 스키마에서 422).
2) 같은 항목에 `/reply` 를 다시 보내도 다음 턴을 만들지 않는다.
3) 같은 meeting_id 에 대기 중인 턴이 이미 있으면 새 턴을 만들지 않는다.
"""

from __future__ import annotations

import uuid

MEETING_MIN_TURNS = 1
MEETING_MAX_TURNS = 10
QUOTE_LIMIT = 2000
TOPIC_LIMIT = 200

SOURCE_MUSE = "agent-room"
SOURCE_PICKLE = "pickle"
SOURCE_WEB = "web"


def new_item_id() -> str:
    return uuid.uuid4().hex[:12]


def new_meeting_id() -> str:
    return "mtg_" + uuid.uuid4().hex[:10]


def topic_of(message: str) -> str:
    """회의 주제 — 첫 줄을 200자까지만 쓴다(이후 턴 머리말에 반복된다)."""
    first_line = next((line.strip() for line in message.splitlines() if line.strip()), "")
    text = first_line or message.strip()
    if len(text) > TOPIC_LIMIT:
        text = text[: TOPIC_LIMIT - 1].rstrip() + "…"
    return text


def meeting_header(turn_index: int, max_turns: int, topic: str) -> str:
    return f"[자동 회의 {turn_index}/{max_turns}] 주제: {topic}"


def speaker_label(source: str | None) -> str:
    if source == SOURCE_PICKLE:
        return "피클"
    if source in (SOURCE_MUSE, SOURCE_WEB):
        return "유즈"
    return "상대"


def next_source(current_source: str | None) -> str:
    """웹·에이전트룸 다음은 피클, 피클 다음은 에이전트룸(유즈)."""
    return SOURCE_PICKLE if current_source in (SOURCE_WEB, SOURCE_MUSE) else SOURCE_MUSE


def _quote(reply: str) -> str:
    text = (reply or "").strip()
    if len(text) > QUOTE_LIMIT:
        text = text[: QUOTE_LIMIT - 1].rstrip() + "…"
    return text


def build_next_turn(item: dict, items: list[dict], now_iso: str) -> dict | None:
    """방금 답변이 끝난 항목 다음에 이어질 턴을 만든다. 끝났으면 None."""
    meeting_id = item.get("meeting_id")
    if not meeting_id:
        return None
    if item.get("status") != "done" or not item.get("reply"):
        return None

    turn_index = int(item.get("turn_index") or 1)
    max_turns = int(item.get("max_turns") or 1)
    turns_left = item.get("turns_left")
    if turns_left is None:
        turns_left = max_turns - turn_index

    # 규칙 1: 마지막 턴이면 멈춘다.
    if int(turns_left) <= 0 or turn_index >= max_turns:
        return None

    # 규칙 3: 같은 회의에 대기 중인 턴이 있으면 겹쳐 만들지 않는다.
    if any(i.get("meeting_id") == meeting_id and i.get("status") == "pending" for i in items):
        return None

    next_index = turn_index + 1
    topic = item.get("topic") or topic_of(str(item.get("message") or ""))
    source = next_source(item.get("source"))
    message = (
        f"{meeting_header(next_index, max_turns, topic)}\n\n"
        f"[직전 답변 · {speaker_label(item.get('source'))}]\n{_quote(str(item.get('reply')))}"
    )
    return {
        "id": new_item_id(),
        "message": message,
        "source": source,
        "status": "pending",
        "reply": None,
        "created_at": now_iso,
        "replied_at": None,
        "acked": False,
        "meeting_id": meeting_id,
        "topic": topic,
        "turn_index": next_index,
        "max_turns": max_turns,
        "turns_left": max_turns - next_index,
    }
