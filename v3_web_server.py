#!/usr/bin/env python3
"""효자신 v3 연동 웹 서버.

- `web_v3/`의 정적 파일(최종 디자인을 유지한 신규 백엔드 연동용 웹)을 제공한다.
- `/api/*` 요청은 신규 백엔드(telescopefish-backend-v3, FastAPI)로 그대로 프록시한다.
  (같은 출처로 만들어 CORS 설정을 백엔드에 추가하지 않아도 된다.)
- 기존 시연 환경(`app/server.py` + `static/`, 기본 8000)과는 별도 프로세스·별도 포트(기본 8100)로 동작한다.

실행:
  V3_BACKEND_URL=http://127.0.0.1:8101 .venv/bin/python v3_web_server.py --port 8100
"""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web_v3"
BACKEND_URL = os.environ.get("V3_BACKEND_URL", "http://127.0.0.1:8101").rstrip("/")
MAX_PROXY_BODY = 2_000_000
# 시연 통합 로그인: 아이디 admin + 선택한 역할 → 역할별 대표 시연 계정으로 매핑한다.
ROLE_ACCOUNTS = {"elder": "elder2", "guardian": "guardian1", "worker": "worker1", "admin": "admin1"}
DEMO_ACCOUNTS = {"elder1", "elder2", "guardian1", "guardian2", "guardian3", "worker1", "admin1"}
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MIN_DEMO_PASSWORD_LEN = 12


