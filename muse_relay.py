#!/usr/bin/env python3
"""muse_relay.py — 유즈(메타 뮤즈)·피클이 쓰는 릴레이 도우미.

키는 코드에 넣지 않는다. 아래 두 환경변수만 읽는다.
    RELAY_BASE_URL   예) https://ai-office-relay.onrender.com
    RELAY_SHARED_KEY X-API-Key 로 보낼 공유키

사용 예)
    python muse_relay.py signal
    python muse_relay.py pending --exclude-source pickle
    python muse_relay.py reply --id 3f2a... --text "답변 내용"
    echo "답변 내용" | python muse_relay.py reply --id 3f2a...
    python muse_relay.py feed --limit 30 --json
    python muse_relay.py send --message "고양이 굿즈 라인업 기획" --meeting-turns 4
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 20.0


def _base_url() -> str:
    value = (os.environ.get("RELAY_BASE_URL") or "").strip().rstrip("/")
    if not value:
        sys.exit("RELAY_BASE_URL 환경변수가 필요합니다. 예) https://ai-office-relay.onrender.com")
    if not value.startswith(("http://", "https://")):
        sys.exit("RELAY_BASE_URL 은 http(s):// 로 시작해야 합니다.")
    return value


def _shared_key() -> str:
    value = (os.environ.get("RELAY_SHARED_KEY") or "").strip()
    if not value:
        sys.exit("RELAY_SHARED_KEY 환경변수가 필요합니다( 채팅·코드에 적지 말고 환경변수로만 ).")
    return value


def call(method: str, path: str, payload: dict | None = None, params: dict | None = None) -> tuple[int, dict]:
    url = _base_url() + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "X-API-Key": _shared_key(),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "muse-relay/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read().decode("utf-8") or "{}"
            return response.status, json.loads(body)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"detail": raw}
        return exc.code, parsed
    except urllib.error.URLError as exc:
        sys.exit(f"릴레이에 연결하지 못했습니다: {exc.reason}")


# --------------------------------------------------------------------------- #
# 명령
# --------------------------------------------------------------------------- #


def cmd_signal(args: argparse.Namespace) -> int:
    status, data = call("GET", "/api/muse-chat/signal")
    if status != 200:
        print(json.dumps(data, ensure_ascii=False))
        return 1
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    state = "대기 있음" if data.get("has_pending") else "대기 없음"
    by_source = data.get("pending_by_source") or {}
    print(
        f"{state} · 대기 {data.get('pending', 0)} · 완료 {data.get('done', 0)}"
        f" · 미확인 {data.get('unacked', 0)}"
    )
    print(
        "  소스별 대기: "
        + ", ".join(f"{k}={v}" for k, v in by_source.items())
    )
    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    status, data = call(
        "GET",
        "/api/muse-chat/pending",
        params={"source": args.source, "exclude_source": args.exclude_source, "limit": args.limit},
    )
    if status != 200:
        print(json.dumps(data, ensure_ascii=False))
        return 1
    items = data.get("items") or []
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("대기 중인 항목이 없습니다.")
        return 0
    for item in items:
        print(f"[{item.get('id')}] source={item.get('source')} at={item.get('created_at')}")
        if item.get("meeting_id"):
            print(f"  회의 {item.get('turn_index')}/{item.get('max_turns')} · 남은 턴 {item.get('turns_left')}")
        for line in str(item.get("message", "")).splitlines():
            print(f"  {line}")
        print()
    print(f"총 {len(items)}건")
    return 0


def _read_reply_text(args: argparse.Namespace) -> str:
    if args.text_file:
        with open(args.text_file, encoding="utf-8") as handle:
            return handle.read()
    if args.text:
        return args.text
    if not sys.stdin.isatty():
        return sys.stdin.read()
    sys.exit("답변 내용이 없습니다. --text, --text-file 또는 표준입력으로 전달해 주세요.")


def cmd_reply(args: argparse.Namespace) -> int:
    text = _read_reply_text(args)
    if not text.strip():
        sys.exit("답변 내용이 비어 있습니다.")
    status, data = call("POST", "/api/muse-chat/reply", {"id": args.id, "reply": text})
    if status != 200:
        print(json.dumps(data, ensure_ascii=False))
        return 1
    if data.get("duplicate"):
        print("이미 답변한 항목입니다. 다음 턴은 만들지 않았어요.")
    else:
        print("답변을 등록했습니다.")
    nxt = data.get("next_turn")
    if nxt:
        print(
            f"다음 턴 생성: {nxt.get('turn_index')}/{nxt.get('max_turns')}"
            f" → {nxt.get('source')} (남은 턴 {nxt.get('turns_left')})"
        )
    else:
        print("이 회의에서 이어질 턴은 없습니다.")
    return 0


def cmd_feed(args: argparse.Namespace) -> int:
    status, data = call("GET", "/api/agent-chat/feed", params={"limit": args.limit})
    if status != 200:
        print(json.dumps(data, ensure_ascii=False))
        return 1
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    for item in data.get("items") or []:
        reply = (item.get("reply") or "").replace("\n", " ")[:80]
        headline = str(item.get("message", "")).splitlines()[0][:60] if item.get("message") else ""
        print(f"[{item.get('created_at')}] {item.get('source'):<10} {item.get('status'):<7} {headline}")
        if reply:
            print(f"    ↳ {reply}")
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    payload = {
        "message": args.message,
        "source": args.source,
        "meeting_turns": args.meeting_turns,
    }
    status, data = call("POST", "/api/muse-chat/send", payload)
    if status != 200:
        print(json.dumps(data, ensure_ascii=False))
        return 1
    item = data.get("item") or {}
    print(f"보냈습니다: id={item.get('id')} source={item.get('source')} meeting={item.get('meeting_id')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI 비서실 릴레이 도우미(환경변수 RELAY_BASE_URL, RELAY_SHARED_KEY 사용)")
    parser.add_argument("--json", action="store_true", help="JSON 원문으로 출력")
    sub = parser.add_subparsers(dest="command", required=True)

    p_signal = sub.add_parser("signal", help="대기 신호만 가볍게 확인")
    p_signal.add_argument("--json", action="store_true")
    p_signal.set_defaults(func=cmd_signal)

    p_pending = sub.add_parser("pending", help="대기 항목 가져오기")
    p_pending.add_argument("--source", help="web,agent-room,pickle (쉼표 구분)")
    p_pending.add_argument("--exclude-source", dest="exclude_source", help="제외할 source(쉼표 구분)")
    p_pending.add_argument("--limit", type=int, default=20)
    p_pending.add_argument("--json", action="store_true")
    p_pending.set_defaults(func=cmd_pending)

    p_reply = sub.add_parser("reply", help="항목에 답변 달기")
    p_reply.add_argument("--id", required=True)
    p_reply.add_argument("--text")
    p_reply.add_argument("--text-file", dest="text_file")
    p_reply.set_defaults(func=cmd_reply)

    p_feed = sub.add_parser("feed", help="에이전트 채팅 피드(읽기 전용)")
    p_feed.add_argument("--limit", type=int, default=30)
    p_feed.add_argument("--json", action="store_true")
    p_feed.set_defaults(func=cmd_feed)

    p_send = sub.add_parser("send", help="지시 보내기(1회 질문 또는 자동 회의)")
    p_send.add_argument("--message", required=True)
    p_send.add_argument("--source", default="agent-room", choices=["web", "agent-room", "pickle"])
    p_send.add_argument("--meeting-turns", dest="meeting_turns", type=int, default=1, choices=range(1, 11))
    p_send.set_defaults(func=cmd_send)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
