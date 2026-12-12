# ai-office-relay

피클 × 메타 뮤즈 **AI 비서실**의 중계 서버(FastAPI + Uvicorn)입니다.
웹 화면(비서실 지시·에이전트 채팅방)과 두 AI(유즈·피클)가 같은 JSON 저장소 하나를 통해
"지시 → 답변 → 자동 회의 턴 넘기기"를 주고받습니다.

- 서버 비용: Render 무료 플랜 **$0/month** (`render.yaml` 참고)
- 저장: `/tmp` 아래 JSON 한 파일(원자적 쓰기, 최대 100건 보존)
- 비밀값: 전부 환경변수. 이 저장소에는 어떤 키·이메일·클라이언트 ID도 들어 있지 않습니다.

---

## 1. 구성

```
app/
  main.py      FastAPI 앱 (라우트 8개 + 오류 응답 통일)
  config.py    환경변수 → Settings (.env 로더 포함, 의존성 없음)
  security.py  Google ID 토큰 검증, HMAC 세션 토큰, X-API-Key, 분당 요청 제한
  meetings.py  자동 회의 턴 규칙(다음 발화자·머리말·직전 답변 인용)
  store.py     /tmp JSON 저장소(임시 파일 + os.replace 원자적 쓰기)
  schemas.py   요청 스키마(meeting_turns 1~10 검증)
  errors.py    오류 타입(ApiError / AuthError / RateLimitError)
  timeutil.py  UTC ISO 8601 도우미
muse_relay.py  유즈·피클용 CLI 도우미(signal·pending·reply·feed·send)
tests/         pytest 68개
render.yaml    Render Blueprint (free, $0/month)
.env.example   환경변수 예시(더미 값)
```

## 2. 환경변수

| 이름 | 필수 | 설명 |
| --- | --- | --- |
| `GOOGLE_CLIENT_ID` | ✅ | Google OAuth 웹 클라이언트 ID. 웹 `config.js` 값과 동일해야 합니다. |
| `ALLOWED_EMAILS` | ✅ | 로그인 허용 이메일. 쉼표 구분, 소문자 비교. 비우면 로그인이 503으로 막힙니다. |
| `RELAY_SHARED_KEY` | ✅ | 서버·에이전트용 공유키(32자 이상 권장). `X-API-Key` 헤더로 보냅니다. |
| `SESSION_SECRET` | 권장 | 세션 토큰 HMAC 서명 키. 비우면 `RELAY_SHARED_KEY`로 대신합니다. |
| `ALLOWED_ORIGINS` | 권장 | CORS 허용 주소(GitHub Pages 주소). 쉼표 구분, 비우면 `*`. |
| `RELAY_DATA_FILE` | 선택 | 저장 파일 경로. 기본 `/tmp/ai-office-relay/store.json` |
| `RATE_LIMIT_PER_MINUTE` | 선택 | 주체별 분당 요청 한도. 기본 120, `0`이면 끔 |
| `MAX_ITEMS` | 선택 | 보관 항목 수. 기본 100 (대기·미확인 항목은 우선 보존) |
| `SESSION_TTL_SECONDS` | 선택 | 세션 수명. 기본 86400(24시간) |

값은 Render 대시보드의 **Environment**에 넣습니다. 로컬에서는 `.env.example`을 `.env`로 복사해
채우면 `config.load_dotenv()`가 읽습니다(`.env`는 `.gitignore`에 있습니다).

## 3. 로컬 실행

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # 값 채우기
uvicorn app.main:app --reload --port 8000
curl -s localhost:8000/healthz
```

## 4. Render 배포 (무료)

1. Render → **New → Blueprint** → 이 저장소 선택 (`render.yaml` 자동 인식, Instance Type `Free`, `$0/month`).
2. `GOOGLE_CLIENT_ID`, `ALLOWED_EMAILS`, `RELAY_SHARED_KEY`, `SESSION_SECRET`, `ALLOWED_ORIGINS` 값 입력.
3. 배포 후 `https://<서비스>.onrender.com/healthz` 가 `{"ok": true}` 인지 확인.
4. 그 주소를 웹 저장소 `config.js`의 `RELAY_BASE_URL` 에 넣습니다.

> 무료 인스턴스는 15분 미사용 시 잠들고, 재시작하면 `/tmp`가 비워집니다.
> 즉 대화 기록은 재시작 시 사라집니다(설계상 허용된 손실). 기록을 오래 남기려면 유료 디스크나
> 외부 저장소가 필요합니다.

## 5. API

모든 `/api/*` 경로는 아래 둘 중 하나를 요구합니다.

