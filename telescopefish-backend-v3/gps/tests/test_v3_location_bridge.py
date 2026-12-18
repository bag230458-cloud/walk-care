#!/usr/bin/env python3
"""8014 실제 phone 위치 → v3 위치 브리지를 가짜 v3 HTTP 서버로 시험한다(실제 v3/DB 아님)."""
import io
import json
import logging
import re
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from v3_location_bridge import LocationBridge  # noqa: E402


class FakeV3:
    def __init__(self) -> None:
        self.calls = []
        self.consent = None
        self.locations = []
        self.valid_token = "test-token"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, payload):
                raw = json.dumps(payload).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

            def _body(self):
                n = int(self.headers.get("Content-Length", "0")); return json.loads(self.rfile.read(n).decode()) if n else {}

            def _auth(self):
                return self.headers.get("Authorization") == "Bearer " + outer.valid_token

            def do_POST(self):  # noqa: N802
                body = self._body()
                if self.path == "/api/v1/auth/login":
                    if body.get("username") == "admin1" and body.get("password") == "fake-password":
                        outer.calls.append(("login",)); self._send(200, {"token": outer.valid_token}); return
                    self._send(401, {"error": {"code": "UNAUTHORIZED", "message": "bad login"}}); return
                outer.calls.append(("POST", self.path, body))
                if not self._auth():
                    self._send(401, {"error": {"code": "UNAUTHORIZED", "message": "no token"}}); return
                if self.path == "/api/v1/elders/9/location":
                    outer.locations.append(body); self._send(200, {"ok": True, "source": "phone"}); return
                self._send(404, {"error": {"code": "NOT_FOUND", "message": "no"}})

            def do_PUT(self):  # noqa: N802
                body = self._body(); outer.calls.append(("PUT", self.path, body))
                if not self._auth():
                    self._send(401, {"error": {"code": "UNAUTHORIZED", "message": "no token"}}); return
                if self.path == "/api/v1/elders/9/location-consent":
                    outer.consent = body.get("granted"); self._send(200, {"location": outer.consent}); return
                self._send(404, {"error": {"code": "NOT_FOUND", "message": "no"}})

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()


class V3LocationBridgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="loc-bridge-")
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "gps.db"
        con = sqlite3.connect(self.db)
        con.executescript(
            "CREATE TABLE consents(id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, scope TEXT, granted INTEGER, changed_at_ms INTEGER);"
            "CREATE TABLE locations(id INTEGER PRIMARY KEY AUTOINCREMENT, elder_id INTEGER, lat REAL, lng REAL, accuracy_m REAL, source TEXT, captured_at_ms INTEGER, expires_at_ms INTEGER);"
        )
        con.commit(); con.close()
        self.fake = FakeV3()

    def tearDown(self) -> None:
        self.fake.close(); self.tmp.cleanup()

    def _sql(self, sql, params=()):
        con = sqlite3.connect(self.db); con.execute(sql, params); con.commit(); con.close()

    def _bridge(self):
        log_stream = io.StringIO()
        logger = logging.getLogger("v3_location_bridge")
        logger.handlers = [logging.StreamHandler(log_stream)]
        logger.setLevel(logging.INFO)
        b = LocationBridge(self.db, f"http://127.0.0.1:{self.fake.port}/api/v1", 9, "admin1", "fake-password", self.dir / "state.json")
        return b, log_stream

    def test_synthetic_never_forwarded_real_phone_once_and_withdraw(self) -> None:
        # 합성 위치와 합성용 동의는 v3로 절대 가지 않는다.
        self._sql("INSERT INTO consents(elder_id, scope, granted, changed_at_ms) VALUES (9,'location',1,1000)")
        self._sql("INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, expires_at_ms) VALUES (9, 37.5665, 126.9780, 15, 'synthetic', 2000000000000, 2000000900000)")
        b, logs = self._bridge()
        self.assertEqual(b.sync_once()["v3_location_posts"], 0)
        self.assertEqual(self.fake.calls, [])
        self.assertIsNone(self.fake.consent)
        # 실제 phone 위치만 동의 true + 위치 1회 미러링
        self._sql("INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, expires_at_ms) VALUES (9, 37.560001, 126.980002, 18, 'phone', 2000000100000, 2000001000000)")
        result = b.sync_once()
        self.assertEqual(result["consent_true"], 1)
        self.assertEqual(result["v3_location_posts"], 1)
        self.assertTrue(self.fake.consent)
        self.assertEqual(len(self.fake.locations), 1)
        self.assertAlmostEqual(self.fake.locations[0]["lat"], 37.560001)
        self.assertEqual(self.fake.locations[0]["accuracy_m"], 18)
        # 같은 phone 위치를 다시 폴링해도 중복 전송하지 않는다.
        calls_before = len(self.fake.calls)
        self.assertEqual(b.sync_once()["v3_location_posts"], 0)
        self.assertEqual(len(self.fake.calls), calls_before)
        # 새 phone 위치는 동의를 다시 켜지 않고 위치만 추가
        self._sql("INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, expires_at_ms) VALUES (9, 37.560003, 126.980004, 20, 'phone', 2000000200000, 2000001100000)")
        result = b.sync_once()
        self.assertEqual(result["v3_location_posts"], 1)
        self.assertEqual(len(self.fake.locations), 2)
        # 8014 동의 철회 → v3 동의 false 미러링
        self._sql("INSERT INTO consents(elder_id, scope, granted, changed_at_ms) VALUES (9,'location',0,3000)")
        self._sql("DELETE FROM locations WHERE elder_id=9")
        result = b.sync_once()
        self.assertEqual(result["consent_false"], 1)
        self.assertFalse(self.fake.consent)
        # 재동의 + 새 phone 위치 → 동의 true 다시 켜고 위치 전송
        self._sql("INSERT INTO consents(elder_id, scope, granted, changed_at_ms) VALUES (9,'location',1,4000)")
        self._sql("INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, expires_at_ms) VALUES (9, 37.560005, 126.980006, 12, 'phone', 2000000300000, 2000001200000)")
        result = b.sync_once()
        self.assertEqual(result["consent_true"], 1)
        self.assertEqual(result["v3_location_posts"], 1)
        self.assertTrue(self.fake.consent)
        self.assertEqual(len(self.fake.locations), 3)
        text = logs.getvalue()
        for forbidden in ("37.560001", "126.980002", "fake-password", "test-token"):
            self.assertNotIn(forbidden, text)
        state_text = (self.dir / "state.json").read_text(encoding="utf-8")
        self.assertNotIn('"lat"', state_text)
        self.assertNotIn('"lng"', state_text)

    def test_401_relogin_once(self) -> None:
        self._sql("INSERT INTO consents(elder_id, scope, granted, changed_at_ms) VALUES (9,'location',1,1000)")
        self._sql("INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, expires_at_ms) VALUES (9, 37.56, 126.98, 10, 'phone', 2000000100000, 2000001000000)")
        b, _ = self._bridge()
        b.login()
        self.fake.valid_token = "rotated-token"  # 기존 토큰 무효화 → 401 후 재로그인 필요
        result = b.sync_once()
        self.assertEqual(result["v3_location_posts"], 1)
        self.assertEqual(sum(1 for c in self.fake.calls if c[0] == "login"), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
