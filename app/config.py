"""릴레이 서버 설정.

키·이메일·클라이언트 ID 같은 값은 오직 환경변수로만 받는다.
코드나 저장소에는 실제 값을 남기지 않는다(테스트는 더미 값을 주입한다).
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_DATA_FILE = "/tmp/ai-office-relay/store.json"
DEFAULT_SESSION_TTL = 24 * 60 * 60  # 24시간
DEFAULT_RATE_LIMIT = 120  # 분당 요청 수
DEFAULT_MAX_ITEMS = 100


def load_dotenv(path: str | os.PathLike[str] = ".env") -> None:
    """의존성 없이 .env 파일을 읽어 환경변수로 채운다(이미 있는 값은 유지)."""
    file = Path(path)
    if not file.is_file():
        return
    for raw in file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(part.strip() for part in value.split(",") if part.strip())


def as_int(value: str | None, default: int) -> int:
    if value is None or not str(value).strip():
        return default
    try:
        return int(str(value).strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """한 번 만들어지면 바뀌지 않는 설정 묶음."""

    google_client_id: str = ""
    allowed_emails: tuple[str, ...] = ()
    relay_shared_key: str = ""
    session_secret: str = ""
    data_file: str = DEFAULT_DATA_FILE
    session_ttl_seconds: int = DEFAULT_SESSION_TTL
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT
    max_items: int = DEFAULT_MAX_ITEMS
    allowed_origins: tuple[str, ...] = field(default_factory=lambda: ("*",))

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        shared = (env.get("RELAY_SHARED_KEY") or "").strip()
        # SESSION_SECRET 이 없으면 공유키에서 파생하고, 둘 다 없으면 임시 키를 만든다.
        # (임시 키는 프로세스가 재시작되면 세션이 무효가 된다 — 운영에서는 반드시 설정)
        secret = (env.get("SESSION_SECRET") or "").strip() or shared or secrets.token_urlsafe(32)
        origins = split_csv(env.get("ALLOWED_ORIGINS")) or ("*",)
        return cls(
            google_client_id=(env.get("GOOGLE_CLIENT_ID") or "").strip(),
            allowed_emails=tuple(e.lower() for e in split_csv(env.get("ALLOWED_EMAILS"))),
            relay_shared_key=shared,
            session_secret=secret,
            data_file=(env.get("RELAY_DATA_FILE") or "").strip() or DEFAULT_DATA_FILE,
            session_ttl_seconds=as_int(env.get("SESSION_TTL_SECONDS"), DEFAULT_SESSION_TTL),
            rate_limit_per_minute=as_int(env.get("RATE_LIMIT_PER_MINUTE"), DEFAULT_RATE_LIMIT),
            max_items=as_int(env.get("MAX_ITEMS"), DEFAULT_MAX_ITEMS),
            allowed_origins=origins,
        )
