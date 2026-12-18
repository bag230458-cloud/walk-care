#!/usr/bin/env python3
"""시연용 웹 엔트리포인트.

- 기존 `v3_web_server.V3WebHandler`/`V3WebServer`를 그대로 상속해 실행한다.
- Render의 `hyojasin.onrender.com` Host에서만 역할 선택 + `admin/admin` 로그인을
  별도 스키마(`care_demo_1219`)를 쓰는 합성 데이터 FastAPI 백엔드(127.0.0.1:8112)로만
  라우팅한다. 시연 로그인에는 만료 시각이 없고 세션 토큰 만료는 기존 정책을 유지한다.
- 일반 로그인과 실기기 요청은 기존 백엔드로 그대로 전달한다.
- 시연 토큰은 `demo:` 접두사로 표시하며, 이 표시가 있는 요청만 시연 백엔드로 전달한다.
  시연 토큰 경로에서는 실제 위치 업로드·위치 동의 변경·실센서 전송을 차단한다.
- 비밀값(DB URL, 생성한 키/비밀번호)은 로그로 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import secrets
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "telescopefish-backend-v3" / "server"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import v3_web_server as web  # noqa: E402

DEMO_HOST = "hyojasin.onrender.com"
DEMO_SCHEMA = "care_demo_1219"
DEMO_BACKEND_HOST = "127.0.0.1"
DEMO_BACKEND_PORT = 8112
DEMO_BACKEND_URL = f"http://{DEMO_BACKEND_HOST}:{DEMO_BACKEND_PORT}"
DEMO_TOKEN_PREFIX = "demo:"
DEMO_ROLE_ACCOUNTS = {"elder": "elder2", "guardian": "guardian1", "worker": "worker1", "admin": "admin1"}

# 시연 백엔드에서 제거할 실기기 브리지·외부 연동 환경변수
_DISABLED_DEMO_ENV_KEYS = (
    "GPS_BRIDGE_DB",
    "OPENROUTER_API_KEY",
    "AGENT_MODEL",
    "DATA_GO_KR_KEY",
    "VAPID_PUBLIC_KEY",
    "VAPID_PRIVATE_KEY",
    "VAPID_SUBJECT",
    "V3_REFERENCE_MODEL_PYTHON",
    "UNIFIED_DEMO_LOGIN",
    "UNIFIED_DEMO_PASSWORD",
    "LOCAL_UNIFIED_LOGIN",
)
_BEARER_RE = re.compile(r"^Bearer\s+(\S+)$", re.IGNORECASE)
_DEMO_LOCATION_RE = re.compile(r"^/api/v1/elders/\d+/location$")
_DEMO_CONSENT_RE = re.compile(r"^/api/v1/elders/\d+/location-consent$")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_render_environment(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    flag = str(env.get("RENDER", "")).strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    return any(
        str(env.get(name, "")).strip()
        for name in ("RENDER_SERVICE_ID", "RENDER_INSTANCE_ID", "RENDER_EXTERNAL_HOSTNAME")
    )


def demo_gate_allowed(
    host: str,
    environ: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> bool:
    """Render 환경 + 지정 Host일 때만 시연 라우팅을 허용한다(만료 없음)."""
    del now  # 기존 호출 호환용이며 만료 조건은 없다.
    if web._host_name(host) != DEMO_HOST:
        return False
    env = os.environ if environ is None else environ
    external_host = str(env.get("RENDER_EXTERNAL_HOSTNAME", "")).strip()
    if external_host and web._host_name(external_host) != DEMO_HOST:
        return False
    return _is_render_environment(env)


def _login_payload(body: bytes | None) -> dict | None:
    if not body:
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _is_admin_alias(body: bytes | None) -> bool:
    data = _login_payload(body)
    return data is not None and isinstance(data.get("username"), str) and data.get("username") == "admin"


def _has_admin_password(body: bytes | None) -> bool:
    data = _login_payload(body)
    password = data.get("password") if data is not None else None
    return isinstance(password, str) and web._safe_equals(password, "admin")


def demo_login_role(body: bytes | None) -> str | None:
    """`admin/admin` + 유효한 역할의 통합 로그인 본문이면 역할을 반환한다."""
    data = _login_payload(body)
    if data is None:
        return None
    username = data.get("username")
    password = data.get("password")
    role = data.get("role")
    if not isinstance(username, str) or not isinstance(password, str) or not isinstance(role, str):
        return None
    if not (web._safe_equals(username, "admin") and web._safe_equals(password, "admin")):
        return None
    if role not in DEMO_ROLE_ACCOUNTS:
        return None
    return role


def _normalize_request_path(path: str) -> str:
    raw = path
    if raw.startswith(("http://", "https://")):
        raw = urlparse(raw).path
    else:
        raw = raw.split("?", 1)[0].split("#", 1)[0]
    for _ in range(5):
        decoded = unquote(raw)
        if decoded == raw:
            break
        raw = decoded
    raw = re.sub(r"/+", "/", raw.replace("\\", "/"))
    normalized = posixpath.normpath(raw) if raw else "/"
    if normalized == ".":
        normalized = "/"
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return normalized.rstrip("/") or "/"


def _is_demo_write_blocked(method: str, path: str) -> bool:
    """시연 토큰으로 실제 위치·동의·실센서 쓰기 요청을 보내지 못하게 막는다."""
    normalized = _normalize_request_path(path)
    if normalized == "/api/v1/ingest/batch":
        return True
    if method.upper() == "POST" and _DEMO_LOCATION_RE.fullmatch(normalized):
        return True
    return method.upper() == "PUT" and bool(_DEMO_CONSENT_RE.fullmatch(normalized))


def build_demo_env(
    base_environ: Mapping[str, str] | None = None,
    *,
    secret_key: str | None = None,
    demo_password: str | None = None,
    device_keys: str | None = None,
) -> dict[str, str]:
    """시연 백엔드 전용 환경을 만든다. 운영 비밀값은 새 랜덤 값으로 덮어쓴다."""
    env = dict(os.environ if base_environ is None else base_environ)
    for key in _DISABLED_DEMO_ENV_KEYS:
        env.pop(key, None)
    env["CARE_APP_SCHEMA"] = DEMO_SCHEMA
    env["SECRET_KEY"] = secret_key or secrets.token_urlsafe(48)
    env["DEMO_PASSWORD"] = demo_password or secrets.token_urlsafe(24)
    env["DEVICE_KEYS"] = device_keys or (
        f"SL01-L:{secrets.token_urlsafe(24)},SL01-R:{secrets.token_urlsafe(24)}"
    )
    env["REFRESH_PUBLIC_DATA"] = "0"
    env["GPS_BRIDGE_DB"] = ""
    env["DATA_GO_KR_KEY"] = ""
    return env


class DemoRuntime:
    """백그라운드에서 시연 스키마 마이그레이션·시드·백엔드 기동을 준비한다."""

    def __init__(self, base_environ: Mapping[str, str] | None = None) -> None:
        self.env = build_demo_env(base_environ)
        self.demo_password = self.env["DEMO_PASSWORD"]
        self.schema = self.env["CARE_APP_SCHEMA"]
        self.thread: threading.Thread | None = None
        self.process: subprocess.Popen | None = None
        self.error: str | None = None
        self._lock = threading.Lock()

    def _run(self, args: list[str], cwd: Path) -> bool:
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return completed.returncode == 0

    def _prepare(self) -> None:
        try:
            if not self._run(
                [sys.executable, "-m", "app.core.migrate", "--schema", DEMO_SCHEMA],
                SERVER_DIR,
            ):
                self.error = "migrate_failed"
                return
            if not self._run([sys.executable, str(ROOT / "deploy" / "seed_render.py")], ROOT):
                self.error = "seed_failed"
                return
            with self._lock:
                if self.process is not None and self.process.poll() is None:
                    return
                self.process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "app.main:app",
                        "--host",
                        DEMO_BACKEND_HOST,
                        "--port",
                        str(DEMO_BACKEND_PORT),
                    ],
                    cwd=str(SERVER_DIR),
                    env=self.env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            self.error = None
            print("[demo] isolated demo backend starting on 127.0.0.1:8112", flush=True)
        except Exception as exc:  # noqa: BLE001 - safe class name only, never print secrets
            self.error = type(exc).__name__
            print(f"[demo] preparation failed: {self.error}", file=sys.stderr, flush=True)

    def start(self) -> threading.Thread:
        """메인 서버를 막지 않도록 데몬 스레드에서 준비를 시작한다."""
        if self.thread is None:
            self.thread = threading.Thread(target=self._prepare, name="demo-backend-prep", daemon=True)
            self.thread.start()
        return self.thread

    def stop(self) -> None:
        with self._lock:
            proc = self.process
            self.process = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass


def _authorization_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    match = _BEARER_RE.fullmatch(authorization.strip())
    return match.group(1) if match else None


class DemoV3WebHandler(web.V3WebHandler):
    """기존 프록시 핸들러를 확장해 Render 시연 로그인만 격리 백엔드로 보낸다."""

    server_version = "HyojasinV3DemoEntry/1.0"

    def _runtime(self) -> DemoRuntime | None:
        return getattr(self.server, "demo_runtime", None)

    def _forward(
        self,
        base_url: str,
        method: str,
        body: bytes | None,
        *,
        authorization: str | None,
        device_key: str | None = None,
    ) -> tuple[int, bytes, str] | None:
        target = base_url.rstrip("/") + self.path
        request = urllib.request.Request(target, data=body, method=method)
        for header, value in (
            ("Authorization", authorization),
            ("Content-Type", self.headers.get("Content-Type")),
            ("Accept", self.headers.get("Accept")),
        ):
            if value:
                request.add_header(header, value)
        if device_key:
            request.add_header("X-Device-Key", device_key)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return (
                    response.status,
                    response.read(),
                    response.headers.get("Content-Type", "application/json; charset=utf-8"),
                )
        except urllib.error.HTTPError as exc:
            content_type = (
                exc.headers.get("Content-Type", "application/json; charset=utf-8")
                if exc.headers
                else "application/json; charset=utf-8"
            )
            return exc.code, exc.read(), content_type
        except Exception:
            return None

    def _proxy_demo_login(self, role: str) -> None:
        runtime = self._runtime()
        if runtime is None:
            self._json_error(503, "DEMO_LOGIN_UNAVAILABLE", "시연 백엔드를 준비 중입니다. 잠시 후 다시 시도해 주세요.")
            return
        mapped = DEMO_ROLE_ACCOUNTS[role]
        body = json.dumps({"username": mapped, "password": runtime.demo_password}).encode("utf-8")
        result = self._forward(
            DEMO_BACKEND_URL,
            "POST",
            body,
            authorization=None,
        )
        if result is None:
            self._json_error(503, "DEMO_LOGIN_UNAVAILABLE", "시연 백엔드를 준비 중입니다. 잠시 후 다시 시도해 주세요.")
            return
        status, data, content_type = result
        if status != 200:
            self._send(status, data, content_type, {"Cache-Control": "no-store"})
            return
        try:
            payload = json.loads(data.decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError
            token = payload.get("token")
            if not isinstance(token, str) or not token:
                raise ValueError
            payload["token"] = DEMO_TOKEN_PREFIX + token
            response_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            response_type = "application/json; charset=utf-8"
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
            self._json_error(502, "UPSTREAM", "시연 백엔드 응답이 올바르지 않습니다.")
            return
        self._send(status, response_body, response_type, {"Cache-Control": "no-store"})

    def _proxy(self, method: str) -> None:
        length_raw = self.headers.get("Content-Length", "0") or "0"
        try:
            length = int(length_raw)
        except ValueError:
            self._json_error(400, "VALIDATION", "Content-Length가 올바르지 않습니다.")
            return
        if length < 0 or length > web.MAX_PROXY_BODY:
            self._json_error(413, "VALIDATION", "요청 본문이 너무 큽니다.")
            return
        body = self.rfile.read(length) if length else None
        path = _normalize_request_path(self.path)
        host = self.headers.get("Host") or ""
        gate = demo_gate_allowed(host, os.environ)
        authorization = self.headers.get("Authorization")

        if method == "POST" and path == "/api/v1/auth/login":
            role = demo_login_role(body)
            if role is not None and gate:
                self._proxy_demo_login(role)
                return
            # Render/비로컬 호스트의 admin 별칭은 시연 전용이며 운영 로그인으로 넘기지 않는다.
            if _is_admin_alias(body) and (_is_render_environment(os.environ) or not web._is_local_host(host)):
                if not gate:
                    self._json_error(403, "FORBIDDEN", "시연 로그인은 지정된 Render 호스트에서만 사용할 수 있습니다.")
                elif role is None and _has_admin_password(body):
                    self._json_error(400, "VALIDATION", "시연 로그인에는 올바른 역할이 필요합니다.")
                else:
                    self._json_error(401, "UNAUTHORIZED", "아이디 또는 비밀번호가 올바르지 않습니다.")
                return

        token = _authorization_token(authorization)
        if token is not None and token.startswith(DEMO_TOKEN_PREFIX):
            if not gate:
                self._json_error(401, "UNAUTHORIZED", "시연 로그인을 사용할 수 없습니다.")
                return
            raw_token = token[len(DEMO_TOKEN_PREFIX):]
            if not raw_token:
                self._json_error(401, "UNAUTHORIZED", "인증 토큰이 유효하지 않습니다.")
                return
            if _is_demo_write_blocked(method, path):
                self._json_error(403, "FORBIDDEN", "시연 모드에서는 위치 전송·동의 변경·실센서 전송을 사용할 수 없습니다.")
                return
            result = self._forward(
                DEMO_BACKEND_URL,
                method,
                body,
                authorization=f"Bearer {raw_token}",
            )
            if result is None:
                self._json_error(503, "DEMO_LOGIN_UNAVAILABLE", "시연 백엔드를 준비 중입니다. 잠시 후 다시 시도해 주세요.")
                return
            status, data, content_type = result
            self._send(status, data, content_type, {"Cache-Control": "no-store"})
            return

        # 일반 로그인/일반 토큰/실기기 요청은 기존 서버 동작을 유지한다.
        if method == "POST" and path == "/api/v1/auth/login":
            if not _is_render_environment(os.environ):
                body, demo_error = self._unified_login_rewrite(body)
                if demo_error:
                    self._json_error(503, "DEMO_LOGIN_UNAVAILABLE", demo_error)
                    return
        device_key = None
        if method == "POST" and path == "/api/v1/ingest/batch":
            device_key = self.headers.get("X-Device-Key")
        result = self._forward(web.BACKEND_URL, method, body, authorization=authorization, device_key=device_key)
        if result is None:
            self._json_error(502, "UPSTREAM", "신규 백엔드에 연결할 수 없습니다. 백엔드가 실행 중인지 확인해 주세요.")
            return
        status, data, content_type = result
        self._send(status, data, content_type, {"Cache-Control": "no-store"})


class DemoV3WebServer(web.V3WebServer):
    def __init__(self, *args, demo_runtime: DemoRuntime | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.demo_runtime = demo_runtime

    def server_close(self) -> None:
        runtime = getattr(self, "demo_runtime", None)
        if runtime is not None:
            runtime.stop()
        super().server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="효자신 v3 시연 엔트리포인트")
    parser.add_argument("--host", default=os.environ.get("V3_WEB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("V3_WEB_PORT", "8100")))
    parser.add_argument("--backend", default=web.BACKEND_URL)
    args = parser.parse_args(argv)
    web.BACKEND_URL = args.backend.rstrip("/")

    runtime: DemoRuntime | None = None
    if _is_render_environment(os.environ):
        runtime = DemoRuntime(os.environ)
        runtime.start()

    server = DemoV3WebServer((args.host, args.port), DemoV3WebHandler, demo_runtime=runtime)
    print(
        f"Hyojasin v3 demo entry: http://{args.host}:{args.port}  "
        f"(main /api/* -> {web.BACKEND_URL}, demo login enabled)",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
