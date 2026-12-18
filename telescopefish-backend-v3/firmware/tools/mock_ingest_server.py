#!/usr/bin/env python3
"""로컬 시험용 POST /api/v1/ingest/batch 목 서버 — 실제 v3 서버가 아니다.

v3 FastAPI 수신 엔드포인트가 아직 구현되지 않았을 때, 펌웨어가 보내는 JSON을
docs/api-db-spec.md의 필드 규칙으로 검사하고 명세와 같은 응답을 돌려준다.
표준 라이브러리만 사용하며 DB·외부 전송은 없다. 수신 묶음은 메모리에만 둔다.

실행:
  MOCK_DEVICE_KEY=local-test-key python3 firmware/tools/mock_ingest_server.py --port 8014

펌웨어 secrets.h:
  #define SERVER_URL "http://<노트북 IP>:8014/api/v1/ingest/batch"
  #define DEVICE_KEY "local-test-key"
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RECEIVED = set()
LOCK = threading.Lock()
EVENT_TYPES = {"heel_strike", "ball_load", "toe_off"}


def now_ms() -> int:
    return int(time.time() * 1000)


def validate(body: dict) -> str | None:
    """명세의 핵심 제약만 검사한다. 통과하면 None, 아니면 오류 메시지."""
    required = ["device_id", "side", "fw", "boot", "hz", "seq", "t0_ms", "clock", "samples", "events", "minute", "alert"]
    for k in required:
        if k not in body:
            return f"missing field: {k}"
    if not isinstance(body["device_id"], str) or not body["device_id"]:
        return "device_id must be non-empty string"
    if body["side"] not in ("L", "R"):
        return "side must be L or R"
    if body["hz"] != 50:
        return "hz must be 50"
    if not isinstance(body["boot"], int) or isinstance(body["boot"], bool) or not 0 <= body["boot"] <= 2**32 - 1:
        return "boot must be uint32"
    if not isinstance(body["seq"], int) or isinstance(body["seq"], bool) or body["seq"] < 1:
        return "seq must be >= 1"
    if not isinstance(body["t0_ms"], int) or isinstance(body["t0_ms"], bool) or body["t0_ms"] < 0:
        return "t0_ms must be non-negative integer"
    if body["clock"] not in ("ntp", "uptime"):
        return "clock must be ntp or uptime"
    if not isinstance(body["samples"], list) or not 1 <= len(body["samples"]) <= 60:
        return "samples must have 1..60 rows"
    prev_t = -1
    for row in body["samples"]:
        if not isinstance(row, list) or len(row) != 9:
            return "each sample row must have 9 values"
        t, *rest = row
        if not isinstance(t, int) or isinstance(t, bool) or not 0 <= t <= 1999 or t < prev_t:
            return "sample t must be non-decreasing and in 0..1999"
        prev_t = t
        for v in rest[:6]:
            if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not -32768 <= v <= 32767):
                return "IMU values must be int16 or null"
        for v in rest[6:]:
            if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 4095:
                return "FSR values must be 0..4095"
    if not isinstance(body["events"], list):
        return "events must be list"
    for ev in body["events"]:
        if not isinstance(ev, dict) or ev.get("type") not in EVENT_TYPES:
            return "unknown event type"
        if not isinstance(ev.get("t"), int) or isinstance(ev.get("t"), bool) or not 0 <= ev["t"] <= 1999:
            return "event t must be 0..1999"
    minute = body["minute"]
    if minute is not None:
        if not isinstance(minute, dict):
            return "minute must be object or null"
        if not isinstance(minute.get("start_ms"), int) or not isinstance(minute.get("steps"), int) or minute["steps"] < 0:
            return "bad minute fields"
        if not isinstance(minute.get("still_s"), int) or not 0 <= minute["still_s"] <= 60:
            return "minute.still_s must be 0..60"
        if not isinstance(minute.get("worn"), bool):
            return "minute.worn must be boolean"
    alert = body["alert"]
    if alert is not None:
        if not isinstance(alert, dict) or alert.get("type") != "no_motion":
            return "alert must be null or no_motion"
        if not isinstance(alert.get("still_s"), int) or alert["still_s"] < 0:
            return "alert.still_s must be non-negative integer"
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "MockIngest/1.0"
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, code: str, message: str, field: str | None = None) -> None:
        detail = {"field": field} if field else {}
        self._send(status, {"error": {"code": code, "message": message, "detail": detail}})

    def do_POST(self) -> None:  # noqa: N802
        # keep-alive 연결에서 본문을 읽지 않고 오류를 보내면 다음 요청 파싱이 깨진다.
        # 인증·경로 검사보다 먼저 본문을 끝까지 읽어 둔다.
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b""
        except Exception:
            self.close_connection = True
            self._error(400, "VALIDATION", "bad content length")
            return
        if self.path.rstrip("/") != "/api/v1/ingest/batch":
            self._error(404, "NOT_FOUND", "unknown path")
            return
        expected_key = os.environ.get("MOCK_DEVICE_KEY", "local-test-key")
        if self.headers.get("X-Device-Key") != expected_key:
            self._error(401, "UNAUTHORIZED", "device key mismatch")
            return
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._error(400, "VALIDATION", "invalid JSON")
            return
        if not isinstance(body, dict):
            self._error(400, "VALIDATION", "body must be object")
            return
        err = validate(body)
        if err:
            self._error(400, "VALIDATION", err)
            return
        # 알려진 대상자 동의 철회 시험: MOCK_WITHDRAWN_DEVICE_ID와 같으면 저장하지 않는다.
        if os.environ.get("MOCK_WITHDRAWN_DEVICE_ID") == body["device_id"]:
            self._send(200, {"stored": False, "reason": "consent_withdrawn"})
            return
        key = (body["device_id"], body["boot"], body["seq"])
        with LOCK:
            duplicate = key in RECEIVED
            if not duplicate:
                RECEIVED.add(key)
                count = len(RECEIVED)
            else:
                count = len(RECEIVED)
        payload = {"stored": True, "seq": body["seq"], "duplicate": duplicate, "server_ms": now_ms()}
        self._send(200, payload)
        # 키·본문 전체는 남기지 않고 처리 결과만 로그에 남긴다.
        print(f"[mock-ingest] device={body['device_id']} side={body['side']} boot={body['boot']} seq={body['seq']} "
              f"samples={len(body['samples'])} stored={not duplicate} duplicate={duplicate} stored_total={count}",
              flush=True)

    def log_message(self, fmt: str, *args) -> None:
        # 기본 액세스 로그는 요청 경로만 남기고 헤더·본문은 남기지 않는다.
        print(f"[mock-ingest] {self.address_string()} {fmt % args}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="v3 /api/v1/ingest/batch 로컬 목 서버(실제 서버 아님)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8014)
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[mock-ingest] listening on http://{args.host}:{args.port}/api/v1/ingest/batch (mock, memory only)", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
