#!/bin/bash
# 발표용 DB를 건드리지 않고 별도 사본 DB(hyojasin_v3_verify) + 별도 포트(8111 백엔드, 8110 웹)로 검증 환경을 시작한다.
# - 발표용 DB(hyojasin_v3)는 읽기 전용 덤프로만 사용한다.
# - 검증용 백엔드는 8111, 검증용 웹은 8110에서 동작한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/v3_runtime/env.sh"
RUNTIME="$V3_RUNTIME_DIR"
SERVER_PYTHON="${V3_SERVER_PYTHON:-$ROOT/telescopefish-backend-v3/server/.venv/bin/python}"
[ -x "$SERVER_PYTHON" ] || SERVER_PYTHON="python3"
WEB_PYTHON="${V3_WEB_PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$WEB_PYTHON" ] || WEB_PYTHON="python3"
VERIFY_DB="${VERIFY_DB_NAME:-hyojasin_v3_verify}"
VERIFY_BACKEND_PORT="${VERIFY_BACKEND_PORT:-8111}"
VERIFY_WEB_PORT="${VERIFY_WEB_PORT:-8110}"
VERIFY_DB_URL="postgresql://postgres@127.0.0.1:$PGPORT/$VERIFY_DB"

# 1) PostgreSQL 확인
if ! "$PGBIN/pg_ctl" -D "$V3_PGDATA" status >/dev/null 2>&1; then
  echo "[verify] PostgreSQL이 실행 중이 아닙니다. 먼저 ./v3_runtime/start_v3_env.sh를 실행해 주세요." >&2
  exit 1
fi

# 2) 발표용 DB 읽기 전용 덤프로 사본 생성 (발표용 DB에는 쓰지 않음)
"$PGBIN/dropdb" -h 127.0.0.1 -p "$PGPORT" -U postgres --if-exists "$VERIFY_DB"
"$PGBIN/createdb" -h 127.0.0.1 -p "$PGPORT" -U postgres "$VERIFY_DB"
"$PGBIN/pg_dump" -h 127.0.0.1 -p "$PGPORT" -U postgres -d "$V3_DB_NAME" --no-owner --no-privileges \
  | "$PGBIN/psql" -h 127.0.0.1 -p "$PGPORT" -U postgres -d "$VERIFY_DB" -q >/dev/null
echo "[verify] copied $V3_DB_NAME -> $VERIFY_DB"

# 3) 검증용 백엔드 (8111, 사본 DB)
if lsof -nP -iTCP:"$VERIFY_BACKEND_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[verify] backend already running (port $VERIFY_BACKEND_PORT)"
else
  (cd "$ROOT/telescopefish-backend-v3/server" && \
    DATABASE_URL="$VERIFY_DB_URL" MIGRATION_DATABASE_URL="$VERIFY_DB_URL" \
    nohup "$SERVER_PYTHON" -m uvicorn app.main:app --host 127.0.0.1 --port "$VERIFY_BACKEND_PORT" \
      > "$RUNTIME/verify_backend.log" 2>&1 & echo $! > "$RUNTIME/verify_backend.pid")
  echo "[verify] backend started (port $VERIFY_BACKEND_PORT)"
fi

# 4) 검증용 웹 (8110 -> 8111)
if lsof -nP -iTCP:"$VERIFY_WEB_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[verify] web already running (port $VERIFY_WEB_PORT)"
else
  (cd "$ROOT" && \
    nohup env LOCAL_UNIFIED_LOGIN=1 "$WEB_PYTHON" v3_web_server.py --host 127.0.0.1 --port "$VERIFY_WEB_PORT" --backend "http://127.0.0.1:$VERIFY_BACKEND_PORT" \
      > "$RUNTIME/verify_web.log" 2>&1 & echo $! > "$RUNTIME/verify_web.pid")
  echo "[verify] web started (port $VERIFY_WEB_PORT)"
fi

for _ in $(seq 1 40); do
  if curl -s -m 2 "http://127.0.0.1:$VERIFY_WEB_PORT/api/v1/health" | grep -q '"ok":true'; then
    echo "[verify] ready: http://127.0.0.1:$VERIFY_WEB_PORT (DB $VERIFY_DB)"
    exit 0
  fi
  sleep 0.5
done
echo "[verify] not ready — check $RUNTIME/verify_backend.log and $RUNTIME/verify_web.log" >&2
exit 1
