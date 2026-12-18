#!/bin/bash
# 효자신 v3 연동 환경 시작 (로컬 PostgreSQL 17 + v3 FastAPI + v3 웹 프록시 서버)
# 기존 발표용 서버(8000 포트)와 데이터는 건드리지 않는다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/v3_runtime/env.sh"
RUNTIME="$V3_RUNTIME_DIR"
mkdir -p "$RUNTIME"
SERVER_PYTHON="${V3_SERVER_PYTHON:-$ROOT/telescopefish-backend-v3/server/.venv/bin/python}"
[ -x "$SERVER_PYTHON" ] || SERVER_PYTHON="python3"
WEB_PYTHON="${V3_WEB_PYTHON:-$ROOT/.venv/bin/python}"
[ -x "$WEB_PYTHON" ] || WEB_PYTHON="python3"

# 1) PostgreSQL 17 (55440)
if "$PGBIN/pg_ctl" -D "$V3_PGDATA" status >/dev/null 2>&1; then
  echo "[v3] PostgreSQL already running (port $PGPORT)"
else
  "$PGBIN/pg_ctl" -D "$V3_PGDATA" -l "$RUNTIME/postgres.log" \
    -o "-p $PGPORT -k $RUNTIME -c listen_addresses=127.0.0.1" start >/dev/null
  echo "[v3] PostgreSQL started (port $PGPORT)"
fi

# 2) 데이터베이스가 없으면 생성
if ! "$PGBIN/psql" -h 127.0.0.1 -p "$PGPORT" -U postgres -d postgres -Atc \
  "SELECT 1 FROM pg_database WHERE datname='$V3_DB_NAME'" | grep -q 1; then
  "$PGBIN/createdb" -h 127.0.0.1 -p "$PGPORT" -U postgres "$V3_DB_NAME"
  echo "[v3] database $V3_DB_NAME created"
fi

# 3) 마이그레이션 적용 (이미 적용된 버전은 건너뜀)
(cd "$ROOT/telescopefish-backend-v3/server" && "$SERVER_PYTHON" -m app.core.migrate --schema "$CARE_APP_SCHEMA")

# 4) v3 FastAPI (8101)
if lsof -nP -iTCP:"$V3_BACKEND_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[v3] backend already running (port $V3_BACKEND_PORT)"
else
  (cd "$ROOT/telescopefish-backend-v3/server" && \
    nohup "$SERVER_PYTHON" -m uvicorn app.main:app --host "$V3_BACKEND_HOST" --port "$V3_BACKEND_PORT" \
      > "$RUNTIME/backend.log" 2>&1 & echo $! > "$RUNTIME/backend.pid")
  echo "[v3] backend started (port $V3_BACKEND_PORT)"
fi

# 5) v3 웹 프록시 서버 (8100): web_v3 정적 파일 + /api/* -> 8101
if lsof -nP -iTCP:"$V3_WEB_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "[v3] web already running (port $V3_WEB_PORT)"
else
  (cd "$ROOT" && \
    nohup env LOCAL_UNIFIED_LOGIN=1 "$WEB_PYTHON" v3_web_server.py --host "$V3_WEB_HOST" --port "$V3_WEB_PORT" --backend "$V3_BACKEND_URL" \
      > "$RUNTIME/web.log" 2>&1 & echo $! > "$RUNTIME/web.pid")
  echo "[v3] web started (port $V3_WEB_PORT)"
fi

# 6) 준비 확인
for _ in $(seq 1 40); do
  if curl -s -m 2 "http://$V3_WEB_HOST:$V3_WEB_PORT/api/v1/health" | grep -q '"ok":true'; then
    echo "[v3] ready: http://$V3_WEB_HOST:$V3_WEB_PORT"
    exit 0
  fi
  sleep 0.5
done
echo "[v3] not ready yet — check $RUNTIME/backend.log and $RUNTIME/web.log" >&2
exit 1