def _host_name(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end != -1 else raw
    return raw.split(":", 1)[0]


def _is_local_host(host_header: str) -> bool:
    return _host_name(host_header) in _LOCAL_HOSTS


def _safe_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _demo_password_problem(password: str) -> str | None:
    if len(password) < _MIN_DEMO_PASSWORD_LEN:
        return f"시연용 공통 비밀번호는 {_MIN_DEMO_PASSWORD_LEN}자 이상이어야 합니다."
    if password.strip().lower() in {"admin", "password", "123456789012"}:
        return "시연용 공통 비밀번호가 너무 단순합니다."
    return None


def rewrite_unified_login(
    body: bytes | None, host: str, environ: Mapping[str, str]
) -> tuple[bytes | None, str | None]:
    """Rewrite a demo unified-login request to the mapped account's real credentials.

    - Local: LOCAL_UNIFIED_LOGIN=1 and localhost Host -> admin/admin accepted.
    - Public/demo: UNIFIED_DEMO_LOGIN=1 -> admin + strong common password accepted.
      The common password comes from UNIFIED_DEMO_PASSWORD, falling back to DEMO_PASSWORD.
      admin/admin is never accepted in public mode.
    Error messages contain only safe guidance, never supplied values or passwords.
    """
    if not body:
        return body, None
    local_enabled = environ.get("LOCAL_UNIFIED_LOGIN") == "1" and _is_local_host(host)
    public_enabled = environ.get("UNIFIED_DEMO_LOGIN") == "1"
    if not local_enabled and not public_enabled:
        return body, None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body, None
    if not isinstance(data, dict):
        return body, None
    actual_password = environ.get("DEMO_PASSWORD", "")
    username = data.get("username")
    if local_enabled and data.get("local_demo") is True and isinstance(username, str) and username in DEMO_ACCOUNTS:
        if not actual_password:
            return body, "로컬 시연 로그인이 설정되지 않았습니다. DEMO_PASSWORD 환경변수를 확인해 주세요."
        return json.dumps({"username": username, "password": actual_password}).encode("utf-8"), None
    if username != "admin":
        return body, None
    role = data.get("role")
    if not isinstance(role, str):
        return body, None
    mapped = ROLE_ACCOUNTS.get(role)
    if not mapped:
        return body, None
    password = data.get("password")
    if not isinstance(password, str):
        return body, None
    accepted = local_enabled and _safe_equals(password, "admin")
    if not accepted and public_enabled:
        common_password = environ.get("UNIFIED_DEMO_PASSWORD") or actual_password
        if not common_password:
            return body, "시연 로그인이 설정되지 않았습니다. Render 환경변수 UNIFIED_DEMO_PASSWORD 또는 DEMO_PASSWORD를 확인해 주세요."
        problem = _demo_password_problem(common_password)
        if problem:
            return body, problem
        if _safe_equals(password, "admin"):
            return body, None
        if _safe_equals(password, common_password):
            accepted = True
    if not accepted:
        return body, None
    if not actual_password:
        return body, "시연 로그인이 설정되지 않았습니다. DEMO_PASSWORD 환경변수를 확인해 주세요."
    return json.dumps({"username": mapped, "password": actual_password}).encode("utf-8"), None


class V3WebHandler(BaseHTTPRequestHandler):
    server_version = "HyojasinV3Web/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        path = urlparse(self.path).path
        status = args[1] if len(args) > 1 else ""
        sys.stderr.write(f"[v3-web] {self.command} {path} -> {status}\n")

    # ------------------------------------------------------------ responses
    def _send(self, status: int, data: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json_error(self, status: int, code: str, message: str) -> None:
        payload = json.dumps({"error": {"code": code, "message": message, "detail": {}}}, ensure_ascii=False).encode("utf-8")
        self._send(status, payload, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    # -------------------------------------------------------------- proxying
    def _unified_login_rewrite(self, body: bytes | None) -> tuple[bytes | None, str | None]:
        """시연 통합/빠른 로그인 요청을 실제 시연 계정 자격증명으로 바꾼다."""
        return rewrite_unified_login(body, self.headers.get("Host") or "", os.environ)

    def _proxy(self, method: str) -> None:
        length_raw = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(length_raw)
        except ValueError:
            self._json_error(400, "VALIDATION", "Content-Length가 올바르지 않습니다.")
            return
        if length < 0 or length > MAX_PROXY_BODY:
            self._json_error(413, "VALIDATION", "요청 본문이 너무 큽니다.")
            return
        body = self.rfile.read(length) if length else None
        if method == "POST" and urlparse(self.path).path == "/api/v1/auth/login":
            body, demo_error = self._unified_login_rewrite(body)
            if demo_error:
                self._json_error(503, "DEMO_LOGIN_UNAVAILABLE", demo_error)
                return
        target = BACKEND_URL + self.path
        request = urllib.request.Request(target, data=body, method=method)
        for header in ("Authorization", "Content-Type", "Accept"):
            value = self.headers.get(header)
            if value:
                request.add_header(header, value)
        # 센서 기기 인증 헤더는 정해진 수신 경로(POST /api/v1/ingest/batch)에만 전달한다.
        # 다른 API 경로로는 절대 전달하지 않으며, 값은 로그에 남기지 않는다.
        if method == "POST" and urlparse(self.path).path == "/api/v1/ingest/batch":
            device_key = self.headers.get("X-Device-Key")
            if device_key:
                request.add_header("X-Device-Key", device_key)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                status = response.status
                content_type = response.headers.get("Content-Type", "application/json; charset=utf-8")
        except urllib.error.HTTPError as exc:
            data = exc.read()
            status = exc.code
            content_type = exc.headers.get("Content-Type", "application/json; charset=utf-8") if exc.headers else "application/json; charset=utf-8"
        except Exception:
            self._json_error(502, "UPSTREAM", "신규 백엔드에 연결할 수 없습니다. 백엔드가 실행 중인지 확인해 주세요.")
            return
        self._send(status, data, content_type, {"Cache-Control": "no-store"})

    # --------------------------------------------------------------- static
    def _serve_static(self, path: str) -> None:
        if path in ("/", ""):
            rel = "index.html"
        else:
            rel = path.lstrip("/")
        base = WEB_DIR.resolve()
        target = (base / rel).resolve()
        if base not in target.parents and target != base:
            self._json_error(403, "FORBIDDEN", "허용되지 않은 경로입니다.")
            return
        if not target.is_file():
            # 해시 라우팅 SPA: 확장자가 없는 경로는 index.html로 (API 경로는 위에서 이미 처리)
            if "." not in Path(rel).name:
                target = base / "index.html"
            else:
                self._send(404, b"Not Found", "text/plain; charset=utf-8")
                return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        data = target.read_bytes()
        cache = "no-store" if target.name == "index.html" else "no-cache"
        self._send(200, data, content_type, {"Cache-Control": cache})

    # ----------------------------------------------------------------- verbs
    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            self._proxy("GET")
        else:
            self._serve_static(path)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path.startswith("/api/"):
            self._proxy("POST")
        else:
            self._json_error(404, "NOT_FOUND", "API 경로를 찾을 수 없습니다.")

    def do_PATCH(self) -> None:  # noqa: N802
        if urlparse(self.path).path.startswith("/api/"):
            self._proxy("PATCH")
        else:
            self._json_error(404, "NOT_FOUND", "API 경로를 찾을 수 없습니다.")

    def do_PUT(self) -> None:  # noqa: N802
        if urlparse(self.path).path.startswith("/api/"):
            self._proxy("PUT")
        else:
            self._json_error(404, "NOT_FOUND", "API 경로를 찾을 수 없습니다.")

    def do_DELETE(self) -> None:  # noqa: N802
        if urlparse(self.path).path.startswith("/api/"):
            self._proxy("DELETE")
        else:
            self._json_error(404, "NOT_FOUND", "API 경로를 찾을 수 없습니다.")


class V3WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv: list[str] | None = None) -> int:
    global BACKEND_URL
    parser = argparse.ArgumentParser(description="효자신 v3 연동 웹 서버 (정적 파일 + 신규 백엔드 프록시)")
    parser.add_argument("--host", default=os.environ.get("V3_WEB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("V3_WEB_PORT", "8100")))
    parser.add_argument("--backend", default=BACKEND_URL)
    args = parser.parse_args(argv)
    BACKEND_URL = args.backend.rstrip("/")
    server = V3WebServer((args.host, args.port), V3WebHandler)
    print(f"Hyojasin v3 web: http://{args.host}:{args.port}  (proxy /api/* -> {BACKEND_URL})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
