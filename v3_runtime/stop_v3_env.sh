#!/bin/bash
# 효자신 v3 연동 환경 종료 (웹 프록시 → v3 FastAPI → PostgreSQL 순서)
# 기존 발표용 서버(8000 포트)는 종료하지 않는다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/v3_runtime/env.sh"
RUNTIME="$V3_RUNTIME_DIR"

for name in web backend; do
  pidfile="$RUNTIME/$name.pid"
  if [ -f "$pidfile" ]; then
    pid="$(cat "$pidfile" || true)"
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      echo "[v3] $name stopped (pid $pid)"
    fi
    rm -f "$pidfile"
  fi
done

# pidfile이 없어진 경우에도 우리 포트의 리스너가 남아 있으면 정리한다.
for port in "$V3_WEB_PORT" "$V3_BACKEND_PORT"; do
  pids="$(lsof -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [ -n "$pids" ]; then
    echo "$pids" | xargs kill 2>/dev/null || true
    echo "[v3] listener on port $port stopped"
  fi
done

if "$PGBIN/pg_ctl" -D "$V3_PGDATA" status >/dev/null 2>&1; then
  "$PGBIN/pg_ctl" -D "$V3_PGDATA" stop -m fast >/dev/null
  echo "[v3] PostgreSQL stopped"
fi
