#!/usr/bin/env python3
"""8014 GPS 시험 DB의 '실제 phone 위치'만 8101 v3 위치 API로 미러링하는 로컬 브리지.

- 8101 v3는 127.0.0.1 루프백에만 바인딩되어 있어도 동작한다(브리지가 같은 노트북에서 호출).
- 합성 위치(source='synthetic')와 합성 전용 동의는 v3로 보내지 않는다.
- 실제 phone 위치가 처음 들어올 때만 v3 위치 동의를 true로 맞추고, 8014에서 동의가 철회되면
  브리지가 켜 둔 v3 동의도 false로 되돌린다(스냅샷 삭제).
- 비밀번호·토큰·좌표는 로그·상태 파일에 남기지 않는다.
- 실행 예:
    source v3_runtime/env.sh
    .venv/bin/python telescopefish-backend-v3/gps/tools/v3_location_bridge.py --once
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

LOGGER = logging.getLogger("v3_location_bridge")


class V3Error(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class LocationBridge:
    def __init__(self, db_path: Path, v3_url: str, elder_id: int, admin_user: str, password: str,
                 state_path: Path, timeout_s: float = 5.0) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.v3_url = v3_url.rstrip("/")
        self.elder_id = int(elder_id)
        self.admin_user = admin_user
        self._password = password
        self.state_path = Path(state_path)
        self.timeout_s = timeout_s
        self._token: str | None = None
        self.state = {"last_phone_location_id": 0, "v3_consent_latched": False, "updated_at_ms": None}
        if self.state_path.is_file():
            try:
                loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.state["last_phone_location_id"] = int(loaded.get("last_phone_location_id", 0))
                self.state["v3_consent_latched"] = bool(loaded.get("v3_consent_latched", False))
            except Exception:
                LOGGER.warning("state file unreadable; starting from 0")

    def _save_state(self) -> None:
        self.state["updated_at_ms"] = int(time.time() * 1000)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _http(self, method: str, path: str, payload: dict | None = None, auth: bool = True) -> dict:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"} if payload is not None else {}
        if auth and self._token:
            headers["Authorization"] = "Bearer " + self._token
        req = urllib.request.Request(self.v3_url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as res:
                raw = res.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            code, message = "HTTP_" + str(exc.code), "v3 request failed"
            try:
                body = json.loads(exc.read().decode("utf-8"))
                err = body.get("error") or {}
                code = err.get("code") or code
                message = err.get("message") or message
            except Exception:
                pass
            raise V3Error(exc.code, str(code), str(message)) from None
        except Exception:
            raise V3Error(0, "CONNECTION_ERROR", "v3에 연결할 수 없습니다") from None

    def login(self) -> None:
        if not self._password:
            raise V3Error(0, "NO_PASSWORD", "DEMO_PASSWORD 환경변수가 필요합니다")
        body = self._http("POST", "/auth/login", {"username": self.admin_user, "password": self._password}, auth=False)
        token = body.get("token")
        if not token:
            raise V3Error(0, "NO_TOKEN", "로그인 응답에 토큰이 없습니다")
        self._token = str(token)

    def _authed(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self._token:
            self.login()
        try:
            return self._http(method, path, payload, auth=True)
        except V3Error as exc:
            if exc.status != 401:
                raise
            self._token = None
            self.login()
            return self._http(method, path, payload, auth=True)

    def _read_trial_state(self) -> tuple[bool, list[sqlite3.Row]]:
        con = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            consent = con.execute(
                "SELECT granted FROM consents WHERE elder_id=? AND scope='location' ORDER BY changed_at_ms DESC, id DESC LIMIT 1",
                (self.elder_id,),
            ).fetchone()
            granted = bool(consent and consent["granted"])
            rows = con.execute(
                "SELECT id, lat, lng, accuracy_m, captured_at_ms FROM locations "
                "WHERE elder_id=? AND source='phone' AND id>? ORDER BY id",
                (self.elder_id, int(self.state["last_phone_location_id"])),
            ).fetchall()
            return granted, rows
        finally:
            con.close()

    def sync_once(self) -> dict:
        result = {"phone_locations": 0, "v3_location_posts": 0, "consent_true": 0, "consent_false": 0, "errors": 0}
        if not self.db_path.is_file():
            return result
        granted, rows = self._read_trial_state()

        # 8014에서 동의를 철회하면 브리지가 v3에 켜 둔 동의도 철회한다(합성 전용 동의는 건드리지 않음).
        if not granted and self.state["v3_consent_latched"]:
            try:
                self._authed("PUT", f"/elders/{self.elder_id}/location-consent", {"granted": False})
                self.state["v3_consent_latched"] = False
                self._save_state()
                result["consent_false"] += 1
                LOGGER.info("v3 location consent withdrawn (mirrored)")
            except V3Error as exc:
                result["errors"] += 1
                LOGGER.warning("v3 consent-false failed: %s", exc.code)
            return result

        if not granted or not rows:
            return result

        for row in rows:
            loc_id = int(row["id"])
            result["phone_locations"] += 1
            try:
                if not self.state["v3_consent_latched"]:
                    self._authed("PUT", f"/elders/{self.elder_id}/location-consent", {"granted": True})
                    self.state["v3_consent_latched"] = True
                    self._save_state()
                    result["consent_true"] += 1
                captured = datetime.fromtimestamp(int(row["captured_at_ms"]) / 1000.0, timezone.utc).isoformat()
                payload = {
                    "lat": float(row["lat"]), "lng": float(row["lng"]),
                    "accuracy_m": int(round(float(row["accuracy_m"]))), "captured_at": captured,
                }
                self._authed("POST", f"/elders/{self.elder_id}/location", payload)
                result["v3_location_posts"] += 1
                LOGGER.info("real phone location mirrored to v3 (8014_location_id=%s)", loc_id)
            except V3Error as exc:
                result["errors"] += 1
                # 좌표·토큰은 로그에 남기지 않는다.
                LOGGER.warning("v3 location mirror rejected 8014_location_id=%s code=%s", loc_id, exc.code)
            finally:
                self.state["last_phone_location_id"] = loc_id
                self._save_state()
        return result


def main(argv: list[str] | None = None) -> int:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="8014 실제 phone 위치 → 8101 v3 위치 API 로컬 브리지")
    ap.add_argument("--db", default=str(here.parent / "var" / "gps_test.db"))
    ap.add_argument("--v3-url", default="http://127.0.0.1:8101/api/v1")
    ap.add_argument("--elder-id", type=int, default=9)
    ap.add_argument("--admin-user", default="admin1")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--state-file", default=str(here.parent / "var" / "location_bridge_state.json"))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO), format="[v3-location-bridge] %(levelname)s %(message)s")
    password = os.environ.get("DEMO_PASSWORD", "")
    if not password:
        LOGGER.error("DEMO_PASSWORD 환경변수가 없습니다. v3_runtime/env.sh를 source한 뒤 실행하세요")
        return 2
    bridge = LocationBridge(Path(args.db), args.v3_url, args.elder_id, args.admin_user, password, Path(args.state_file))
    if args.once:
        result = bridge.sync_once()
        print(json.dumps(result, ensure_ascii=False))
        return 0
    while True:
        try:
            bridge.sync_once()
        except Exception as exc:  # 상세에 자격증명·좌표가 없도록 예외 종류만 남긴다.
            LOGGER.warning("bridge loop error: %s", type(exc).__name__)
        time.sleep(max(0.2, args.interval))


if __name__ == "__main__":
    raise SystemExit(main())
