#!/usr/bin/env python3
"""Regression tests for demo unified login (local admin/admin + public strong password).

Uses only fake values and an in-process mock upstream; no real env files, DB, or keys.
Run: python -m unittest deploy/test_unified_login.py -v
"""
from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import v3_web_server as web  # noqa: E402

FAKE_ACTUAL = "FAKE_ACTUAL_PW_9f3a2b"
FAKE_COMMON = "FAKE_COMMON_DEMO_PW_7c1e9a"
FAKE_WRONG = "FAKE_WRONG_PW_000000"
ROLE_ACCOUNTS = {"elder": "elder2", "guardian": "guardian1", "worker": "worker1", "admin": "admin1"}


def _body(**data) -> bytes:
    return json.dumps(data).encode("utf-8")


def _parse(body: bytes) -> dict:
    return json.loads(body.decode("utf-8"))


class RewriteTests(unittest.TestCase):
    def test_local_admin_admin_maps_all_roles_on_local_hosts(self) -> None:
        env = {"LOCAL_UNIFIED_LOGIN": "1", "DEMO_PASSWORD": FAKE_ACTUAL}
        for host in ("127.0.0.1:8100", "localhost:8100", "[::1]:8100"):
            for role, account in ROLE_ACCOUNTS.items():
                original = _body(username="admin", password="admin", role=role)
                rewritten, error = web.rewrite_unified_login(original, host, env)
                self.assertIsNone(error)
                self.assertEqual(_parse(rewritten), {"username": account, "password": FAKE_ACTUAL})

    def test_local_admin_admin_not_rewritten_on_public_host(self) -> None:
        env = {"LOCAL_UNIFIED_LOGIN": "1", "DEMO_PASSWORD": FAKE_ACTUAL}
        original = _body(username="admin", password="admin", role="worker")
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, original)

    def test_local_quick_login_only_on_local_host(self) -> None:
        env = {"LOCAL_UNIFIED_LOGIN": "1", "DEMO_PASSWORD": FAKE_ACTUAL}
        original = _body(username="worker1", local_demo=True)
        rewritten, error = web.rewrite_unified_login(original, "localhost:8100", env)
        self.assertIsNone(error)
        self.assertEqual(_parse(rewritten), {"username": "worker1", "password": FAKE_ACTUAL})
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, original)

    def test_public_strong_password_maps_all_roles(self) -> None:
        env = {
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        for role, account in ROLE_ACCOUNTS.items():
            original = _body(username="admin", password=FAKE_COMMON, role=role)
            rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
            self.assertIsNone(error)
            self.assertEqual(_parse(rewritten), {"username": account, "password": FAKE_ACTUAL})

    def test_public_admin_admin_is_never_accepted(self) -> None:
        env = {
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        original = _body(username="admin", password="admin", role="worker")
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, original)

        # Even when the fallback DEMO_PASSWORD is strong, admin/admin stays rejected.
        fallback_env = {"UNIFIED_DEMO_LOGIN": "1", "DEMO_PASSWORD": FAKE_COMMON}
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", fallback_env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, original)

    def test_public_wrong_password_is_not_rewritten(self) -> None:
        env = {
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        original = _body(username="admin", password=FAKE_WRONG, role="worker")
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, original)

    def test_public_disabled_does_not_rewrite(self) -> None:
        original = _body(username="admin", password=FAKE_COMMON, role="worker")
        for env in (
            {"DEMO_PASSWORD": FAKE_ACTUAL},
            {"UNIFIED_DEMO_LOGIN": "0", "UNIFIED_DEMO_PASSWORD": FAKE_COMMON, "DEMO_PASSWORD": FAKE_ACTUAL},
        ):
            rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
            self.assertIsNone(error)
            self.assertEqual(rewritten, original)

    def test_public_falls_back_to_demo_password_when_dedicated_not_set(self) -> None:
        env = {"UNIFIED_DEMO_LOGIN": "1", "DEMO_PASSWORD": FAKE_COMMON}
        original = _body(username="admin", password=FAKE_COMMON, role="guardian")
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(_parse(rewritten), {"username": "guardian1", "password": FAKE_COMMON})

    def test_public_weak_common_password_returns_safe_error(self) -> None:
        for weak in ("admin", "short", "password", "123456789012"):
            env = {
                "UNIFIED_DEMO_LOGIN": "1",
                "UNIFIED_DEMO_PASSWORD": weak,
                "DEMO_PASSWORD": FAKE_ACTUAL,
            }
            original = _body(username="admin", password=weak, role="worker")
            rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
            self.assertIsNotNone(error)
            self.assertEqual(rewritten, original)
            self.assertNotIn(weak, error)
            self.assertNotIn(FAKE_ACTUAL, error)

    def test_missing_actual_password_returns_safe_error(self) -> None:
        env = {"UNIFIED_DEMO_LOGIN": "1", "UNIFIED_DEMO_PASSWORD": FAKE_COMMON}
        original = _body(username="admin", password=FAKE_COMMON, role="worker")
        rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
        self.assertIsNotNone(error)
        self.assertEqual(rewritten, original)
        self.assertNotIn(FAKE_COMMON, error)

    def test_invalid_role_or_non_admin_is_not_rewritten(self) -> None:
        env = {
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        for original in (
            _body(username="admin", password=FAKE_COMMON, role="unknown"),
            _body(username="admin", password=FAKE_COMMON),
            _body(username="worker1", password=FAKE_COMMON, role="worker"),
            _body(username="admin", password=FAKE_COMMON, role=["worker"]),
        ):
            rewritten, error = web.rewrite_unified_login(original, "hyojasin.onrender.com", env)
            self.assertIsNone(error)
            self.assertEqual(rewritten, original)

    def test_both_modes_on_public_host_still_reject_admin_admin(self) -> None:
        env = {
            "LOCAL_UNIFIED_LOGIN": "1",
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        admin_admin = _body(username="admin", password="admin", role="worker")
        rewritten, error = web.rewrite_unified_login(admin_admin, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(rewritten, admin_admin)
        strong = _body(username="admin", password=FAKE_COMMON, role="worker")
        rewritten, error = web.rewrite_unified_login(strong, "hyojasin.onrender.com", env)
        self.assertIsNone(error)
        self.assertEqual(_parse(rewritten), {"username": "worker1", "password": FAKE_ACTUAL})


class _MockBackend(BaseHTTPRequestHandler):
    received: list[tuple[str, dict]] = []

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        pass

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or "0")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        _MockBackend.received.append((self.path, data))
        valid = data.get("password") == FAKE_ACTUAL and data.get("username") in set(ROLE_ACCOUNTS.values())
        if valid:
            role = {v: k for k, v in ROLE_ACCOUNTS.items()}[data["username"]]
            status, payload = 200, {"token": "fake-token", "role": role, "user_id": 1, "elder_id": None}
        else:
            status, payload = 401, {
                "error": {"code": "UNAUTHORIZED", "message": "아이디나 비밀번호가 맞지 않습니다", "detail": {}}
            }
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ProxyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.backend = ThreadingHTTPServer(("127.0.0.1", 0), _MockBackend)
        cls.backend_thread = threading.Thread(target=cls.backend.serve_forever, daemon=True)
        cls.backend_thread.start()
        old_backend_url = web.BACKEND_URL
        web.BACKEND_URL = f"http://127.0.0.1:{cls.backend.server_address[1]}"
        cls.proxy = web.V3WebServer(("127.0.0.1", 0), web.V3WebHandler)
        cls.proxy_thread = threading.Thread(target=cls.proxy.serve_forever, daemon=True)
        cls.proxy_thread.start()
        cls.old_backend_url = old_backend_url

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proxy.shutdown()
        cls.proxy.server_close()
        cls.backend.shutdown()
        cls.backend.server_close()
        web.BACKEND_URL = cls.old_backend_url

    def setUp(self) -> None:
        _MockBackend.received.clear()

    def _post_login(self, payload: dict, host: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.proxy.server_address[1], timeout=5)
        try:
            conn.request(
                "POST",
                "/api/v1/auth/login",
                body=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Host": host},
            )
            response = conn.getresponse()
            return response.status, json.loads(response.read().decode("utf-8"))
        finally:
            conn.close()

    def test_public_proxy_maps_roles_and_rejects_admin_admin(self) -> None:
        env = {
            "UNIFIED_DEMO_LOGIN": "1",
            "UNIFIED_DEMO_PASSWORD": FAKE_COMMON,
            "DEMO_PASSWORD": FAKE_ACTUAL,
        }
        with patch.dict(os.environ, env, clear=True):
            for role, account in ROLE_ACCOUNTS.items():
                status, data = self._post_login(
                    {"username": "admin", "password": FAKE_COMMON, "role": role}, "hyojasin.onrender.com"
                )
                self.assertEqual(status, 200, data)
                self.assertEqual(data["role"], role)
                self.assertEqual(_MockBackend.received[-1][1], {"username": account, "password": FAKE_ACTUAL})

            status, data = self._post_login(
                {"username": "admin", "password": "admin", "role": "worker"}, "hyojasin.onrender.com"
            )
            self.assertEqual(status, 401)
            self.assertEqual(data["error"]["code"], "UNAUTHORIZED")
            self.assertEqual(_MockBackend.received[-1][1], {"username": "admin", "password": "admin", "role": "worker"})

            status, _ = self._post_login(
                {"username": "admin", "password": FAKE_WRONG, "role": "worker"}, "hyojasin.onrender.com"
            )
            self.assertEqual(status, 401)

    def test_local_proxy_accepts_admin_admin_only_on_localhost(self) -> None:
        env = {"LOCAL_UNIFIED_LOGIN": "1", "DEMO_PASSWORD": FAKE_ACTUAL}
        with patch.dict(os.environ, env, clear=True):
            status, data = self._post_login(
                {"username": "admin", "password": "admin", "role": "worker"}, "localhost:8100"
            )
            self.assertEqual(status, 200, data)
            self.assertEqual(data["role"], "worker")
            self.assertEqual(_MockBackend.received[-1][1], {"username": "worker1", "password": FAKE_ACTUAL})

            status, _ = self._post_login(
                {"username": "admin", "password": "admin", "role": "worker"}, "hyojasin.onrender.com"
            )
            self.assertEqual(status, 401)

    def test_public_disabled_returns_401_for_admin_login(self) -> None:
        env = {"DEMO_PASSWORD": FAKE_ACTUAL}
        with patch.dict(os.environ, env, clear=True):
            status, _ = self._post_login(
                {"username": "admin", "password": FAKE_COMMON, "role": "worker"}, "hyojasin.onrender.com"
            )
            self.assertEqual(status, 401)


if __name__ == "__main__":
    unittest.main()
