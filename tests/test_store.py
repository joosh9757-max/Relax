"""저장소 — 원자적 쓰기, 100개 보존, 손상 파일 복구."""

from __future__ import annotations

import json

from app.store import ItemStore


def _item(idx: int, status: str = "done", acked: bool = True) -> dict:
    return {
        "id": f"id{idx:04d}",
        "message": f"메시지 {idx}",
        "source": "web",
        "status": status,
        "reply": "답" if status == "done" else None,
        "created_at": f"2026-12-12T00:{idx // 60:02d}:{idx % 60:02d}Z",
        "replied_at": "2026-12-12T01:00:00Z" if status == "done" else None,
        "acked": acked,
        "meeting_id": None,
        "topic": None,
        "turn_index": None,
        "max_turns": None,
        "turns_left": None,
    }


def test_write_then_read_roundtrip(tmp_path):
    store = ItemStore(tmp_path / "store.json")
    store.add(_item(1, status="pending", acked=False))
    items = ItemStore(tmp_path / "store.json").items()
    assert len(items) == 1
    assert items[0]["message"] == "메시지 1"


def test_missing_file_reads_as_empty(tmp_path):
    store = ItemStore(tmp_path / "nested" / "store.json")
    assert store.items() == []


def test_corrupt_file_is_quarantined(tmp_path):
    path = tmp_path / "store.json"
    path.write_text("{not json", encoding="utf-8")
    store = ItemStore(path)
    assert store.items() == []
    assert (tmp_path / "store.json.corrupt").exists()
    store.add(_item(1, status="pending", acked=False))
    assert len(store.items()) == 1


def test_trim_keeps_at_most_100_items(tmp_path):
    store = ItemStore(tmp_path / "store.json", max_items=100)
    for idx in range(140):
        store.add(_item(idx))
    assert len(store.items()) == 100


def test_trim_preserves_pending_and_unacked(tmp_path):
    store = ItemStore(tmp_path / "store.json", max_items=10)
    # 오래된 pending 1건과 확인 안 한 done 1건은 살아남아야 한다.
    store.add(_item(0, status="pending", acked=False))
    store.add(_item(1, status="done", acked=False))
    for idx in range(2, 30):
        store.add(_item(idx, status="done", acked=True))

    items = store.items()
    ids = {i["id"] for i in items}
    assert len(items) == 10
    assert "id0000" in ids
    assert "id0001" in ids
    assert "id0029" in ids  # 가장 최근 완료 건은 남는다
    assert "id0002" not in ids  # 오래된 완료·확인 건부터 버린다


def test_trim_never_drops_protected_even_over_limit(tmp_path):
    store = ItemStore(tmp_path / "store.json", max_items=3)
    for idx in range(5):
        store.add(_item(idx, status="pending", acked=False))
    assert len(store.items()) == 5


def test_transaction_rolls_back_when_body_raises(tmp_path):
    store = ItemStore(tmp_path / "store.json")
    store.add(_item(1, status="pending", acked=False))
    try:
        with store.transaction() as items:
            items.append(_item(2, status="pending", acked=False))
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert len(store.items()) == 1


def test_write_is_atomic_no_temp_files_left(tmp_path):
    store = ItemStore(tmp_path / "store.json")
    store.add(_item(1, status="pending", acked=False))
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".store-")]
    assert leftovers == []
    payload = json.loads((tmp_path / "store.json").read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["items"][0]["id"] == "id0001"


def test_get_and_counts(tmp_path):
    store = ItemStore(tmp_path / "store.json")
    store.add(_item(1, status="pending", acked=False))
    store.add(_item(2, status="done", acked=True))
    assert store.get("id0001")["status"] == "pending"
    assert store.get("nope") is None
    assert store.counts() == {"total": 2, "pending": 1, "done": 1, "unacked": 1}
