"""/tmp JSON 저장소 — 원자적 쓰기, 최대 100개 보존.

파일 하나에 items 배열을 두고, 읽기-수정-쓰기를 한 잠금 안에서 처리한다.
쓰기는 임시 파일에 쓴 뒤 os.replace 로 교체하므로 반쯤 쓰인 파일이 남지 않는다.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .timeutil import created_key, iso_from_ts

STORE_VERSION = 1


def is_protected(item: dict) -> bool:
    """정리(트림)에서 살려 둘 항목 — 아직 대기 중이거나 확인하지 않은 것."""
    return item.get("status") == "pending" or not item.get("acked", False)


class ItemStore:
    def __init__(self, path: str | os.PathLike[str], max_items: int = 100) -> None:
        self.path = Path(path)
        self.max_items = int(max_items)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    # -- 내부 -------------------------------------------------------------- #
    def _read(self) -> list[dict]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError:
            return []
        if not raw.strip():
            return []
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # 파일이 깨졌으면 옆에 백업해 두고 빈 목록에서 다시 시작한다.
            try:
                os.replace(self.path, self.path.with_suffix(self.path.suffix + ".corrupt"))
            except OSError:
                pass
            return []
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []
        return [i for i in items if isinstance(i, dict) and i.get("id")]

    def _write(self, items: list[dict]) -> None:
        payload = json.dumps(
            {"version": STORE_VERSION, "saved_at": iso_from_ts(time.time()), "items": items},
            ensure_ascii=False,
        )
        fd, tmp_path = tempfile.mkstemp(prefix=".store-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _trim(self, items: list[dict]) -> list[dict]:
        if self.max_items <= 0 or len(items) <= self.max_items:
            return items
        protected = [i for i in items if is_protected(i)]
        if len(protected) >= self.max_items:
            return sorted(protected, key=created_key)
        rest = [i for i in items if not is_protected(i)]
        rest.sort(key=created_key, reverse=True)
        keep = protected + rest[: self.max_items - len(protected)]
        keep_ids = {i["id"] for i in keep}
        return [i for i in items if i["id"] in keep_ids]

    # -- 공개 API ---------------------------------------------------------- #
    def items(self) -> list[dict]:
        with self._lock:
            return self._read()

    def get(self, item_id: str) -> dict | None:
        with self._lock:
            return next((i for i in self._read() if i.get("id") == item_id), None)

    def add(self, item: dict) -> dict:
        with self.transaction() as items:
            items.append(item)
        return item

    @contextmanager
    def transaction(self) -> Iterator[list[dict]]:
        """잠금 안에서 읽고, 블록이 끝나면 정리 후 원자적으로 쓴다."""
        with self._lock:
            items = self._read()
            yield items
            self._write(self._trim(items))

    def counts(self) -> dict[str, int]:
        items = self.items()
        pending = sum(1 for i in items if i.get("status") == "pending")
        done = sum(1 for i in items if i.get("status") == "done")
        return {
            "total": len(items),
            "pending": pending,
            "done": done,
            "unacked": sum(1 for i in items if not i.get("acked", False)),
        }
