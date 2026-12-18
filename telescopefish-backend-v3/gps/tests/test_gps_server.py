#!/usr/bin/env python3
"""독립 GPS+슬리퍼 수신 시험 서버의 HTTP 계약·동의·연결·프라이버시 시험.

실제 핫스팹·실제 iPhone/Android·실제 ESP32가 아니라 로컬 HTTP 시험이다.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server.py"
DEVICE_KEY = "local-test-key"
PERSONAL_LAT = 37.566512
PERSONAL_LNG = 126.978034


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_z(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).isoformat().replace("+00:00", "Z")


def batch(device_id: str, side: str, seq: int = 1, boot: int = 123456, clock: str = "ntp", t0_ms: int | None = None,
          samples: int = 50, key: str = DEVICE_KEY, bad_hz: bool = False) -> dict:
    if t0_ms is None:
        # 50Hz 1초 묶음: 마지막 샘플이 대략 1초 전이 되도록 t0를 잡는다.
        t0_ms = now_ms() - 1000 if clock == "ntp" else 1_000_000
    rows = []
    for i in range(samples):
        t = i * 20
        row = [t, 78, -21, 4052, 6, -20, 4, 1830, 240] if i % 3 else [t, None, None, None, None, None, None, 1902, 260]
        rows.append(row)
    return {
        "body": {
            "device_id": device_id, "side": side, "fw": "1.0.0", "boot": boot, "hz": 49 if bad_hz else 50, "seq": seq,
            "t0_ms": t0_ms, "clock": clock, "rssi": -61, "samples": rows, "events": [], "minute": None, "alert": None,
        },
        "key": key,
    }


class ServerProcess:
    def __init__(self, *extra_args: str, env_keys: str | None = None) -> None:
        self.port = free_port()
        self.tmp = tempfile.TemporaryDirectory(prefix="gps-test-")
        self.db = str(Path(self.tmp.name) / "gps.db")
        self.log_path = Path(self.tmp.name) / "server.log"
        args = [
            sys.executable, str(SERVER), "--port", str(self.port), "--db", self.db,
            "--pairings", "SL01:9",
            "--allow-synthetic", "--allow-insecure-phone-location", *extra_args,
        ]
        env = None
        if env_keys is None:
            args += ["--device-keys", f"SL01-L:{DEVICE_KEY},SL01-R:{DEVICE_KEY}"]
        else:
            env = dict(os.environ)
            env["DEVICE_KEYS"] = env_keys
        self.log = open(self.log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT, text=True, env=env)
        self.base = f"http://127.0.0.1:{self.port}"
        deadline = time.time() + 8
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(self.base + "/api/v1/health", timeout=1) as res:
                    if res.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("gps test server did not start: " + self.log_path.read_text(encoding="utf-8", errors="replace"))

    def request(self, method: str, path: str, payload: dict | None = None, headers: dict | None = None) -> tuple[int, dict, str]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req_headers = {"Content-Type": "application/json"} if payload is not None else {}
        if headers:
            req_headers.update(headers)
        req = urllib.request.Request(self.base + path, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                raw = res.read().decode("utf-8")
                return res.status, json.loads(raw), raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw), raw

    def post_batch(self, item: dict) -> tuple[int, dict, str]:
        return self.request("POST", "/api/v1/ingest/batch", item["body"], {"X-Device-Key": item["key"]})

    def close(self) -> None:
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
        self.log.close()
        self.logs = self.log_path.read_text(encoding="utf-8", errors="replace")
        self.tmp.cleanup()


class GpsServerContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = ServerProcess("--sensor-fresh-s", "30", "--location-live-fresh-s", "30", "--location-ttl-s", "900")

    @classmethod
    def tearDownClass(cls) -> None:
        logs = cls.srv.log_path.read_text(encoding="utf-8", errors="replace")
        cls.srv.close()
        # 로그에 개인 좌표·기기 키가 없어야 한다.
        for forbidden in (str(PERSONAL_LAT), str(PERSONAL_LNG), DEVICE_KEY, "X-Device-Key"):
            if forbidden in logs:
                raise AssertionError(f"privacy leak in server log: {forbidden}")
        cls.logs = logs

    def test_01_config_and_static_page(self) -> None:
        status, data, _ = self.srv.request("GET", "/api/v1/gps/config")
        self.assertEqual(status, 200)
        self.assertEqual(data["default_elder_id"], 9)
        self.assertEqual(data["elders"]["9"]["devices"], ["SL01-L", "SL01-R"])
        self.assertNotIn(DEVICE_KEY, json.dumps(data))
        self.assertEqual(self.srv.request("GET", "/api/v1/health")[1]["port"], self.srv.port)
        with urllib.request.urlopen(self.srv.base + "/", timeout=5) as res:
            html = res.read().decode("utf-8")
            self.assertIn("스마트폰 위치", html)
            self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertIn("no-store", res.headers.get("Cache-Control", ""))
            self.assertIn("default-src 'self'", res.headers.get("Content-Security-Policy", ""))
        with urllib.request.urlopen(self.srv.base + "/app.js", timeout=5) as res:
            js = res.read().decode("utf-8")
            self.assertNotIn("console.log", js)

    def test_02_ingest_auth_validation_duplicate_and_side(self) -> None:
        self.assertEqual(self.srv.post_batch(batch("SL01-L", "L", key="wrong"))[0], 401)
        self.assertEqual(self.srv.post_batch(batch("SL01-L", "L", bad_hz=True))[0], 400)
        self.assertEqual(self.srv.post_batch(batch("SL01-L", "R"))[0], 400)  # side mismatch
        b1 = batch("SL01-L", "L", seq=1, t0_ms=now_ms() - 1000)
        st, d, _ = self.srv.post_batch(b1)
        self.assertEqual(st, 200)
        self.assertTrue(d["stored"])
        self.assertFalse(d["duplicate"])
        st, d, _ = self.srv.post_batch(b1)
        self.assertEqual(st, 200)
        self.assertTrue(d["duplicate"])
        b2 = batch("SL01-R", "R", seq=1, t0_ms=now_ms() - 1000)
        st, d, _ = self.srv.post_batch(b2)
        self.assertEqual(st, 200)
        self.assertFalse(d["duplicate"])
        st, status, raw = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(st, 200)
        self.assertEqual(status["sensors"]["L"]["seq"], 1)
        self.assertEqual(status["sensors"]["R"]["seq"], 1)
        self.assertTrue(status["sensors"]["L"]["rate_ok"])
        self.assertEqual(status["sensors"]["L"]["duplicates"], 1)
        self.assertEqual(status["link"]["state"], "no_consent")

    def test_03_consent_collection_accuracy_and_link(self) -> None:
        # 동의 전에는 위치 저장 거부
        payload = {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 12, "captured_at": iso_z(now_ms()), "source": "phone"}
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location", payload)
        self.assertEqual(st, 403)
        self.assertEqual(d["error"]["code"], "CONSENT_REQUIRED")
        # 동의만 하고 수집 시작 전에도 거부
        st, d, _ = self.srv.request("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": True})
        self.assertEqual(st, 200)
        self.assertTrue(d["granted"])
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location", payload)
        self.assertEqual(st, 409)
        self.assertEqual(d["error"]["code"], "COLLECTION_STOPPED")
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location/collection", {"active": True})
        self.assertEqual(st, 200)
        # 정확도 저하 거부
        st, d, raw = self.srv.request("POST", "/api/v1/elders/9/location", {**payload, "accuracy_m": 250})
        self.assertEqual(st, 422)
        self.assertEqual(d["error"]["code"], "ACCURACY_TOO_LOW")
        self.assertNotIn("lat", json.dumps(d))
        # 오래된 측정값 거부
        old = iso_z(now_ms() - 10 * 60 * 1000)
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location", {**payload, "captured_at": old})
        self.assertEqual(st, 400)
        self.assertEqual(d["error"]["code"], "STALE_LOCATION_FIX")
        # 정상 위치 저장. 응답에 좌표가 없어야 한다.
        for item in (batch("SL01-L", "L", seq=2, t0_ms=now_ms() - 1000), batch("SL01-R", "R", seq=2, t0_ms=now_ms() - 1000)):
            self.assertEqual(self.srv.post_batch(item)[0], 200)
        st, d, raw = self.srv.request("POST", "/api/v1/elders/9/location", payload)
        self.assertEqual(st, 200)
        self.assertTrue(d["ok"])
        self.assertNotIn("lat", d)
        self.assertNotIn("lng", d)
        self.assertNotIn(str(PERSONAL_LAT), raw)
        self.assertNotIn(str(PERSONAL_LNG), raw)
        # 상태 응답에는 개인 좌표가 없고 연결 상태가 linked 여야 한다.
        st, status, raw = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(st, 200)
        self.assertEqual(status["link"]["state"], "linked")
        self.assertTrue(status["link"]["linked"])
        self.assertEqual(status["link"]["location_basis"], "consented_location")
        self.assertTrue(status["location"]["fresh"])
        self.assertIsNotNone(status["link"]["time_skew_ms"]["L"])
        self.assertIsNotNone(status["link"]["time_skew_ms"]["R"])
        self.assertNotIn(str(PERSONAL_LAT), raw)
        self.assertNotIn(str(PERSONAL_LNG), raw)
        self.assertNotIn('"lat"', raw)
        self.assertNotIn('"lng"', raw)
        # 합성 위치는 허용 플래그가 있을 때만 source synthetic으로 저장된다.
        st, d, raw = self.srv.request("POST", "/api/v1/elders/9/location", {**payload, "source": "synthetic", "accuracy_m": 15})
        self.assertEqual(st, 200)
        self.assertEqual(d["source"], "synthetic")
        self.assertNotIn(str(PERSONAL_LAT), raw)
        st, status, _ = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(status["location"]["source"], "synthetic")
        self.assertEqual(status["link"]["location_basis"], "synthetic_test")
        self.assertFalse(status["link"]["recommendation_location_ready"])
        st, nearby_syn, _ = self.srv.request("GET", "/api/v1/places/nearby?elder_id=9&radius_m=1500")
        self.assertEqual(nearby_syn["location_basis"], "synthetic_test")
        self.assertTrue(nearby_syn["test_only"])
        self.assertGreater(nearby_syn["count"], 0)
        st, ctx_syn, raw_ctx = self.srv.request("GET", "/api/v1/gps/recommendation-context?elder_id=9")
        self.assertEqual(ctx_syn["location_basis"], "none")
        self.assertFalse(ctx_syn["location_ready"])
        self.assertTrue(ctx_syn["synthetic_location_excluded"])
        self.assertEqual(ctx_syn["facilities"], [])
        # 다음 시험을 위해 실제 위치(phone)로 되돌린다.
        st, d, raw = self.srv.request("POST", "/api/v1/elders/9/location", payload)
        self.assertEqual(st, 200)
        st, status, _ = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(status["location"]["source"], "phone")
        self.assertEqual(status["link"]["location_basis"], "consented_location")
        self.assertTrue(status["link"]["recommendation_location_ready"])

    def test_04_nearby_and_recommendation_context(self) -> None:
        st, nearby, raw = self.srv.request("GET", "/api/v1/places/nearby?elder_id=9&radius_m=1500")
        self.assertEqual(st, 200)
        self.assertEqual(nearby["location_basis"], "consented_location")
        self.assertGreater(nearby["count"], 0)
        self.assertTrue(all(item["distance_m"] <= 1500 for item in nearby["items"]))
        self.assertEqual(nearby["items"], sorted(nearby["items"], key=lambda x: (x["distance_m"], str(x["name"]))))
        self.assertNotIn(str(PERSONAL_LAT), raw)
        st, ctx, raw = self.srv.request("GET", "/api/v1/gps/recommendation-context?elder_id=9")
        self.assertEqual(st, 200)
        self.assertEqual(ctx["location_basis"], "consented_location")
        self.assertTrue(ctx["location_ready"])
        self.assertGreater(len(ctx["facilities"]), 0)
        self.assertNotIn('"lat"', raw)
        self.assertNotIn('"lng"', raw)
        self.assertNotIn(str(PERSONAL_LAT), raw)
        self.assertNotIn(str(PERSONAL_LNG), raw)
        self.assertIn("LLM", ctx["privacy"])

    def test_05_stop_and_withdraw_purges_location(self) -> None:
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location/collection", {"active": False})
        self.assertEqual(st, 200)
        st, status, _ = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(status["link"]["state"], "paused")
        self.assertTrue(status["location"]["valid_for_recommendation"])  # 동의+유효 위치는 추천에 쓸 수 있음
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location", {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 10, "captured_at": iso_z(now_ms()), "source": "phone"})
        self.assertEqual(st, 409)
        # 철회: 저장 위치 즉시 삭제, 수집 중단, 추천 기준 없음
        st, d, _ = self.srv.request("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": False})
        self.assertEqual(st, 200)
        st, status, raw = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertFalse(status["consent"]["granted"])
        self.assertFalse(status["collection"]["active"])
        self.assertFalse(status["location"]["has_location"])
        self.assertEqual(status["link"]["state"], "no_consent")
        self.assertEqual(status["link"]["location_basis"], "none")
        st, ctx, _ = self.srv.request("GET", "/api/v1/gps/recommendation-context?elder_id=9")
        self.assertEqual(ctx["location_basis"], "none")
        self.assertEqual(ctx["facilities"], [])
        # 재동의해도 이전 위치는 남아 있지 않다.
        self.srv.request("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": True})
        st, status, _ = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertFalse(status["location"]["has_location"])
        self.srv.request("POST", "/api/v1/elders/9/location/collection", {"active": True})

    def test_06_keepalive_auth_error_then_valid(self) -> None:
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        try:
            bad = batch("SL01-L", "L", seq=77, key="wrong")
            conn.request("POST", "/api/v1/ingest/batch", json.dumps(bad["body"]).encode(), {"Content-Type": "application/json", "X-Device-Key": bad["key"]})
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 401)
            good = batch("SL01-L", "L", seq=77)
            conn.request("POST", "/api/v1/ingest/batch", json.dumps(good["body"]).encode(), {"Content-Type": "application/json", "X-Device-Key": good["key"]})
            r = conn.getresponse()
            payload = json.loads(r.read().decode())
            self.assertEqual(r.status, 200)
            self.assertTrue(payload["stored"])
            self.assertFalse(payload["duplicate"])
        finally:
            conn.close()

    def test_07_uptime_clock_skew_basis(self) -> None:
        for side, dev in (("L", "SL01-L"), ("R", "SL01-R")):
            self.assertEqual(self.srv.post_batch(batch(dev, side, seq=90, clock="uptime", t0_ms=1_000_000))[0], 200)
        self.srv.request("POST", "/api/v1/elders/9/location/collection", {"active": True})
        st, d, _ = self.srv.request("POST", "/api/v1/elders/9/location", {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 10, "captured_at": iso_z(now_ms()), "source": "phone"})
        self.assertEqual(st, 200)
        st, status, _ = self.srv.request("GET", "/api/v1/gps/status?elder_id=9")
        self.assertEqual(status["sensors"]["L"]["time_basis"], "receive_time_est")
        self.assertEqual(status["sensors"]["R"]["time_basis"], "receive_time_est")
        self.assertIsNotNone(status["link"]["time_skew_ms"]["L"])
        self.assertIsNotNone(status["link"]["time_skew_ms"]["R"])


class GpsSecurePhoneAndSyntheticIsolationTest(unittest.TestCase):
    def test_http_phone_rejected_and_synthetic_not_recommended(self) -> None:
        port = free_port()
        tmp = tempfile.TemporaryDirectory(prefix="gps-secure-")
        log = open(Path(tmp.name) / "server.log", "w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--port", str(port), "--db", str(Path(tmp.name) / "gps.db"), "--allow-synthetic"],
            stdout=log, stderr=subprocess.STDOUT, text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    urllib.request.urlopen(base + "/api/v1/health", timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.1)
            def req(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
                obj = urllib.request.Request(base + path, data=None if payload is None else json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method=method)
                try:
                    with urllib.request.urlopen(obj, timeout=5) as res:
                        return res.status, json.loads(res.read().decode())
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode())
            req("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": True})
            req("POST", "/api/v1/elders/9/location/collection", {"active": True})
            phone = {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 10, "captured_at": iso_z(now_ms()), "source": "phone"}
            st, d = req("POST", "/api/v1/elders/9/location", phone)
            self.assertEqual(st, 403)
            self.assertEqual(d["error"]["code"], "SECURE_REQUIRED")
            st, d = req("POST", "/api/v1/elders/9/location", {**phone, "source": "synthetic"})
            self.assertEqual(st, 200)
            self.assertEqual(d["source"], "synthetic")
            st, status = req("GET", "/api/v1/gps/status?elder_id=9")
            self.assertEqual(status["location"]["source"], "synthetic")
            self.assertEqual(status["link"]["location_basis"], "synthetic_test")
            self.assertFalse(status["link"]["recommendation_location_ready"])
            st, ctx = req("GET", "/api/v1/gps/recommendation-context?elder_id=9")
            self.assertEqual(ctx["location_basis"], "none")
            self.assertFalse(ctx["location_ready"])
            self.assertTrue(ctx["synthetic_location_excluded"])
            self.assertEqual(ctx["facilities"], [])
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            log.close()
            tmp.cleanup()


class GpsStaleAndNoSyntheticTest(unittest.TestCase):
    def test_stale_location_and_synthetic_disabled(self) -> None:
        srv = ServerProcess("--sensor-fresh-s", "30", "--location-live-fresh-s", "0.4", "--location-ttl-s", "0.9")
        # --allow-synthetic 없이도 실행되도록 ServerProcess 기본 인자를 잠시 무시할 수 없으므로,
        # 여기서는 합성 허용 서버로 stale만 확인한다. 합성 비활성은 별도 프로세스로 확인한다.
        try:
            now = now_ms()
            for dev, side, seq in (("SL01-L", "L", 1), ("SL01-R", "R", 1)):
                self.assertEqual(srv.post_batch(batch(dev, side, seq=seq, t0_ms=now - 1000))[0], 200)
            srv.request("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": True})
            srv.request("POST", "/api/v1/elders/9/location/collection", {"active": True})
            st, d, _ = srv.request("POST", "/api/v1/elders/9/location", {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 10, "captured_at": iso_z(now_ms()), "source": "phone"})
            self.assertEqual(st, 200)
            st, status, _ = srv.request("GET", "/api/v1/gps/status?elder_id=9")
            self.assertEqual(status["link"]["state"], "linked")
            time.sleep(0.5)
            st, status, _ = srv.request("GET", "/api/v1/gps/status?elder_id=9")
            self.assertTrue(status["location"]["stale"])
            self.assertFalse(status["location"]["fresh"])
            self.assertEqual(status["link"]["state"], "location_stale")
            time.sleep(0.5)
            st, status, _ = srv.request("GET", "/api/v1/gps/status?elder_id=9")
            self.assertTrue(status["location"]["expired"])
            self.assertFalse(status["location"]["valid_for_recommendation"])
            self.assertEqual(status["link"]["location_basis"], "none")
            st, ctx, _ = srv.request("GET", "/api/v1/gps/recommendation-context?elder_id=9")
            self.assertEqual(ctx["location_basis"], "none")
        finally:
            srv.close()

    def test_synthetic_disabled_rejected(self) -> None:
        # 기본 ServerProcess는 --allow-synthetic를 넣는다. 별도 프로세스로 플래그 없는 서버를 띄운다.
        port = free_port()
        tmp = tempfile.TemporaryDirectory(prefix="gps-nosyn-")
        log = open(Path(tmp.name) / "server.log", "w", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--port", str(port), "--db", str(Path(tmp.name) / "gps.db")],
            stdout=log, stderr=subprocess.STDOUT, text=True,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    urllib.request.urlopen(base + "/api/v1/health", timeout=1).read()
                    break
                except Exception:
                    time.sleep(0.1)
            def req(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
                req_obj = urllib.request.Request(base + path, data=None if payload is None else json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method=method)
                try:
                    with urllib.request.urlopen(req_obj, timeout=5) as res:
                        return res.status, json.loads(res.read().decode())
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode())
            req("PUT", "/api/v1/elders/9/consent", {"scope": "location", "granted": True})
            req("POST", "/api/v1/elders/9/location/collection", {"active": True})
            st, d = req("POST", "/api/v1/elders/9/location", {"lat": PERSONAL_LAT, "lng": PERSONAL_LNG, "accuracy_m": 10, "captured_at": iso_z(now_ms()), "source": "synthetic"})
            self.assertEqual(st, 403)
            self.assertEqual(d["error"]["code"], "SYNTHETIC_DISABLED")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
            log.close()
            tmp.cleanup()

    def test_env_device_keys_used_when_flag_omitted(self) -> None:
        left_key, right_key = "env-left-test", "env-right-test"
        srv = ServerProcess(env_keys=f"SL01-L:{left_key},SL01-R:{right_key}")
        try:
            st, d, _ = srv.post_batch(batch("SL01-L", "L", seq=1, key="wrong"))
            self.assertEqual(st, 401)
            st, d, _ = srv.post_batch(batch("SL01-L", "L", seq=1, key=left_key))
            self.assertEqual(st, 200)
            self.assertTrue(d["stored"])
            st, d, _ = srv.post_batch(batch("SL01-R", "R", seq=1, key=right_key))
            self.assertEqual(st, 200)
            self.assertTrue(d["stored"])
        finally:
            srv.close()
        self.assertNotIn(left_key, srv.logs)
        self.assertNotIn(right_key, srv.logs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
