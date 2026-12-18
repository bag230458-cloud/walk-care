"""Python 표준 라이브러리 HTTP 서버 + 정적 프론트엔드.

외부 패키지/FastAPI/PostgreSQL이 없는 환경이라 stdlib ThreadingHTTPServer와
파일형 SQLite를 사용한다. API는 모두 로컬 가상 시연용이다.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import sys
import traceback
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .database import DEFAULT_DB_PATH
from .service import (
    DEMO_DEADLINE_DATE,
    DEMO_SOURCE,
    OBSERVATION_SCOPE,
    ServiceError,
    WalkCareService,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
MAX_BODY_BYTES = 1_000_000


class WalkCareServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], service: WalkCareService):
        self.service = service
        super().__init__(address, WalkCareHandler)

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            try:
                self.service.close()
            except Exception:
                pass


def _query_one(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    values = query.get(key)
    if not values:
        return default
    return values[0]


class WalkCareHandler(BaseHTTPRequestHandler):
    server_version = "WalkCareDemo/1.0"
    protocol_version = "HTTP/1.1"

    # ---------------------------------------------------------- utilities
    def log_message(self, fmt: str, *args: Any) -> None:
        # 요청 헤더·쿠키·인증 URL은 남기지 않고 메서드/경로/상태만 짧게 남긴다.
        path = urlparse(self.path).path
        sys.stderr.write(f"[walkcare] {self.command} {path} -> {args[1] if len(args) > 1 else ''}\n")

    @property
    def service(self) -> WalkCareService:
        return self.server.service  # type: ignore[attr-defined]

    def _send_bytes(self, status: int, data: bytes, content_type: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_json(self, status: int, payload: Any, extra_headers: dict[str, str] | None = None) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Cache-Control": "no-store"}
        if extra_headers:
            headers.update(extra_headers)
        self._send_bytes(status, data, "application/json; charset=utf-8", headers)

    def _read_raw_body(self) -> bytes:
        """요청 본문을 한 번만 읽어 캐시한다(keep-alive 연결에서 본문 잔류 방지)."""
        if getattr(self, "_raw_body", None) is not None:
            return self._raw_body
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError as exc:
            raise ServiceError("invalid_request", "Content-Length가 올바르지 않습니다.", 400) from exc
        if length < 0 or length > MAX_BODY_BYTES:
            self._raw_body = b""
            raise ServiceError("invalid_request", "요청 본문이 너무 큽니다.", 413)
        self._raw_body = self.rfile.read(length) if length else b""
        return self._raw_body

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_raw_body()
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ServiceError("invalid_json", "JSON 본문을 해석할 수 없습니다.", 400) from exc
        if not isinstance(body, dict):
            raise ServiceError("invalid_json", "JSON 본문은 객체여야 합니다.", 400)
        return body

    def _cookie_token(self) -> str | None:
        cookie_header = self.headers.get("Cookie")
        if cookie_header:
            cookie = SimpleCookie()
            try:
                cookie.load(cookie_header)
                morsel = cookie.get("walkcare_session")
                if morsel is not None and morsel.value:
                    return morsel.value
            except Exception:
                pass
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip() or None
        return None

    def _account(self, optional: bool = False) -> dict[str, Any] | None:
        token = self._cookie_token()
        if token is None and optional:
            return None
        try:
            return self.service.authenticate(token)
        except ServiceError:
            if optional:
                return None
            raise

    def _share_token(self, query: dict[str, list[str]], body: dict[str, Any] | None = None) -> str | None:
        token = self.headers.get("X-Share-Token")
        if token:
            return token
        if body and isinstance(body.get("share_token"), str) and body.get("share_token"):
            return body["share_token"]
        return _query_one(query, "share_token")

    def _require_device(self) -> None:
        self.service.authenticate_device(self.headers.get("X-Device-Token"))

    # ------------------------------------------------------------- verbs
    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_HEAD(self) -> None:
        self._dispatch("GET")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        self._raw_body = None
        try:
            if method == "POST":
                # 본문을 사용하지 않는 경로(logout 등)도 keep-alive 스트림을 오염시키지 않도록 항상 소비한다.
                self._read_raw_body()
            if path.startswith("/api/"):
                self._route_api(method, path, query)
            else:
                self._serve_static(path)
        except ServiceError as exc:
            payload: dict[str, Any] = {"error": {"code": exc.code, "message": exc.message}}
            if exc.details is not None:
                payload["error"]["details"] = exc.details
            self._send_json(exc.http_status, payload)
        except json.JSONDecodeError:
            self._send_json(400, {"error": {"code": "invalid_json", "message": "JSON 본문을 해석할 수 없습니다."}})
        except Exception:
            # 내부 오류 세부(키·경로·스택)는 응답에 넣지 않는다.
            traceback.print_exc(file=sys.stderr)
            self._send_json(500, {"error": {"code": "internal_error", "message": "서버 내부 오류가 발생했습니다."}})

    # ----------------------------------------------------------- static
    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            rel = "index.html"
        elif path.startswith("/static/"):
            rel = path[len("/static/") :]
        else:
            # SPA 새로고침 등 알 수 없는 경로는 index.html이 아니라 404 (API 경로와 혼동 방지)
            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
            return
        base = STATIC_DIR.resolve()
        target = (base / rel).resolve()
        if base not in target.parents and target != base:
            raise ServiceError("forbidden", "허용되지 않은 경로입니다.", 403)
        if not target.is_file():
            self._send_bytes(404, b"Not Found", "text/plain; charset=utf-8")
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        data = target.read_bytes()
        headers = {"Cache-Control": "no-cache"}
        if rel == "index.html":
            headers["Cache-Control"] = "no-store"
        self._send_bytes(200, data, content_type, headers)

    # -------------------------------------------------------------- API
    def _route_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/health" and method == "GET":
            payload = {"ok": True, "service": "walkcare-demo", "data_kind": "virtual_demo", "foreign_api_calls": 0, "app_llm_calls": 0}
            if self.service.model_runtime is not None:
                payload["ml_runtime"] = self.service.model_runtime.status_summary()
            self._send_json(200, payload)
            return
        if path == "/api/demo/accounts" and method == "GET":
            self._send_json(200, {"accounts": self.service.list_demo_accounts(), "demo": {"label": "가상 시연 · 30일차 마감"}})
            return
        if path == "/api/login" and method == "POST":
            body = self._read_json()
            account_id = body.get("account_id")
            if not isinstance(account_id, str) or not account_id:
                raise ServiceError("invalid_request", "account_id가 필요합니다.", 400)
            result = self.service.login(account_id)
            token = result["token"]
            max_age = 8 * 3600
            cookie = f"walkcare_session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
            self._send_json(200, {"account": result["account"], "expires_at": result["expires_at"]}, {"Set-Cookie": cookie})
            return
        if path == "/api/logout" and method == "POST":
            token = self._cookie_token()
            self.service.logout(token)
            self._send_json(200, {"ok": True}, {"Set-Cookie": "walkcare_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"})
            return
        if path == "/api/me" and method == "GET":
            account = self._account()
            self._send_json(200, {"account": account})
            return

        if path == "/api/realtime" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_realtime_for_account(account, self._share_token(query)))
            return

        if path == "/api/sensor/sessions" and method == "POST":
            self._require_device()
            body = self._read_json()
            self._send_json(200, self.service.register_sensor_session(body))
            return
        if path == "/api/sensor/packets" and method == "POST":
            self._require_device()
            body = self._read_json()
            self._send_json(200, self.service.ingest_sensor_packet(body))
            return
        if path == "/api/sensor/calibrations" and method == "POST":
            self._require_device()
            body = self._read_json()
            self._send_json(200, self.service.submit_sensor_calibration(body))
            return

        if path == "/api/replay/catalog" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_replay_catalog(account))
            return
        if path == "/api/replay/status" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_replay_status(account))
            return
        if path == "/api/replay/start" and method == "POST":
            account = self._account()
            body = self._read_json()
            self._send_json(200, self.service.start_replay(account, body))
            return
        if path == "/api/replay/pause" and method == "POST":
            account = self._account()
            self._send_json(200, self.service.pause_replay(account))
            return
        if path == "/api/replay/resume" and method == "POST":
            account = self._account()
            self._send_json(200, self.service.resume_replay(account))
            return
        if path == "/api/replay/stop" and method == "POST":
            account = self._account()
            self._send_json(200, self.service.stop_replay(account))
            return

        if path == "/api/dashboard" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_dashboard(account, _query_one(query, "through_date")))
            return
        if path == "/api/welfare/search" and method == "GET":
            account = self._account()
            self._send_json(
                200,
                self.service.lookup_welfare(
                    account,
                    region=_query_one(query, "region", "서울 중구") or "서울 중구",
                    keyword=_query_one(query, "keyword", "식사 지원") or "식사 지원",
                    scenario=_query_one(query, "scenario", "normal") or "normal",
                    dataset=_query_one(query, "dataset", "auto") or "auto",
                ),
            )
            return
        if path == "/api/guardian/summary" and method == "GET":
            account = self._account()
            self._send_json(
                200,
                self.service.get_guardian_summary(
                    account,
                    participant_id=_query_one(query, "participant_id"),
                    share_token=self._share_token(query),
                    through_date=_query_one(query, "through_date"),
                ),
            )
            return
        if path == "/api/elder/overview" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_elder_overview(account, _query_one(query, "through_date")))
            return
        if path == "/api/notifications" and method == "GET":
            account = self._account()
            self._send_json(200, {"notifications": self.service.get_notifications(account)})
            return
        if path == "/api/demo/config" and method == "GET":
            self._send_json(200, {"demo_start_date": "2026-11-19", "demo_deadline_date": DEMO_DEADLINE_DATE, "label": "가상 시연 · 30일차 마감"})
            return

        # 가상 낙상 의심 시연 이벤트 API (실제 낙상 감지·외부 연락 아님)
        if path == "/api/fall-events" and method == "POST":
            account = self._account()
            body = self._read_json()
            self._send_json(200, self.service.trigger_simulated_fall(account, body))
            return
        if path == "/api/fall-events/current" and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_current_fall_event(account, _query_one(query, "participant_id"), self._share_token(query)))
            return
        if path == "/api/fall-events/reset" and method == "POST":
            account = self._account()
            body = self._read_json()
            self._send_json(200, self.service.reset_fall_demo(account, body.get("participant_id")))
            return
        m = re.fullmatch(r"/api/fall-events/([^/]+)", path)
        if m and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_fall_event(account, m.group(1), self._share_token(query)))
            return
        m = re.fullmatch(r"/api/fall-events/([^/]+)/history", path)
        if m and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_fall_event_history(account, m.group(1), self._share_token(query)))
            return
        m = re.fullmatch(r"/api/fall-events/([^/]+)/(elder-response|guardian-response|handoff|acknowledge|complete)", path)
        if m and method == "POST":
            account = self._account()
            event_id, action = m.group(1), m.group(2)
            body = self._read_json()
            if action == "elder-response":
                payload = self.service.respond_fall_elder(account, event_id, body.get("response_type"), body.get("message", ""))
            elif action == "guardian-response":
                payload = self.service.respond_fall_guardian(account, event_id, body.get("response_type"), body.get("message", ""), self._share_token(query, body))
            elif action == "handoff":
                payload = self.service.handoff_fall_event(account, event_id, body.get("reason"))
            elif action == "acknowledge":
                payload = self.service.acknowledge_fall_event(account, event_id)
            else:
                payload = self.service.complete_fall_event(account, event_id)
            self._send_json(200, payload)
            return

        # /api/participants/{id}/{baseline|daily|trends|gait-stability|anomalies|observation-status}
        m = re.fullmatch(r"/api/participants/([^/]+)/(baseline|daily|trends|gait-stability|anomalies|observation-status)", path)
        if m and method == "GET":
            account = self._account()
            participant_id, action = m.group(1), m.group(2)
            kwargs = {
                "source": _query_one(query, "source"),
                "device_pair_id": _query_one(query, "device_pair_id"),
                "observation_scope": _query_one(query, "observation_scope"),
                "through_date": _query_one(query, "through_date"),
                "start_date": _query_one(query, "start_date"),
                "end_date": _query_one(query, "end_date"),
                "share_token": self._share_token(query),
            }
            if action == "baseline":
                payload = self.service.get_participant_baseline(account, participant_id, **kwargs)
            elif action == "daily":
                payload = self.service.get_participant_daily(account, participant_id, **kwargs)
            elif action == "trends":
                payload = self.service.get_participant_trends(account, participant_id, **kwargs)
            elif action == "gait-stability":
                payload = self.service.get_participant_gait_stability(account, participant_id, **kwargs)
            elif action == "anomalies":
                payload = self.service.get_participant_anomalies(account, participant_id, **kwargs)
            else:
                payload = self.service.get_participant_observation_status(account, participant_id, **kwargs)
            self._send_json(200, payload)
            return

        # /api/cases/{id}...
        m = re.fullmatch(r"/api/cases/([^/]+)", path)
        if m and method == "GET":
            account = self._account()
            self._send_json(200, self.service.get_case_detail(account, m.group(1), _query_one(query, "through_date")))
            return

        m = re.fullmatch(r"/api/cases/([^/]+)/([a-z-]+)", path)
        if m and method == "POST":
            case_id, action = m.group(1), m.group(2)
            account = self._account()
            body = self._read_json()
            if action == "confirm":
                note = body.get("note", "")
                if not isinstance(note, str):
                    raise ServiceError("invalid_request", "note는 문자열이어야 합니다.", 400)
                self._send_json(200, self.service.confirm_guardian_response(account, case_id, note))
                return
            if action == "consultation":
                self._send_json(200, self.service.save_consultation(account, case_id, body))
                return
            if action == "recontact":
                self._send_json(200, self.service.plan_recontact(account, case_id, body.get("recontact_date")))
                return
            if action == "events":
                event_type = body.get("event_type")
                detail = body.get("detail") if isinstance(body.get("detail"), dict) else {}
                if not isinstance(event_type, str):
                    raise ServiceError("invalid_event", "event_type이 필요합니다.", 400)
                self._send_json(200, self.service.simulate_case_event(account, case_id, event_type, detail))
                return
            if action == "welfare-evidence":
                self._send_json(200, self.service.attach_welfare_evidence(account, case_id, body.get("lookup_id"), body.get("card_keys")))
                return
            if action == "guardian-response":
                response_type = body.get("response_type")
                message = body.get("message", "")
                if not isinstance(response_type, str):
                    raise ServiceError("invalid_response", "response_type이 필요합니다.", 400)
                if not isinstance(message, str):
                    raise ServiceError("invalid_response", "message는 문자열이어야 합니다.", 400)
                self._send_json(200, self.service.guardian_respond(account, case_id, response_type, message, self._share_token(query, body)))
                return
            raise ServiceError("not_found", "API 경로를 찾을 수 없습니다.", 404)

        # /api/participants/{id}/withdraw
        m = re.fullmatch(r"/api/participants/([^/]+)/withdraw", path)
        if m and method == "POST":
            account = self._account()
            body = self._read_json()
            reason = body.get("reason", "")
            if not isinstance(reason, str):
                raise ServiceError("invalid_request", "reason은 문자열이어야 합니다.", 400)
            self._send_json(200, self.service.withdraw_participation(account, m.group(1), reason))
            return

        if path == "/api/observations" and method == "POST":
            account = self._account()
            body = self._read_json()
            participant_id = body.get("participant_id")
            if not isinstance(participant_id, str) or not participant_id:
                raise ServiceError("invalid_request", "participant_id가 필요합니다.", 400)
            if account["role"] != "social_worker":
                raise ServiceError("forbidden", "관측 입력·정정은 복지사 계정만 할 수 있습니다.", 403)
            # 담당 확인은 서비스 계층에서 동일하게 수행한다.
            with self.service._read() as conn:  # noqa: SLF001 - 로컬 데모 권한 확인
                self.service._assert_sw_assigned(conn, account, participant_id)  # noqa: SLF001
            device_pair_id = body.get("device_pair_id") or f"DEMO-PAIR-{participant_id}"
            observation_scope = body.get("observation_scope") or OBSERVATION_SCOPE
            source = body.get("source") or DEMO_SOURCE
            date_value = body.get("date")
            scheduled = body.get("scheduled", True)
            quality = body.get("quality", "valid")
            steps = body.get("steps")
            reason = body.get("reason")
            through_date = body.get("through_date")
            result = self.service.ingest_observation(
                participant_id,
                device_pair_id=device_pair_id,
                observation_scope=observation_scope,
                source=source,
                date_value=date_value,
                scheduled=scheduled,
                quality=quality,
                steps=steps,
                actor_account_id=account["id"],
                reason=reason if isinstance(reason, str) else None,
                through_date=through_date,
            )
            self._send_json(200, result)
            return

        if path == "/api/elder/respond" and method == "POST":
            account = self._account()
            body = self._read_json()
            response_type = body.get("response_type", "ok")
            message = body.get("message", "")
            if not isinstance(response_type, str) or not isinstance(message, str):
                raise ServiceError("invalid_response", "응답 형식이 올바르지 않습니다.", 400)
            self._send_json(200, self.service.elder_respond(account, response_type, message))
            return
        if path == "/api/elder/help-request" and method == "POST":
            account = self._account()
            body = self._read_json()
            message = body.get("message", "")
            if not isinstance(message, str):
                raise ServiceError("invalid_response", "메시지는 문자열이어야 합니다.", 400)
            self._send_json(200, self.service.elder_respond(account, "help_request", message))
            return

        raise ServiceError("not_found", "API 경로를 찾을 수 없습니다.", 404)


def create_server(
    host: str,
    port: int,
    db_path: str | os.PathLike[str] | None = None,
    *,
    device_token: str | None = None,
    model_path: str | None = None,
    model_dir: str | os.PathLike[str] | None = None,
    active_model: str | None = None,
) -> WalkCareServer:
    resolved_model_dir = model_dir
    if resolved_model_dir is None and model_path is None:
        default_dir = BASE_DIR / "ml" / "models"
        if default_dir.is_dir():
            resolved_model_dir = default_dir
    service = WalkCareService(
        db_path,
        device_token=device_token,
        model_path=model_path,
        model_dir=resolved_model_dir,
        active_model=active_model,
    )
    service.initialize()
    return WalkCareServer((host, port), service)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="걸음으로 잇는 돌봄 로컬 가상 시연 서버")
    parser.add_argument("--host", default=os.environ.get("WALKCARE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("WALKCARE_PORT", "8000")))
    parser.add_argument("--db", default=os.environ.get("WALKCARE_DB", str(DEFAULT_DB_PATH)))
    args = parser.parse_args(argv)
    server = create_server(args.host, args.port, args.db)
    print(f"WalkCare demo server: http://{args.host}:{args.port} (virtual demo, 30-day deadline, SQLite)")
    print(f"DB: {args.db} (fresh init only if missing; existing DB is preserved)")
    print(f"Sensor API: {'enabled (X-Device-Token required)' if server.service.device_token else 'disabled (set WALKCARE_DEVICE_TOKEN)'}")
    if server.service.model_runtime is not None:
        print(f"ML runtime: {server.service.model_runtime.status_summary()}")
    else:
        print(f"ML model: {server.service.model_runner.status}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
