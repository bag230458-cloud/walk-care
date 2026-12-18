#!/bin/bash
# 검증용 웹(8110)·백엔드(8111)만 종료한다. 발표용 8100/8101과 PostgreSQL은 유지한다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
source "$ROOT/v3_runtime/env.sh"
RUNTIME="$V3_RUNTIME_DIR"
VERIFY_BACKEND_PORT="${VERIFY_BACKEND_PORT:-8111}"
VERIFY_WEB_PORT="${VERIFY_WEB_PORT:-8110}"

for name in verify_web verify_backend; do
  pidfile="$RUNTIME/$name.pid"
  if [ -f "$pidfile" ]; then
    pid="$(cat "$pidfile" || true)"
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      echo "[verify] $name stopped (pid $pid)"
    fi
    rm -f "$pidfile"
  fi
done
for port in "$VERIFY_WEB_PORT" "$VERIFY_BACKEND_PORT"; do
  pids="$(lsof -nP -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true)"
  if [ -n "$pids" ]; then
    echo "$pids" | xargs kill 2>/dev/null || true
    echo "[verify] listener on port $port stopped"
  fi
done
