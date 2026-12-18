#!/usr/bin/env python3
"""Tests for the Render demo entrypoint.

Uses fake values and in-process mock upstreams only; no real env files, DB, or keys.
Run: python -m unittest deploy/test_demo_entry.py -v
"""
from __future__ import annotations

import contextlib
import http.client
import io
import json
import os
import sys
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_DIR = Path(__file__).resolve().parent
for path in (str(ROOT), str(DEPLOY_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import demo_entry  # noqa: E402
import v3_web_server as web  # noqa: E402

BEFORE = datetime(2026, 12, 18, 22, 53, 0, tzinfo=timezone.utc)
AT_EXPIRY = datetime(2026, 12, 18, 22, 54, 0, tzinfo=timezone.utc)
AFTER = datetime(2026, 12, 18, 22, 54, 1, tzinfo=timezone.utc)
DEMO_HOST = "hyojasin.onrender.com"
FAKE_DB_URL = "postgresql://fake_user:fake_pw@127.0.0.1:1/fake_db"


def _json_body(**data: object) -> bytes:
    return json.dumps(data).encode("utf-8")


class GateAndEnvTests(unittest.TestCase):
    def test_server_and_handler_inherit_existing_classes(self) -> None:
        self.assertTrue(issubclass(demo_entry.DemoV3WebServer, web.V3WebServer))
        self.assertTrue(issubclass(demo_entry.DemoV3WebHandler, web.V3WebHandler))

    def test_gate_allows_only_render_expected_host_without_expiry(self) -> None:
        self.assertFalse(hasattr(demo_entry, "DEMO_EXPIRES_AT"))
        render = {"RENDER": "true"}
        for moment in (BEFORE, AT_EXPIRY, AFTER, datetime(2035, 1, 1, tzinfo=timezone.utc)):
            self.assertTrue(demo_entry.demo_gate_allowed(DEMO_HOST, render, moment))
            self.assertTrue(demo_entry.demo_gate_allowed(f"{DEMO_HOST}:443", render, moment))
        self.assertFalse(demo_entry.demo_gate_allowed("other.onrender.com", render, AFTER))
        self.assertFalse(demo_entry.demo_gate_allowed("localhost:8100", render, AFTER))
        self.assertFalse(demo_entry.demo_gate_allowed(DEMO_HOST, {}, AFTER))
        self.assertFalse(demo_entry.demo_gate_allowed(DEMO_HOST, {"RENDER": "false"}, AFTER))
        self.assertFalse(
            demo_entry.demo_gate_allowed(
                DEMO_HOST, {"RENDER": "true", "RENDER_EXTERNAL_HOSTNAME": "other.onrender.com"}, AFTER
            )
        )

    def test_demo_login_role_detection(self) -> None:
        for role in demo_entry.DEMO_ROLE_ACCOUNTS:
            self.assertEqual(
                demo_entry.demo_login_role(_json_body(username="admin", password="admin", role=role)),
                role,
            )
        for body in (
            _json_body(username="admin", password="wrong", role="worker"),
            _json_body(username="worker1", password="admin", role="worker"),
            _json_body(username="admin", password="admin", role="unknown"),
            _json_body(username="admin", password="admin"),
            b"not-json",
            None,
        ):
            self.assertIsNone(demo_entry.demo_login_role(body))

    def test_login_helpers_handle_korean_wrong_input_without_type_error(self) -> None:
        for body in (
            _json_body(username="admin", password="한글비밀번호", role="worker"),
            _json_body(username="관리자", password="admin", role="worker"),
            _json_body(username="관리자", password="한글비밀번호", role="worker"),
        ):
            self.assertIsNone(demo_entry.demo_login_role(body))
        self.assertFalse(demo_entry._has_admin_password(_json_body(username="admin", password="한글비밀번호")))
        self.assertFalse(demo_entry._has_admin_password(_json_body(username="admin", password="관리자")))

    def test_build_demo_env_isolated_schema_random_secrets_and_disabled_externals(self) -> None:
        base = {
            "DATABASE_URL": FAKE_DB_URL,
            "MIGRATION_DATABASE_URL": FAKE_DB_URL,
            "SECRET_KEY": "FAKE_PROD_SECRET",
            "DEMO_PASSWORD": "FAKE_PROD_PASSWORD",
            "DEVICE_KEYS": "SL01-L:FAKE_LEFT,SL01-R:FAKE_RIGHT",
            "OPENROUTER_API_KEY": "FAKE_LLM_KEY",
            "AGENT_MODEL": "fake-model",
            "DATA_GO_KR_KEY": "FAKE_DATA_KEY",
            "GPS_BRIDGE_DB": "/tmp/fake-bridge.sqlite",
            "REFRESH_PUBLIC_DATA": "1",
            "VAPID_PRIVATE_KEY": "FAKE_VAPID",
            "SCHEMA_MIGRATIONS_TEST": "keep",
        }
        first = demo_entry.build_demo_env(base)
        second = demo_entry.build_demo_env(base)

        self.assertEqual(first["CARE_APP_SCHEMA"], "care_demo_1219")
        self.assertEqual(first["DATABASE_URL"], FAKE_DB_URL)
        self.assertEqual(first["MIGRATION_DATABASE_URL"], FAKE_DB_URL)
        for key in ("SECRET_KEY", "DEMO_PASSWORD", "DEVICE_KEYS"):
            self.assertTrue(first[key])
            self.assertNotEqual(first[key], base[key])
            self.assertNotEqual(first[key], second[key])
        self.assertIn("SL01-L:", first["DEVICE_KEYS"])
        self.assertIn("SL01-R:", first["DEVICE_KEYS"])
        for key in ("OPENROUTER_API_KEY", "AGENT_MODEL", "DATA_GO_KR_KEY", "GPS_BRIDGE_DB", "VAPID_PRIVATE_KEY"):
            self.assertFalse(first.get(key))
        self.assertEqual(first["REFRESH_PUBLIC_DATA"], "0")

    def test_prepare_reuses_migrate_and_seed_and_starts_demo_uvicorn(self) -> None:
        runtime = demo_entry.DemoRuntime({"DATABASE_URL": FAKE_DB_URL, "RENDER": "true"})
        calls: list[list[str]] = []

        def fake_run(args, **kwargs):
            calls.append(args)
            self.assertEqual(kwargs["env"]["CARE_APP_SCHEMA"], "care_demo_1219")
            self.assertEqual(kwargs["env"]["SECRET_KEY"], runtime.env["SECRET_KEY"])
            return SimpleNamespace(returncode=0)

        popen_calls: list[dict] = []

        def fake_popen(args, **kwargs):
            popen_calls.append({"args": args, "kwargs": kwargs})
            return SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda timeout=5: 0)

        with patch.object(demo_entry.subprocess, "run", side_effect=fake_run), patch.object(
            demo_entry.subprocess, "Popen", side_effect=fake_popen
        ):
            runtime._prepare()

        self.assertIsNone(runtime.error)
        self.assertEqual(len(calls), 2)
        self.assertIn("app.core.migrate", calls[0])
        self.assertEqual(calls[0][calls[0].index("--schema") + 1], "care_demo_1219")
        self.assertTrue(calls[1][1].endswith("seed_render.py"))
        self.assertEqual(len(popen_calls), 1)
        uvicorn_args = popen_calls[0]["args"]
        self.assertIn("uvicorn", uvicorn_args)
        self.assertEqual(uvicorn_args[uvicorn_args.index("--host") + 1], "127.0.0.1")
        self.assertEqual(uvicorn_args[uvicorn_args.index("--port") + 1], "8112")
        self.assertEqual(popen_calls[0]["kwargs"]["env"], runtime.env)

    def test_main_starts_demo_runtime_on_render_without_expiry(self) -> None:
        started: list[object] = []

        class FakeRuntime:
            def __init__(self, env):
                started.append(env)

            def start(self) -> None:
                pass

        class FakeServer:
            def __init__(self, addr, handler, demo_runtime=None):
                self.demo_runtime = demo_runtime

            def serve_forever(self) -> None:
                raise KeyboardInterrupt

            def server_close(self) -> None:
                pass

        old_backend = web.BACKEND_URL
        output = io.StringIO()
        try:
            with patch.dict(os.environ, {"RENDER": "true"}, clear=True), patch.object(
                demo_entry, "DemoRuntime", FakeRuntime
            ), patch.object(demo_entry, "DemoV3WebServer", FakeServer), patch.object(
                demo_entry, "_utcnow", return_value=AFTER
            ), contextlib.redirect_stdout(output):
                self.assertEqual(demo_entry.main(["--backend", "http://127.0.0.1:1"]), 0)
        finally:
            web.BACKEND_URL = old_backend
        self.assertEqual(len(started), 1)
        self.assertNotIn("admin/admin", output.getvalue())

    def test_start_runs_preparation_in_daemon_background_thread(self) -> None:
        runtime = demo_entry.DemoRuntime({"DATABASE_URL": FAKE_DB_URL})
        entered = threading.Event()
        release = threading.Event()

        def blocking_prepare() -> None:
            entered.set()
            release.wait(timeout=2)

        with patch.object(runtime, "_prepare", side_effect=blocking_prepare):
            thread = runtime.start()
            self.assertTrue(thread.daemon)
            self.assertTrue(entered.wait(timeout=1))
            release.set()
            thread.join(timeout=2)
        self.assertFalse(thread.is_alive())


class _MockBackend(BaseHTTPRequestHandler):
    received: list[dict] = []
    expected_password: str = ""

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        pass

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b""
        entry = {
            "method": self.command,
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "device_key": self.headers.get("X-Device-Key"),
            "body": raw.decode("utf-8") if raw else None,
        }
        type(self).received.append(entry)
        status = 200
        if self.path == "/api/v1/auth/login" and self.command == "POST":
            data = json.loads(raw.decode("utf-8")) if raw else {}
            if type(self) is _DemoBackend:
                role = {
                    "elder2": "elder",
                    "guardian1": "guardian",
                    "worker1": "worker",
                    "admin1": "admin",
                }.get(data.get("username"))
                if role is None or data.get("password") != type(self).expected_password:
                    status = 401
                    payload = {"error": {"code": "UNAUTHORIZED", "message": "no", "detail": {}}}
                else:
                    payload = {
                        "token": "raw-demo-token.sig",
                        "role": role,
                        "user_id": 1,
                        "elder_id": 2,
                        "backend": "demo",
                    }
            else:
                payload = {
                    "token": "main-token.sig",
                    "role": "worker",
                    "user_id": 1,
                    "elder_id": None,
                    "backend": "main",
                }
        else:
            payload = {"backend": type(self).kind, "path": self.path}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _handle  # noqa: N815
    do_POST = _handle  # noqa: N815
    do_PATCH = _handle  # noqa: N815
    do_PUT = _handle  # noqa: N815
    do_DELETE = _handle  # noqa: N815


class _MainBackend(_MockBackend):
    kind = "main"


class _DemoBackend(_MockBackend):
    kind = "demo"


class ProxyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main_backend = ThreadingHTTPServer(("127.0.0.1", 0), _MainBackend)
        cls.demo_backend = ThreadingHTTPServer(("127.0.0.1", 0), _DemoBackend)
        cls.main_thread = threading.Thread(target=cls.main_backend.serve_forever, daemon=True)
        cls.demo_thread = threading.Thread(target=cls.demo_backend.serve_forever, daemon=True)
        cls.main_thread.start()
        cls.demo_thread.start()
        _MainBackend.received = []
        _DemoBackend.received = []

        cls.old_main_url = web.BACKEND_URL
        cls.old_demo_url = demo_entry.DEMO_BACKEND_URL
        web.BACKEND_URL = f"http://127.0.0.1:{cls.main_backend.server_address[1]}"
        demo_entry.DEMO_BACKEND_URL = f"http://127.0.0.1:{cls.demo_backend.server_address[1]}"

        cls.runtime = demo_entry.DemoRuntime({"DATABASE_URL": FAKE_DB_URL})
        _DemoBackend.expected_password = cls.runtime.demo_password
        cls.proxy = demo_entry.DemoV3WebServer(
            ("127.0.0.1", 0), demo_entry.DemoV3WebHandler, demo_runtime=cls.runtime
        )
        cls.proxy_thread = threading.Thread(target=cls.proxy.serve_forever, daemon=True)
        cls.proxy_thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proxy.shutdown()
        cls.proxy.server_close()
        cls.main_backend.shutdown()
        cls.main_backend.server_close()
        cls.demo_backend.shutdown()
        cls.demo_backend.server_close()
        web.BACKEND_URL = cls.old_main_url
        demo_entry.DEMO_BACKEND_URL = cls.old_demo_url

    def setUp(self) -> None:
        _MainBackend.received.clear()
        _DemoBackend.received.clear()

    @contextlib.contextmanager
    def _gate(self, *, render: bool = True, now: datetime = AFTER, extra: dict[str, str] | None = None):
        env = {"RENDER": "true"} if render else {}
        if extra:
            env.update(extra)
        with patch.dict(os.environ, env, clear=True), patch.object(
            demo_entry, "_utcnow", return_value=now
        ):
            yield

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        host: str = DEMO_HOST,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_address[1], timeout=5)
        try:
            request_headers = {"Host": host}
            if body is not None:
                request_headers["Content-Type"] = "application/json"
            if headers:
                request_headers.update(headers)
            conn.request(method, path, body=body, headers=request_headers)
            response = conn.getresponse()
            data = response.read()
            parsed = json.loads(data.decode("utf-8")) if data else {}
            return response.status, parsed
        finally:
            conn.close()

    def test_demo_admin_login_routes_to_demo_backend_and_marks_token(self) -> None:
        with self._gate():
            for role, account in demo_entry.DEMO_ROLE_ACCOUNTS.items():
                status, data = self._request(
                    "POST",
                    "/api/v1/auth/login",
                    body=_json_body(username="admin", password="admin", role=role),
                )
                self.assertEqual(status, 200, data)
                self.assertEqual(data["role"], role)
                self.assertTrue(data["token"].startswith(demo_entry.DEMO_TOKEN_PREFIX))
                self.assertEqual(data["token"], demo_entry.DEMO_TOKEN_PREFIX + "raw-demo-token.sig")
                self.assertEqual(_MainBackend.received, [])
                sent = _DemoBackend.received[-1]
                self.assertEqual(sent["path"], "/api/v1/auth/login")
                self.assertEqual(
                    json.loads(sent["body"]),
                    {"username": account, "password": self.runtime.demo_password},
                )
                self.assertNotEqual(json.loads(sent["body"])["password"], "admin")

    def test_marked_demo_token_only_forwarded_to_demo_without_marker(self) -> None:
        with self._gate():
            status, data = self._request(
                "GET",
                "/api/v1/me",
                headers={"Authorization": "Bearer demo:raw.demo.token"},
            )
        self.assertEqual(status, 200, data)
        self.assertEqual(data["backend"], "demo")
        self.assertEqual(_MainBackend.received, [])
        sent = _DemoBackend.received[-1]
        self.assertEqual(sent["authorization"], "Bearer raw.demo.token")

    def test_normal_login_unmarked_token_and_device_request_stay_on_main(self) -> None:
        with self._gate():
            status, data = self._request(
                "POST",
                "/api/v1/auth/login",
                body=_json_body(username="worker1", password="not-admin"),
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(json.loads(_MainBackend.received[-1]["body"]), {"username": "worker1", "password": "not-admin"})
            self.assertEqual(_DemoBackend.received, [])

            status, data = self._request(
                "GET", "/api/v1/me", headers={"Authorization": "Bearer main.token.sig"}
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(_MainBackend.received[-1]["authorization"], "Bearer main.token.sig")
            self.assertEqual(_DemoBackend.received, [])

            status, data = self._request(
                "POST",
                "/api/v1/ingest/batch",
                body=_json_body(device_id="SL01-L"),
                headers={"X-Device-Key": "fake-device-key"},
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(_MainBackend.received[-1]["device_key"], "fake-device-key")
            self.assertEqual(_DemoBackend.received, [])

            # Unmarked demo token must never reach demo backend.
            status, data = self._request(
                "GET", "/api/v1/me", headers={"Authorization": "Bearer raw-demo-token.sig"}
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(_DemoBackend.received, [])

    def test_admin_admin_rejected_for_bad_host_or_role_without_main_fallback(self) -> None:
        for gate_kwargs, host in (
            ({"render": True, "now": AFTER}, "other.onrender.com"),
            ({"render": False, "now": AFTER}, DEMO_HOST),
            ({"render": True, "now": AFTER, "extra": {"RENDER_EXTERNAL_HOSTNAME": "other.onrender.com"}}, DEMO_HOST),
        ):
            with self.subTest(gate=gate_kwargs, host=host), self._gate(**gate_kwargs):
                _MainBackend.received.clear()
                _DemoBackend.received.clear()
                status, data = self._request(
                    "POST",
                    "/api/v1/auth/login",
                    body=_json_body(username="admin", password="admin", role="worker"),
                    host=host,
                )
                self.assertEqual(status, 403, data)
                self.assertEqual(data["error"]["code"], "FORBIDDEN")
                self.assertEqual(_MainBackend.received, [])
                self.assertEqual(_DemoBackend.received, [])

        with self._gate(now=AFTER):
            for body in (
                _json_body(username="admin", password="admin"),
                _json_body(username="admin", password="admin", role="unknown"),
                _json_body(username="admin", password="admin", role=["worker"]),
            ):
                _MainBackend.received.clear()
                _DemoBackend.received.clear()
                status, data = self._request("POST", "/api/v1/auth/login", body=body)
                self.assertEqual(status, 400, data)
                self.assertEqual(data["error"]["code"], "VALIDATION")
                self.assertEqual(_MainBackend.received, [])
                self.assertEqual(_DemoBackend.received, [])

    def test_korean_wrong_login_returns_auth_error_without_type_error(self) -> None:
        with self._gate(now=AFTER):
            _MainBackend.received.clear()
            _DemoBackend.received.clear()
            status, data = self._request(
                "POST",
                "/api/v1/auth/login",
                body=_json_body(username="admin", password="한글비밀번호", role="worker"),
            )
            self.assertEqual(status, 401, data)
            self.assertEqual(data["error"]["code"], "UNAUTHORIZED")
            self.assertEqual(_MainBackend.received, [])
            self.assertEqual(_DemoBackend.received, [])

    def test_render_admin_alias_with_strong_password_rejected_not_sent_to_main(self) -> None:
        env = {
            "RENDER": "true",
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": "FAKE_STRONG_COMMON_PW_1234",
            "DEMO_PASSWORD": "FAKE_ACTUAL_PW_5678",
            "LOCAL_UNIFIED_LOGIN": "1",
        }
        with patch.dict(os.environ, env, clear=True), patch.object(demo_entry, "_utcnow", return_value=AFTER):
            _MainBackend.received.clear()
            _DemoBackend.received.clear()
            for body in (
                _json_body(username="admin", password="FAKE_STRONG_COMMON_PW_1234", role="worker"),
                _json_body(username="admin", password="FAKE_ACTUAL_PW_5678", role="worker"),
                _json_body(username="admin", password="wrong", role="worker"),
            ):
                status, data = self._request("POST", "/api/v1/auth/login", body=body)
                self.assertEqual(status, 401, data)
                self.assertEqual(data["error"]["code"], "UNAUTHORIZED")
            self.assertEqual(_MainBackend.received, [])
            self.assertEqual(_DemoBackend.received, [])

    def test_demo_token_blocks_real_location_consent_and_sensor_writes(self) -> None:
        with self._gate(now=AFTER):
            for method, path, body in (
                ("POST", "/api/v1/elders/2/location", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/elders/2/location/", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/elders/2/%6cocation", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/elders/%32/location", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/elders/2%2Flocation", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/./elders/2/location", _json_body(lat=37.5, lng=127.0)),
                ("POST", "/api/v1/x/../elders/2/location", _json_body(lat=37.5, lng=127.0)),
                ("PUT", "/api/v1/elders/2/location-consent", _json_body(granted=True)),
                ("PUT", "/api/v1/elders/2/location%2Dconsent", _json_body(granted=True)),
                ("POST", "/api/v1/ingest/batch", _json_body(device_id="SL01-L")),
                ("POST", "/api/v1/ingest/batch/", _json_body(device_id="SL01-L")),
                ("POST", "/api/v1/ingest/%62atch", _json_body(device_id="SL01-L")),
                ("POST", "//api/v1/ingest/batch", _json_body(device_id="SL01-L")),
            ):
                _MainBackend.received.clear()
                _DemoBackend.received.clear()
                status, data = self._request(
                    method,
                    path,
                    body=body,
                    headers={"Authorization": "Bearer demo:raw.demo.token", "X-Device-Key": "fake-device-key"},
                )
                self.assertEqual(status, 403, data)
                self.assertEqual(data["error"]["code"], "FORBIDDEN")
                self.assertEqual(_MainBackend.received, [])
                self.assertEqual(_DemoBackend.received, [])

            status, data = self._request(
                "GET",
                "/api/v1/elders/2/location",
                headers={"Authorization": "Bearer demo:raw.demo.token"},
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "demo")
            self.assertEqual(_MainBackend.received, [])

    def test_local_admin_alias_and_quick_login_keep_existing_main_rewrite(self) -> None:
        env = {"LOCAL_UNIFIED_LOGIN": "1", "DEMO_PASSWORD": "FAKE_LOCAL_DEMO_PW"}
        with patch.dict(os.environ, env, clear=True):
            status, data = self._request(
                "POST",
                "/api/v1/auth/login",
                body=_json_body(username="admin", password="admin", role="worker"),
                host="localhost:8100",
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(
                json.loads(_MainBackend.received[-1]["body"]),
                {"username": "worker1", "password": "FAKE_LOCAL_DEMO_PW"},
            )
            self.assertEqual(_DemoBackend.received, [])

            _MainBackend.received.clear()
            status, data = self._request(
                "POST",
                "/api/v1/auth/login",
                body=_json_body(username="elder2", local_demo=True),
                host="127.0.0.1:8100",
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["backend"], "main")
            self.assertEqual(
                json.loads(_MainBackend.received[-1]["body"]),
                {"username": "elder2", "password": "FAKE_LOCAL_DEMO_PW"},
            )
            self.assertEqual(_DemoBackend.received, [])

    def test_outside_gate_existing_demo_session_blocked(self) -> None:
        for gate_kwargs, host in (
            ({"render": True, "now": AFTER}, "other.onrender.com"),
            ({"render": False, "now": AFTER}, DEMO_HOST),
        ):
            with self.subTest(gate=gate_kwargs, host=host), self._gate(**gate_kwargs):
                _MainBackend.received.clear()
                _DemoBackend.received.clear()
                status, data = self._request(
                    "GET",
                    "/api/v1/me",
                    headers={"Authorization": "Bearer demo:raw.demo.token"},
                    host=host,
                )
                self.assertEqual(status, 401, data)
                self.assertEqual(data["error"]["code"], "UNAUTHORIZED")
                self.assertEqual(_MainBackend.received, [])
                self.assertEqual(_DemoBackend.received, [])

    def test_demo_unavailable_returns_503_without_falling_back_to_main(self) -> None:
        with self._gate(), patch.object(demo_entry, "DEMO_BACKEND_URL", "http://127.0.0.1:1"):
            status, data = self._request(
                "POST",
                "/api/v1/auth/login",
                body=_json_body(username="admin", password="admin", role="worker"),
            )
        self.assertEqual(status, 503, data)
        self.assertEqual(data["error"]["code"], "DEMO_LOGIN_UNAVAILABLE")
        self.assertEqual(_MainBackend.received, [])
        self.assertEqual(_DemoBackend.received, [])

        _MainBackend.received.clear()
        _DemoBackend.received.clear()
        with self._gate(), patch.object(demo_entry, "DEMO_BACKEND_URL", "http://127.0.0.1:1"):
            status, data = self._request(
                "GET",
                "/api/v1/me",
                headers={"Authorization": "Bearer demo:raw.demo.token"},
            )
        self.assertEqual(status, 503, data)
        self.assertEqual(_MainBackend.received, [])


if __name__ == "__main__":
    unittest.main()
