#!/usr/bin/env bash
# 피클 5분 확인용 얇은 래퍼.
#   RELAY_BASE_URL, RELAY_SHARED_KEY 환경변수만 사용한다(키를 파일에 적지 않는다).
#   source=pickle 대기 항목이 있으면 항목 JSON을 출력하고 종료코드 0,
#   없으면 아무것도 하지 않고 종료코드 1(스케줄러가 조용히 넘어가도록).
set -euo pipefail

: "${RELAY_BASE_URL:?RELAY_BASE_URL 환경변수가 필요합니다}"
: "${RELAY_SHARED_KEY:?RELAY_SHARED_KEY 환경변수가 필요합니다}"

url="${RELAY_BASE_URL%/}/api/muse-chat/pending?source=pickle&limit=10"
body="$(curl -sS --max-time 20 -H "X-API-Key: ${RELAY_SHARED_KEY}" -H "Accept: application/json" "$url")"

count="$(printf '%s' "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("count", 0))' 2>/dev/null || echo 0)"
if [ "${count}" = "0" ]; then
  exit 1
fi

printf '%s\n' "$body"
exit 0