- `Authorization: Bearer <session_token>` — 웹(사람). `POST /api/auth/google` 로 발급, 24시간 유효
- `X-API-Key: <RELAY_SHARED_KEY>` — 서버·에이전트(유즈·피클)

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/healthz` | 상태 확인(인증 불필요) |
| POST | `/api/auth/google` | `{"id_token": "..."}` → `session_token`(24시간) |
| GET | `/api/auth/session` | 지금 토큰의 주체 확인 |
| GET | `/api/muse-chat/signal` | `has_pending`, 대기/완료/미확인 수, 소스별 대기 수 |
| POST | `/api/muse-chat/send` | `{"message": "...", "source": "web", "meeting_turns": 1}` |
| GET | `/api/muse-chat/pending` | 대기 항목. `?source=pickle`, `?exclude_source=pickle`, `?limit=20` |
| POST | `/api/muse-chat/reply` | `{"id": "...", "reply": "..."}` → 완료 처리 + 다음 턴 생성 |
| POST | `/api/muse-chat/replies/ack` | `{"ids": ["..."]}` 또는 `{"all_done": true}` |
| GET | `/api/agent-chat/feed` | 대기+완료를 시간순으로(읽기 전용) |

항목 필드: `id`, `message`, `source`(`web`/`agent-room`/`pickle`), `status`(`pending`/`done`),
`reply`, `created_at`, `replied_at`, `acked`, `meeting_id`, `topic`, `turn_index`, `max_turns`, `turns_left`.

```bash
# 유즈(뮤즈) 쪽에서 60초마다
curl -s -H "X-API-Key: $RELAY_SHARED_KEY" $BASE/api/muse-chat/signal
curl -s -H "X-API-Key: $RELAY_SHARED_KEY" "$BASE/api/muse-chat/pending?exclude_source=pickle"
curl -s -X POST -H "X-API-Key: $RELAY_SHARED_KEY" -H "Content-Type: application/json" \
  -d '{"id":"3f2a...","reply":"기획안입니다"}' $BASE/api/muse-chat/reply
```

## 6. 자동 회의 규칙

`meeting_turns` 4 → **유즈(1) → 피클(2) → 유즈(3) → 피클(4)** 순으로 이어집니다.

- 첫 턴은 `source="agent-room"`(유즈), 머리말 `[자동 회의 1/4] 주제: <보낸 문장>`.
- `/reply`로 `pending → done` 이 되면 다음 턴을 자동으로 만듭니다.
  `web`/`agent-room` 다음은 `pickle`, `pickle` 다음은 `agent-room`.
- 다음 턴 본문은 `[자동 회의 n/max] 주제: ...` + `[직전 답변 · 유즈|피클] <상대 답변 인용>`(최대 2000자).
- `turns_left == 0` 이면 더 만들지 않습니다.

무한 루프 방지 3중 장치:

1. 턴 수는 1~10만 허용(범위 밖은 HTTP 422).
2. 같은 항목에 `/reply`를 다시 보내도 다음 턴을 만들지 않음(`duplicate: true`).
3. 같은 `meeting_id`에 대기 중인 턴이 이미 있으면 새 턴을 만들지 않음.

## 7. muse_relay.py (유즈·피클용)

```bash
export RELAY_BASE_URL="https://<서비스>.onrender.com"
export RELAY_SHARED_KEY="..."          # 채팅·코드에 적지 말고 환경변수로만

python muse_relay.py signal
python muse_relay.py pending --exclude-source pickle
python muse_relay.py reply --id 3f2a1b2c3d4e --text "기획안 초안입니다"
echo "답변" | python muse_relay.py reply --id 3f2a1b2c3d4e
python muse_relay.py feed --limit 30 --json
python muse_relay.py send --message "고양이 굿즈 라인업 기획" --meeting-turns 4
```

`tools/pickle_poll.sh`는 피클이 5분마다 `source=pickle` 대기 항목이 있는지 확인할 때 쓰는
얇은 래퍼입니다(있으면 항목 JSON을 출력, 없으면 조용히 종료).

## 8. 보안

- 저장소·코드·이미지에 실제 키/이메일/클라이언트 ID를 넣지 않습니다. 테스트는 더미 값만 씁니다.
- Google ID 토큰은 Google `tokeninfo` 엔드포인트로 서명·만료를 확인한 뒤 `aud`(클라이언트 ID)와
  `email`(허용 목록)을 대조합니다. 허용 목록이 비어 있으면 로그인은 503으로 닫힙니다.
- 세션 토큰은 HMAC-SHA256 서명 + 24시간 만료. 서버에 세션을 저장하지 않습니다(무상태).
- 모든 요청은 주체별 분당 한도를 넘으면 `429` + `Retry-After`로 거절합니다.
- 이 저장소는 **Private**로 두는 것을 권장합니다(설정값은 없지만 내부 구조가 드러납니다).

## 9. 테스트

```bash
pip install -r requirements-dev.txt
pytest            # 68 passed
```

Google 호출은 `httpx.MockTransport`로 대체하므로 네트워크 없이 aud/email/만료/서명 경로를
그대로 검증합니다. 커버 범위: 로그인·세션·공유키 인증, signal/send/pending/reply/ack/feed,
4턴 회의 완주와 턴 전환, 중복 답변 멱등성, 대기 턴 중복 방지, `meeting_turns` 422,
분당 요청 제한 429, 저장소 원자성·100건 보존·손상 파일 복구, GitHub Pages용 CORS 프리플라이트.
