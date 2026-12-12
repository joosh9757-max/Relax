"""시간 도우미 — 저장소에는 항상 UTC ISO 8601 문자열로 남긴다."""

from __future__ import annotations

import time
from datetime import datetime, timezone


def iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc_now_iso() -> str:
    return iso_from_ts(time.time())


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def created_key(item: dict) -> str:
    """정렬용 키 — ISO 문자열은 사전순 정렬이 곧 시간순이다."""
    return str(item.get("created_at") or "")
