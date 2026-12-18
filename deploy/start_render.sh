#!/usr/bin/env bash
# Render Web Service 시작 스크립트
# - FastAPI(v3)는 127.0.0.1 내부 포트에서 실행하고, 공개 포트($PORT)는 v3_web_server.py가
#   web_v3 정적 파일과 /api/* 프록시를 제공한다. (과거 시험용 웹은 서빙하지 않는다.)
# - 시작 시 마이그레이션과 멱등 초기 데이터 준비를 수행한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON_BIN:-python}"
PUBLIC_PORT="${PORT:-8100}"
BACKEND_PORT="${BACKEND_PORT:-8101}"
SCHEMA="${CARE_APP_SCHEMA:-care_app}"

echo "[render] validate database environment"
"$PYTHON_BIN" "$ROOT/deploy/check_db_env.py"

echo "[render] migrate schema=$SCHEMA"
(cd "$ROOT/telescopefish-backend-v3/server" && "$PYTHON_BIN" -m app.core.migrate --schema "$SCHEMA")

echo "[render] seed initial data (idempotent)"
"$PYTHON_BIN" "$ROOT/deploy/seed_render.py"

echo "[render] start backend on 127.0.0.1:$BACKEND_PORT"
(
  cd "$ROOT/telescopefish-backend-v3/server"
  exec "$PYTHON_BIN" -m uvicorn app.main:app --host 127.0.0.1 --port "$BACKEND_PORT"
) &
BACKEND_PID=$!

cleanup() {
  kill "$BACKEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup EXIT TERM INT

# 백엔드 준비 대기 (curl 의존 없이 Python urllib 사용)
for _ in $(seq 1 60); do
  if "$PYTHON_BIN" -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:$BACKEND_PORT/api/v1/health', timeout=2).status == 200 else 1)" >/dev/null 2>&1; then
    break
  fi
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "[render] backend exited during startup" >&2
    exit 1
  fi
  sleep 0.5
done

echo "[render] start public web proxy on 0.0.0.0:$PUBLIC_PORT"
"$PYTHON_BIN" "$ROOT/deploy/demo_entry.py" --host 0.0.0.0 --port "$PUBLIC_PORT" --backend "http://127.0.0.1:$BACKEND_PORT" &
WEB_PID=$!
trap 'kill "$WEB_PID" "$BACKEND_PID" 2>/dev/null || true; wait "$WEB_PID" 2>/dev/null || true; wait "$BACKEND_PID" 2>/dev/null || true' EXIT TERM INT
wait "$WEB_PID"
