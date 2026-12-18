#!/usr/bin/env python3
"""스마트폰 GPS + 양발 슬리퍼 수신 독립 시험 서버 (기본 포트 8014).

- 기존 발표용 웹(8000), telescopefish-backend-v3/server, AI 모델은 수정하지 않는다.
- 표준 라이브러리만 사용한다. 센서 배치는 `POST /api/v1/ingest/batch`(v3 수신 명세)로 받고,
  스마트폰 위치는 `POST /api/v1/elders/{id}/location`으로 받는다.
- 위치 좌표는 SQLite에만 저장하고 응답·로그·추천 컨텍스트에 개인 좌표를 다시 내보내지 않는다.
- 실제 서비스 인증이 아닌 로컬 시험 환경이다. 같은 네트워크의 시험용으로만 사용한다.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import sqlite3
import ssl
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
V3_ROOT = ROOT.parent
WEB_DIR = ROOT / "web"
PLACES_PATH = V3_ROOT / "data" / "place-samples.json"
DEFAULT_DB = ROOT / "var" / "gps_test.db"

KST = timezone(timedelta(hours=9))
EVENT_TYPES = {"heel_strike", "ball_load", "toe_off"}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_kst(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000.0, KST).isoformat(timespec="seconds")


# ------------------------------------------------------------------ config
class Config:
    def __init__(self, args: argparse.Namespace) -> None:
        self.port = args.port
        self.https_port = args.https_port
        self.tls_cert = args.tls_cert
        self.tls_key = args.tls_key
        self.db_path = Path(args.db).expanduser().resolve()
        self.allow_synthetic = bool(args.allow_synthetic)
        self.allow_insecure_phone_location = bool(args.allow_insecure_phone_location)
        self.max_accuracy_m = float(args.max_accuracy_m)
        self.location_live_fresh_s = float(args.location_live_fresh_s)
        self.sensor_fresh_s = float(args.sensor_fresh_s)
        self.location_ttl_s = float(args.location_ttl_s)
        self.max_fix_age_s = float(args.max_fix_age_s)
        self.min_send_interval_ms = int(args.min_send_interval_ms)
        raw_device_keys = args.device_keys or os.environ.get("DEVICE_KEYS") or "SL01-L:local-test-key,SL01-R:local-test-key"
        self.device_keys = parse_device_keys(raw_device_keys)
        self.pairings = parse_pairings(args.pairings)
        self.elder_dongs = parse_elder_dongs(args.elder_dongs)
        self.elder_ids = sorted(set(self.pairings.values()))
        self.default_elder_id = args.default_elder if args.default_elder in self.elder_ids else (
            self.elder_ids[0] if self.elder_ids else 9
        )
        self.places = load_places()


def parse_device_keys(raw: str) -> dict[str, tuple[str, str]]:
    result: dict[str, tuple[str, str]] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" not in item:
            raise SystemExit("DEVICE_KEYS 형식이 잘못되었습니다(예: SL01-L:key,SL01-R:key)")
        device_id, key = item.split(":", 1)
        device_id = device_id.strip()
        key = key.strip()
        if not key or not (device_id.endswith("-L") or device_id.endswith("-R")):
            raise SystemExit("DEVICE_KEYS의 기기 이름은 -L 또는 -R로 끝나야 하고 키는 비어 있으면 안 됩니다")
        result[device_id] = (device_id[-1], key)
    return result


def parse_pairings(raw: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" not in item:
            raise SystemExit("PAIRINGS 형식이 잘못되었습니다(예: SL01:9)")
        code, elder = item.split(":", 1)
        code = code.strip()
        elder = int(elder.strip())
        if not re.fullmatch(r"[A-Za-z0-9_-]+", code) or elder < 1:
            raise SystemExit("PAIRINGS의 연결 코드 또는 대상자 번호가 잘못되었습니다")
        result[code] = elder
    return result


def parse_elder_dongs(raw: str) -> dict[int, str]:
    result: dict[int, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item or ":" not in item:
            continue
        elder, dong = item.split(":", 1)
        result[int(elder.strip())] = dong.strip()
    return result


def load_places() -> dict:
    try:
        data = json.loads(PLACES_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # pragma: no cover - 파일 누락 시 명확히 알림
        print(f"[gps-test] WARN place samples not loaded: {type(exc).__name__}", flush=True)
        return {"meals": [], "dong_centers": {}}
    return {"meals": data.get("meals") or [], "dong_centers": data.get("dong_centers") or {}}


# ------------------------------------------------------------------ validation helpers
def hhmmss_to_ms(value) -> int | None:
    """epoch ms(int/float) 또는 ISO 8601 문자열을 epoch ms로 바꾼다."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 1_000_000_000_000 else None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            return None
        return int(dt.timestamp() * 1000)
    return None


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def validate_batch(body: dict) -> tuple[str | None, dict | None]:
    """v3 POST /ingest/batch 계약의 핵심 제약. 통과하면 (None, summary), 아니면 (message, None)."""
    required = ["device_id", "side", "fw", "boot", "hz", "seq", "t0_ms", "clock", "samples", "events", "minute", "alert"]
    for key in required:
        if key not in body:
            return f"missing field: {key}", None
    if not isinstance(body["device_id"], str) or not body["device_id"]:
        return "device_id must be non-empty string", None
    if body["side"] not in ("L", "R"):
        return "side must be L or R", None
    if not isinstance(body["fw"], str) or not body["fw"]:
        return "fw must be non-empty string", None
    if body["hz"] != 50:
        return "hz must be 50", None
    if not isinstance(body["boot"], int) or isinstance(body["boot"], bool) or not 0 <= body["boot"] <= 2**32 - 1:
        return "boot must be uint32", None
    if not isinstance(body["seq"], int) or isinstance(body["seq"], bool) or body["seq"] < 1:
        return "seq must be >= 1", None
    if not isinstance(body["t0_ms"], int) or isinstance(body["t0_ms"], bool) or body["t0_ms"] < 0:
        return "t0_ms must be non-negative integer", None
    if body["clock"] not in ("ntp", "uptime"):
        return "clock must be ntp or uptime", None
    if "rssi" in body and (not isinstance(body["rssi"], (int, float)) or isinstance(body["rssi"], bool)):
        return "rssi must be number", None
    samples = body["samples"]
    if not isinstance(samples, list) or not 1 <= len(samples) <= 60:
        return "samples must have 1..60 rows", None
    prev_t = -1
    for row in samples:
        if not isinstance(row, list) or len(row) != 9:
            return "each sample row must have 9 values", None
        t, *rest = row
        if not isinstance(t, int) or isinstance(t, bool) or not 0 <= t <= 1999 or t < prev_t:
            return "sample t must be non-decreasing and in 0..1999", None
        prev_t = t
        for value in rest[:6]:
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not -32768 <= value <= 32767):
                return "IMU values must be int16 or null", None
        for value in rest[6:]:
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 4095:
                return "FSR values must be 0..4095", None
    events = body["events"]
    if not isinstance(events, list):
        return "events must be list", None
    for event in events:
        if not isinstance(event, dict) or event.get("type") not in EVENT_TYPES:
            return "unknown event type", None
        if not isinstance(event.get("t"), int) or isinstance(event.get("t"), bool) or not 0 <= event["t"] <= 1999:
            return "event t must be 0..1999", None
    minute = body["minute"]
    if minute is not None:
        if not isinstance(minute, dict):
            return "minute must be object or null", None
        if not isinstance(minute.get("start_ms"), int) or isinstance(minute.get("start_ms"), bool):
            return "minute.start_ms must be integer", None
        if not isinstance(minute.get("steps"), int) or isinstance(minute.get("steps"), bool) or minute["steps"] < 0:
            return "minute.steps must be non-negative integer", None
        if not isinstance(minute.get("still_s"), int) or isinstance(minute.get("still_s"), bool) or not 0 <= minute["still_s"] <= 60:
            return "minute.still_s must be 0..60", None
        if not isinstance(minute.get("worn"), bool):
            return "minute.worn must be boolean", None
    alert = body["alert"]
    alert_type = None
    alert_still = None
    if alert is not None:
        if not isinstance(alert, dict) or alert.get("type") != "no_motion":
            return "alert must be null or no_motion", None
        if not isinstance(alert.get("still_s"), int) or isinstance(alert.get("still_s"), bool) or alert["still_s"] < 0:
            return "alert.still_s must be non-negative integer", None
        alert_type = alert["type"]
        alert_still = alert["still_s"]
    sample_count = len(samples)
    span = samples[-1][0] - samples[0][0]
    summary = {
        "sample_count": sample_count,
        "event_count": len(events),
        "first_t_ms": samples[0][0],
        "last_t_ms": samples[-1][0],
        "has_minute": 1 if minute is not None else 0,
        "minute_steps": minute["steps"] if minute else None,
        "minute_still_s": minute["still_s"] if minute else None,
        "minute_worn": bool(minute["worn"]) if minute else None,
        "alert_type": alert_type,
        "alert_still_s": alert_still,
        "rate_ok": 1 if (sample_count == 50 and 900 <= span <= 1100) else 0,
        "samples_json": json.dumps(samples, separators=(",", ":")),
        "events_json": json.dumps(events, separators=(",", ":")),
        "minute_json": json.dumps(minute, ensure_ascii=False) if minute is not None else None,
        "alert_json": json.dumps(alert, ensure_ascii=False, separators=(",", ":")) if alert is not None else None,
    }
    return None, summary


# ------------------------------------------------------------------ store
class StoreError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: dict | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail or {}


class GpsStore:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.duplicate_counts: dict[str, int] = {}
        self.batch_counts: dict[str, int] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.cfg.db_path, timeout=10.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        return con

    def _init_db(self) -> None:
        con = self._connect()
        try:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS consents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    elder_id INTEGER NOT NULL,
                    scope TEXT NOT NULL,
                    granted INTEGER NOT NULL,
                    changed_at_ms INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_consents_elder ON consents(elder_id, scope, changed_at_ms DESC, id DESC);

                CREATE TABLE IF NOT EXISTS location_sessions (
                    elder_id INTEGER PRIMARY KEY,
                    active INTEGER NOT NULL,
                    updated_at_ms INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS locations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    elder_id INTEGER NOT NULL,
                    lat REAL NOT NULL,
                    lng REAL NOT NULL,
                    accuracy_m REAL NOT NULL,
                    source TEXT NOT NULL,
                    captured_at_ms INTEGER NOT NULL,
                    received_at_ms INTEGER NOT NULL,
                    expires_at_ms INTEGER NOT NULL,
                    consent_id INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_locations_elder ON locations(elder_id, captured_at_ms DESC, id DESC);

                CREATE TABLE IF NOT EXISTS batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    elder_id INTEGER NOT NULL,
                    side TEXT NOT NULL,
                    boot INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    t0_ms INTEGER NOT NULL,
                    clock TEXT NOT NULL,
                    fw TEXT,
                    rssi INTEGER,
                    sample_count INTEGER NOT NULL,
                    event_count INTEGER NOT NULL,
                    has_minute INTEGER NOT NULL,
                    minute_steps INTEGER,
                    minute_still_s INTEGER,
                    minute_worn INTEGER,
                    alert_type TEXT,
                    alert_still_s INTEGER,
                    first_t_ms INTEGER NOT NULL,
                    last_t_ms INTEGER NOT NULL,
                    rate_ok INTEGER NOT NULL,
                    received_at_ms INTEGER NOT NULL,
                    last_sample_epoch_ms INTEGER,
                    time_basis TEXT NOT NULL,
                    receive_latency_ms INTEGER,
                    samples_json TEXT NOT NULL,
                    events_json TEXT NOT NULL,
                    minute_json TEXT,
                    alert_json TEXT,
                    UNIQUE(device_id, boot, seq)
                );
                CREATE INDEX IF NOT EXISTS idx_batches_device ON batches(device_id, received_at_ms DESC);
                CREATE INDEX IF NOT EXISTS idx_batches_elder ON batches(elder_id, side, received_at_ms DESC);
                """
            )
            con.commit()
        finally:
            con.close()

    # ---- consent / collection
    def latest_consent(self, con: sqlite3.Connection, elder_id: int) -> sqlite3.Row | None:
        return con.execute(
            "SELECT id, granted, changed_at_ms FROM consents WHERE elder_id=? AND scope='location' ORDER BY changed_at_ms DESC, id DESC LIMIT 1",
            (elder_id,),
        ).fetchone()

    def set_consent(self, elder_id: int, granted: bool) -> dict:
        ts = now_ms()
        with self.lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                cur = con.execute(
                    "INSERT INTO consents(elder_id, scope, granted, changed_at_ms) VALUES (?, 'location', ?, ?)",
                    (elder_id, 1 if granted else 0, ts),
                )
                consent_id = int(cur.lastrowid)
                if not granted:
                    con.execute(
                        "INSERT INTO location_sessions(elder_id, active, updated_at_ms) VALUES (?, 0, ?) "
                        "ON CONFLICT(elder_id) DO UPDATE SET active=0, updated_at_ms=excluded.updated_at_ms",
                        (elder_id, ts),
                    )
                    # 철회 즉시 저장 스냅샷을 무효화·삭제한다.
                    con.execute("DELETE FROM locations WHERE elder_id=?", (elder_id,))
                con.commit()
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()
        return {"ok": True, "scope": "location", "granted": granted, "consent_id": consent_id, "changed_at_ms": ts}

    def set_collection(self, elder_id: int, active: bool) -> dict:
        ts = now_ms()
        with self.lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                consent = self.latest_consent(con, elder_id)
                if active and not (consent and consent["granted"]):
                    con.rollback()
                    raise StoreError(403, "CONSENT_REQUIRED", "위치 정보 제공 동의가 필요합니다")
                con.execute(
                    "INSERT INTO location_sessions(elder_id, active, updated_at_ms) VALUES (?, ?, ?) "
                    "ON CONFLICT(elder_id) DO UPDATE SET active=excluded.active, updated_at_ms=excluded.updated_at_ms",
                    (elder_id, 1 if active else 0, ts),
                )
                con.commit()
            except StoreError:
                raise
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()
        return {"ok": True, "collection_active": active, "updated_at_ms": ts}

    # ---- location
    def store_location(self, elder_id: int, lat: float, lng: float, accuracy_m: float, captured_at_ms: int, source: str) -> dict:
        ts = now_ms()
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            raise StoreError(400, "VALIDATION", "lat/lng 범위가 올바르지 않습니다")
        if not (0.0 <= accuracy_m <= 100000.0):
            raise StoreError(400, "VALIDATION", "accuracy_m 범위가 올바르지 않습니다")
        if source not in ("phone", "synthetic"):
            raise StoreError(400, "VALIDATION", "source must be phone or synthetic")
        if source == "synthetic" and not self.cfg.allow_synthetic:
            raise StoreError(403, "SYNTHETIC_DISABLED", "합성 위치 전송이 꺼져 있습니다")
        if captured_at_ms > ts + 30_000:
            raise StoreError(400, "FUTURE_FIX", "측정 시각이 서버 시각보다 미래입니다")
        if ts - captured_at_ms > int(self.cfg.max_fix_age_s * 1000):
            raise StoreError(400, "STALE_LOCATION_FIX", "오래된 위치 측정값은 저장하지 않습니다")
        with self.lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                consent = self.latest_consent(con, elder_id)
                if not (consent and consent["granted"]):
                    con.rollback()
                    raise StoreError(403, "CONSENT_REQUIRED", "위치 정보 제공 동의가 필요합니다")
                session = con.execute("SELECT active FROM location_sessions WHERE elder_id=?", (elder_id,)).fetchone()
                if not (session and session["active"]):
                    con.rollback()
                    raise StoreError(409, "COLLECTION_STOPPED", "위치 수집이 중단되어 있습니다")
                if accuracy_m > self.cfg.max_accuracy_m:
                    con.rollback()
                    raise StoreError(
                        422,
                        "ACCURACY_TOO_LOW",
                        "위치 정확도가 기준보다 낮아 저장하지 않았습니다",
                        {"accuracy_m": round(accuracy_m, 1), "max_accuracy_m": self.cfg.max_accuracy_m},
                    )
                expires_at = ts + int(self.cfg.location_ttl_s * 1000)
                con.execute(
                    "INSERT INTO locations(elder_id, lat, lng, accuracy_m, source, captured_at_ms, received_at_ms, expires_at_ms, consent_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (elder_id, lat, lng, accuracy_m, source, captured_at_ms, ts, expires_at, int(consent["id"])),
                )
                # 오래된 스냅샷은 최근 20개만 남긴다(개인 위치 최소 보관).
                con.execute(
                    "DELETE FROM locations WHERE elder_id=? AND id NOT IN ("
                    "SELECT id FROM locations WHERE elder_id=? ORDER BY captured_at_ms DESC, id DESC LIMIT 20)",
                    (elder_id, elder_id),
                )
                con.commit()
            except StoreError:
                raise
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()
        # 응답에는 좌표를 다시 넣지 않는다.
        return {
            "ok": True,
            "accepted": True,
            "captured_at_ms": captured_at_ms,
            "received_at_ms": ts,
            "expires_at_ms": expires_at,
            "accuracy_m": round(accuracy_m, 1),
            "source": source,
        }

    def latest_location_row(self, con: sqlite3.Connection, elder_id: int) -> sqlite3.Row | None:
        return con.execute(
            "SELECT id, lat, lng, accuracy_m, source, captured_at_ms, received_at_ms, expires_at_ms, consent_id "
            "FROM locations WHERE elder_id=? ORDER BY captured_at_ms DESC, id DESC LIMIT 1",
            (elder_id,),
        ).fetchone()

    # ---- sensor batches
    def store_batch(self, device_id: str, side: str, elder_id: int, body: dict, summary: dict) -> dict:
        ts = now_ms()
        key = (device_id, int(body["boot"]), int(body["seq"]))
        samples = body["samples"]
        last_t = int(summary["last_t_ms"])
        t0_ms = int(body["t0_ms"])
        clock = body["clock"]
        ntp_ok = clock == "ntp" and t0_ms > 1_000_000_000_000 and t0_ms <= ts + 10_000
        if ntp_ok:
            last_sample_epoch_ms = t0_ms + last_t
            time_basis = "ntp"
            receive_latency_ms = ts - last_sample_epoch_ms
        else:
            # uptime 또는 미래 시각으로 잘못된 ntp 시계는 수신 시각을 측정 시각의 근사로 쓴다.
            last_sample_epoch_ms = ts
            time_basis = "receive_time_est"
            receive_latency_ms = None
        payload_hash = hashlib.sha256(
            json.dumps({k: body[k] for k in ("device_id", "side", "boot", "seq", "t0_ms", "clock", "samples", "events")}, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        rssi = body.get("rssi")
        with self.lock:
            con = self._connect()
            try:
                con.execute("BEGIN IMMEDIATE")
                exists = con.execute(
                    "SELECT 1 FROM batches WHERE device_id=? AND boot=? AND seq=?",
                    (device_id, int(body["boot"]), int(body["seq"])),
                ).fetchone()
                if exists:
                    con.rollback()
                    self.duplicate_counts[device_id] = self.duplicate_counts.get(device_id, 0) + 1
                    return {"stored": True, "seq": body["seq"], "duplicate": True, "server_ms": ts}
                con.execute(
                    "INSERT INTO batches(device_id, elder_id, side, boot, seq, t0_ms, clock, fw, rssi, sample_count, event_count, "
                    "has_minute, minute_steps, minute_still_s, minute_worn, alert_type, alert_still_s, first_t_ms, last_t_ms, rate_ok, "
                    "received_at_ms, last_sample_epoch_ms, time_basis, receive_latency_ms, samples_json, events_json, minute_json, alert_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        device_id, elder_id, side, int(body["boot"]), int(body["seq"]), t0_ms, clock, body.get("fw"),
                        int(round(rssi)) if isinstance(rssi, (int, float)) else None,
                        summary["sample_count"], summary["event_count"], summary["has_minute"], summary["minute_steps"],
                        summary["minute_still_s"], (1 if summary["minute_worn"] else 0) if summary["minute_worn"] is not None else None,
                        summary["alert_type"], summary["alert_still_s"], summary["first_t_ms"], summary["last_t_ms"], summary["rate_ok"],
                        ts, last_sample_epoch_ms, time_basis, receive_latency_ms,
                        summary["samples_json"], summary["events_json"], summary["minute_json"], summary["alert_json"],
                    ),
                )
                con.commit()
                self.batch_counts[device_id] = self.batch_counts.get(device_id, 0) + 1
            except Exception:
                con.rollback()
                raise
            finally:
                con.close()
        return {"stored": True, "seq": body["seq"], "duplicate": False, "server_ms": ts, "_payload_hash": payload_hash}

    def latest_batch(self, con: sqlite3.Connection, device_id: str) -> sqlite3.Row | None:
        return con.execute(
            "SELECT id, device_id, elder_id, side, boot, seq, t0_ms, clock, fw, rssi, sample_count, event_count, has_minute, "
            "minute_steps, minute_still_s, minute_worn, alert_type, alert_still_s, first_t_ms, last_t_ms, rate_ok, received_at_ms, "
            "last_sample_epoch_ms, time_basis, receive_latency_ms FROM batches WHERE device_id=? ORDER BY received_at_ms DESC, id DESC LIMIT 1",
            (device_id,),
        ).fetchone()

    # ---- status / linking
    def _device_for(self, elder_id: int, side: str) -> str | None:
        for code, mapped in self.cfg.pairings.items():
            if mapped == elder_id:
                return f"{code}-{side}"
        return None

    def status(self, elder_id: int, ts: int | None = None) -> dict:
        ts = ts if ts is not None else now_ms()
        with self.lock:
            con = self._connect()
            try:
                consent = self.latest_consent(con, elder_id)
                granted = bool(consent and consent["granted"])
                session = con.execute("SELECT active, updated_at_ms FROM location_sessions WHERE elder_id=?", (elder_id,)).fetchone()
                collection_active = bool(session and session["active"])
                location = self.latest_location_row(con, elder_id)
                loc: dict = {
                    "has_location": False, "fresh": False, "valid_for_preview": False, "valid_for_recommendation": False,
                    "synthetic": False, "expired": False, "stale": False,
                    "accuracy_m": None, "captured_at_ms": None, "received_at_ms": None, "expires_at_ms": None, "age_ms": None,
                    "ttl_remaining_ms": None, "source": None, "max_accuracy_m": self.cfg.max_accuracy_m,
                }
                if location is not None:
                    age_ms = max(0, ts - int(location["captured_at_ms"]))
                    expired = int(location["expires_at_ms"]) <= ts
                    accuracy_ok = float(location["accuracy_m"]) <= self.cfg.max_accuracy_m
                    loc_ok = granted and not expired and accuracy_ok
                    # 합성 위치는 화면 시험에는 쓰지만 실제 추천 기준으로는 절대 쓰지 않는다.
                    valid_reco = loc_ok and location["source"] == "phone"
                    fresh = loc_ok and age_ms <= int(self.cfg.location_live_fresh_s * 1000)
                    loc.update(
                        has_location=True, fresh=fresh, valid_for_preview=loc_ok, valid_for_recommendation=valid_reco,
                        synthetic=(location["source"] == "synthetic"), expired=expired,
                        stale=not fresh, accuracy_m=round(float(location["accuracy_m"]), 1),
                        captured_at_ms=int(location["captured_at_ms"]), received_at_ms=int(location["received_at_ms"]),
                        expires_at_ms=int(location["expires_at_ms"]), age_ms=age_ms,
                        ttl_remaining_ms=max(0, int(location["expires_at_ms"]) - ts), source=location["source"],
                    )
                sensors: dict[str, dict] = {}
                for side in ("L", "R"):
                    device_id = self._device_for(elder_id, side)
                    info = {
                        "device_id": device_id, "present": False, "online": False, "state": "none", "seq": None, "boot": None,
                        "age_ms": None, "received_at_ms": None, "last_sample_epoch_ms": None, "time_basis": None,
                        "receive_latency_ms": None, "rssi": None, "sample_count": None, "event_count": None, "rate_ok": None,
                        "clock": None, "has_minute": None, "minute_steps": None, "alert": None, "duplicates": 0,
                    }
                    row = self.latest_batch(con, device_id) if device_id else None
                    if row is not None:
                        age_ms = max(0, ts - int(row["received_at_ms"]))
                        online = age_ms <= int(self.cfg.sensor_fresh_s * 1000)
                        state = "ok" if online else ("delayed" if age_ms <= 30_000 else "offline")
                        info.update(
                            present=True, online=online, state=state, seq=int(row["seq"]), boot=int(row["boot"]),
                            age_ms=age_ms, received_at_ms=int(row["received_at_ms"]),
                            last_sample_epoch_ms=int(row["last_sample_epoch_ms"]) if row["last_sample_epoch_ms"] is not None else None,
                            time_basis=row["time_basis"], receive_latency_ms=row["receive_latency_ms"],
                            rssi=row["rssi"], sample_count=int(row["sample_count"]), event_count=int(row["event_count"]),
                            rate_ok=bool(row["rate_ok"]), clock=row["clock"], has_minute=bool(row["has_minute"]),
                            minute_steps=row["minute_steps"], alert=(row["alert_type"] and {"type": row["alert_type"], "still_s": row["alert_still_s"]}) or None,
                            duplicates=self.duplicate_counts.get(device_id, 0),
                        )
                    sensors[side] = info
            finally:
                con.close()

        skew: dict[str, int | None] = {"L": None, "R": None}
        if location is not None and granted:
            for side in ("L", "R"):
                last_epoch = sensors[side]["last_sample_epoch_ms"]
                if last_epoch is not None:
                    skew[side] = int(location["captured_at_ms"]) - int(last_epoch)
        abs_skews = [abs(v) for v in skew.values() if v is not None]
        max_abs_skew = max(abs_skews) if len(abs_skews) == 2 else None
        left_ok = bool(sensors["L"]["online"])
        right_ok = bool(sensors["R"]["online"])
        if not granted:
            link_state, message = "no_consent", "위치 정보 제공 동의가 필요합니다"
        elif not collection_active:
            link_state, message = "paused", "위치 수집이 중단되어 있습니다"
        elif sensors["L"]["state"] == "none" and sensors["R"]["state"] == "none":
            link_state, message = "no_sensors", "양발 슬리퍼 배치가 아직 수신되지 않았습니다"
        elif not (left_ok and right_ok):
            missing = []
            if not left_ok:
                missing.append("왼발")
            if not right_ok:
                missing.append("오른발")
            link_state, message = "sensors_waiting", " · ".join(missing) + " 슬리퍼 수신을 기다리는 중입니다"
        elif not loc["fresh"]:
            link_state, message = ("location_stale", "위치가 오래되었거나 아직 유효한 위치가 없습니다")
        else:
            link_state, message = "linked", "같은 대상자의 양발 센서와 스마트폰 위치가 연결되었습니다"

        dong_name = self.cfg.elder_dongs.get(elder_id)
        if granted and loc["valid_for_preview"]:
            basis = "synthetic_test" if loc["source"] == "synthetic" else "consented_location"
        elif dong_name and dong_name in self.cfg.places.get("dong_centers", {}):
            basis = "dong_center"
        else:
            basis = "none"
        return {
            "server_ms": ts,
            "server_time_kst": iso_kst(ts),
            "elder_id": elder_id,
            "consent": {"granted": granted, "changed_at_ms": int(consent["changed_at_ms"]) if consent else None},
            "collection": {"active": collection_active, "updated_at_ms": int(session["updated_at_ms"]) if session else None},
            "location": loc,
            "sensors": sensors,
            "link": {
                "linked": link_state == "linked", "state": link_state, "message": message,
                "time_skew_ms": skew, "max_abs_skew_ms": max_abs_skew,
                "location_basis": basis,
                "sensor_ready": {"L": left_ok, "R": right_ok},
                "recommendation_location_ready": bool(granted and loc["valid_for_recommendation"]),
            },
            "thresholds": {
                "max_accuracy_m": self.cfg.max_accuracy_m,
                "location_live_fresh_s": self.cfg.location_live_fresh_s,
                "sensor_fresh_s": self.cfg.sensor_fresh_s,
                "location_ttl_s": self.cfg.location_ttl_s,
                "min_send_interval_ms": self.cfg.min_send_interval_ms,
                "allow_synthetic": self.cfg.allow_synthetic,
            },
        }

    # ---- nearby public facilities (RAG location integration prep)
    def _nearby_base(self, con: sqlite3.Connection, elder_id: int, ts: int, allow_synthetic_test: bool) -> tuple[str, float | None, float | None]:
        consent = self.latest_consent(con, elder_id)
        location = self.latest_location_row(con, elder_id)
        if consent and consent["granted"] and location is not None:
            if int(location["expires_at_ms"]) > ts and float(location["accuracy_m"]) <= self.cfg.max_accuracy_m:
                if location["source"] == "phone":
                    return "consented_location", float(location["lat"]), float(location["lng"])
                if location["source"] == "synthetic" and allow_synthetic_test:
                    return "synthetic_test", float(location["lat"]), float(location["lng"])
        dong_name = self.cfg.elder_dongs.get(elder_id)
        centers = self.cfg.places.get("dong_centers", {})
        if dong_name and dong_name in centers:
            center = centers[dong_name]
            return "dong_center", float(center["lat"]), float(center["lng"])
        return "none", None, None

    def nearby(self, elder_id: int, radius_m: float, limit: int = 8, include_public_coords: bool = True, ts: int | None = None,
               allow_synthetic_test: bool = True) -> dict:
        ts = ts if ts is not None else now_ms()
        radius_m = max(100.0, min(float(radius_m), 5000.0))
        with self.lock:
            con = self._connect()
            try:
                basis, base_lat, base_lng = self._nearby_base(con, elder_id, ts, allow_synthetic_test)
            finally:
                con.close()
        items: list[dict] = []
        if base_lat is not None and base_lng is not None:
            for meal in self.cfg.places.get("meals", []):
                lat, lng = meal.get("lat"), meal.get("lng")
                if not isinstance(lat, (int, float)) or not isinstance(lng, (int, float)):
                    continue
                dist = haversine_m(base_lat, base_lng, float(lat), float(lng))
                if dist > radius_m:
                    continue
                item = {
                    "place_id": meal.get("id"), "kind": "meal", "name": meal.get("name"), "address": meal.get("address"),
                    "phone": meal.get("phone"), "days": meal.get("days"), "time": meal.get("time"),
                    "distance_m": int(round(dist)),
                }
                if include_public_coords:
                    item["lat"] = lat
                    item["lng"] = lng
                items.append(item)
            items.sort(key=lambda x: (x["distance_m"], str(x["name"])))
            items = items[:limit]
        return {
            "elder_id": elder_id, "location_basis": basis, "radius_m": int(radius_m), "generated_at_ms": ts,
            "items": items, "count": len(items), "cache": "sample",
            "test_only": basis == "synthetic_test",
            "source_note": "telescopefish-backend-v3/data/place-samples.json의 공개 무료급식소 샘플 좌표로 계산한 직선거리입니다. 실제 운영 API 조회가 아닙니다.",
        }

    def recommendation_context(self, elder_id: int, ts: int | None = None) -> dict:
        ts = ts if ts is not None else now_ms()
        status = self.status(elder_id, ts)
        # 실제 추천 문맥에는 합성 위치를 절대 사용하지 않는다(테스트 화면 미리보기와 분리).
        nearby = self.nearby(elder_id, 1500.0, limit=3, include_public_coords=False, ts=ts, allow_synthetic_test=False)
        return {
            "elder_id": elder_id,
            "generated_at_ms": ts,
            "generated_at_kst": iso_kst(ts),
            "location_basis": nearby["location_basis"],
            "location_ready": status["link"]["recommendation_location_ready"],
            "sensor_ready": status["link"]["sensor_ready"],
            "synthetic_location_excluded": bool(status["location"].get("synthetic") and status["location"].get("has_location")),
            "facilities": nearby["items"],  # 좌표 없음: 이름·주소·거리만
            "trigger_policy": "원시 1초 묶음마다 호출하지 않는다. B05/B03에서 이상 징후(사례·점수 변화·no_motion·posture)가 확정됐을 때만 사용한다.",
            "privacy": "개인 위치 좌표와 기기 키는 이 문맥에 넣지 않는다. 합성 위치는 실제 추천 문맥에서 제외한다. 외부 LLM/RAG 질의에도 좌표를 전달하지 않는다.",
            "cache": "sample",
        }


# ------------------------------------------------------------------ HTTP
def make_handler(cfg: Config, store: GpsStore):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "GpsTestEnv/1.0"

        # ---- response helpers
        def _security_headers(self) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

        def _send_json(self, status: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _error(self, status: int, code: str, message: str, detail: dict | None = None) -> None:
            self._send_json(status, {"error": {"code": code, "message": message, "detail": detail or {}}})

        def _send_static(self, filename: str, content_type: str) -> None:
            path = WEB_DIR / filename
            if not path.is_file():
                self._error(404, "NOT_FOUND", "file not found")
                return
            raw = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _read_body(self, max_bytes: int = 300_000) -> bytes:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("bad content length")
            if length < 0 or length > max_bytes:
                raise ValueError("body too large")
            return self.rfile.read(length) if length else b""

        def _read_json(self) -> dict | None:
            raw = self._body
            if not raw:
                self._error(400, "VALIDATION", "JSON body가 필요합니다")
                return None
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                self._error(400, "VALIDATION", "JSON 형식이 올바르지 않습니다")
                return None
            if not isinstance(data, dict):
                self._error(400, "VALIDATION", "JSON object가 필요합니다")
                return None
            return data

        def _elder_id(self, query: dict[str, list[str]], required: bool = False) -> int | None:
            raw = (query.get("elder_id") or [None])[0]
            if raw is None:
                if required:
                    self._error(400, "VALIDATION", "elder_id가 필요합니다", {"field": "elder_id"})
                    return None
                return cfg.default_elder_id
            try:
                elder_id = int(raw)
            except ValueError:
                self._error(400, "VALIDATION", "elder_id는 정수여야 합니다", {"field": "elder_id"})
                return None
            if not 1 <= elder_id <= 1_000_000_000:
                self._error(400, "VALIDATION", "elder_id 범위가 올바르지 않습니다", {"field": "elder_id"})
                return None
            return elder_id

        # ---- logging: never log query string, body, headers, coordinates or keys
        def log_message(self, fmt: str, *args) -> None:
            path = urlparse(self.path).path
            code = args[1] if len(args) > 1 else "-"
            print(f"[gps-test] {self.command} {path} -> {code}", flush=True)

        # ---- GET
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            path = parsed.path
            try:
                if path in STATIC_FILES:
                    filename, content_type = STATIC_FILES[path]
                    self._send_static(filename, content_type)
                    return
                if path == "/api/v1/health":
                    self._send_json(200, {"ok": True, "service": "gps-test-env", "port": cfg.port, "https_port": cfg.https_port or None})
                    return
                if path == "/api/v1/gps/config":
                    elders = {}
                    for code, elder_id in cfg.pairings.items():
                        elders[str(elder_id)] = {"pair_code": code, "devices": [f"{code}-L", f"{code}-R"]}
                    self._send_json(200, {
                        "default_elder_id": cfg.default_elder_id, "elders": elders,
                        "max_accuracy_m": cfg.max_accuracy_m, "location_live_fresh_s": cfg.location_live_fresh_s,
                        "sensor_fresh_s": cfg.sensor_fresh_s, "location_ttl_s": cfg.location_ttl_s,
                        "min_send_interval_ms": cfg.min_send_interval_ms, "allow_synthetic": cfg.allow_synthetic,
                        "secure_context": "https 또는 localhost에서만 브라우저 Geolocation을 사용할 수 있습니다",
                    })
                    return
                if path in ("/api/v1/gps/status",) or re.fullmatch(r"/api/v1/elders/\d+/location/status", path):
                    m = re.fullmatch(r"/api/v1/elders/(\d+)/location/status", path)
                    if m:
                        elder_id = int(m.group(1))
                    else:
                        elder_id = self._elder_id(query)
                        if elder_id is None:
                            return
                    self._send_json(200, store.status(elder_id))
                    return
                if path == "/api/v1/places/nearby":
                    elder_id = self._elder_id(query)
                    if elder_id is None:
                        return
                    raw_radius = (query.get("radius_m") or ["1500"])[0]
                    try:
                        radius = float(raw_radius)
                    except ValueError:
                        self._error(400, "VALIDATION", "radius_m must be number", {"field": "radius_m"})
                        return
                    self._send_json(200, store.nearby(elder_id, radius, include_public_coords=True))
                    return
                if path == "/api/v1/gps/recommendation-context":
                    elder_id = self._elder_id(query)
                    if elder_id is None:
                        return
                    self._send_json(200, store.recommendation_context(elder_id))
                    return
                self._error(404, "NOT_FOUND", "unknown path")
            except StoreError as exc:
                self._error(exc.status, exc.code, exc.message, exc.detail)
            except Exception as exc:  # 내부 상세·좌표를 로그/응답에 남기지 않는다.
                print(f"[gps-test] ERROR GET {path}: {type(exc).__name__}", file=sys.stderr, flush=True)
                self._error(500, "INTERNAL", "서버 내부 오류")

        # ---- PUT
        def do_PUT(self) -> None:  # noqa: N802
            self._handle_write()

        # ---- POST
        def do_POST(self) -> None:  # noqa: N802
            self._handle_write()

        def _handle_write(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                self._body = self._read_body()
            except ValueError as exc:
                self.close_connection = True
                self._error(413 if "large" in str(exc) else 400, "VALIDATION", str(exc))
                return
            try:
                if path == "/api/v1/ingest/batch":
                    self._handle_ingest()
                    return
                m = re.fullmatch(r"/api/v1/elders/(\d+)/consent", path)
                if m and self.command in ("PUT", "POST"):
                    elder_id = int(m.group(1))
                    body = self._read_json()
                    if body is None:
                        return
                    scope = body.get("scope", "location")
                    granted = body.get("granted")
                    if scope != "location" or not isinstance(granted, bool):
                        self._error(400, "VALIDATION", "scope='location'과 granted(boolean)가 필요합니다")
                        return
                    self._send_json(200, store.set_consent(elder_id, granted))
                    return
                m = re.fullmatch(r"/api/v1/elders/(\d+)/location/collection", path)
                if m and self.command in ("PUT", "POST"):
                    elder_id = int(m.group(1))
                    body = self._read_json()
                    if body is None:
                        return
                    active = body.get("active")
                    if not isinstance(active, bool):
                        self._error(400, "VALIDATION", "active(boolean)가 필요합니다")
                        return
                    self._send_json(200, store.set_collection(elder_id, active))
                    return
                m = re.fullmatch(r"/api/v1/elders/(\d+)/location", path)
                if m and self.command == "POST":
                    self._handle_location(int(m.group(1)))
                    return
                self._error(404, "NOT_FOUND", "unknown path")
            except StoreError as exc:
                self._error(exc.status, exc.code, exc.message, exc.detail)
            except Exception as exc:
                print(f"[gps-test] ERROR {self.command} {path}: {type(exc).__name__}", file=sys.stderr, flush=True)
                self._error(500, "INTERNAL", "서버 내부 오류")

        def _handle_ingest(self) -> None:
            body = self._read_json()
            if body is None:
                return
            err, summary = validate_batch(body)
            if err:
                self._error(400, "VALIDATION", err)
                return
            device_id = body["device_id"]
            registered = cfg.device_keys.get(device_id)
            supplied_key = self.headers.get("X-Device-Key") or ""
            if registered is None or not supplied_key or not hmac.compare_digest(
                hashlib.sha256(supplied_key.encode("utf-8")).hexdigest(),
                hashlib.sha256(registered[1].encode("utf-8")).hexdigest(),
            ):
                self._error(401, "UNAUTHORIZED", "invalid device credentials")
                return
            device_side = registered[0]
            if body["side"] != device_side:
                self._error(400, "VALIDATION", "side does not match registered device", {"field": "side"})
                return
            prefix = device_id[:-2]
            elder_id = cfg.pairings.get(prefix)
            if elder_id is None:
                self._error(403, "UNKNOWN_PAIRING", "기기 연결 코드가 등록되지 않았습니다")
                return
            result = store.store_batch(device_id, device_side, elder_id, body, summary)
            result.pop("_payload_hash", None)
            self._send_json(200, result)

        def _handle_location(self, elder_id: int) -> None:
            body = self._read_json()
            if body is None:
                return
            lat, lng, accuracy = body.get("lat"), body.get("lng"), body.get("accuracy_m")
            if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (lat, lng, accuracy)):
                self._error(400, "VALIDATION", "lat, lng, accuracy_m 숫자가 필요합니다")
                return
            captured_at = hhmmss_to_ms(body.get("captured_at"))
            if captured_at is None:
                self._error(400, "VALIDATION", "captured_at은 시간대가 있는 ISO 8601 문자열 또는 epoch ms여야 합니다")
                return
            source = body.get("source", "phone")
            if source not in ("phone", "synthetic"):
                self._error(400, "VALIDATION", "source must be phone or synthetic")
                return
            if source == "phone":
                secure_transport = isinstance(self.connection, ssl.SSLSocket) or cfg.allow_insecure_phone_location
                if not secure_transport:
                    self._error(403, "SECURE_REQUIRED", "실제 위치는 HTTPS(신뢰된 인증서) 연결에서만 받습니다. HTTP에서는 합성 위치만 시험할 수 있습니다.")
                    return
            result = store.store_location(elder_id, float(lat), float(lng), float(accuracy), captured_at, source)
            self._send_json(200, result)

    return Handler


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def build_http_server(cfg: Config, store: GpsStore, port: int, tls_cert: str | None = None, tls_key: str | None = None) -> ThreadingHTTPServer:
    httpd = ReusableThreadingHTTPServer(("0.0.0.0", port), make_handler(cfg, store))
    if tls_cert and tls_key:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=tls_cert, keyfile=tls_key)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    return httpd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="스마트폰 GPS + 양발 슬리퍼 독립 수신 시험 서버 (기본 8014)")
    parser.add_argument("--port", type=int, default=8014, help="HTTP 포트(아두이노 수신, 기본 8014)")
    parser.add_argument("--https-port", type=int, default=0, help="스마트폰 실제 GPS용 HTTPS 포트(0이면 비활성)")
    parser.add_argument("--tls-cert", default="", help="HTTPS 인증서 PEM 경로")
    parser.add_argument("--tls-key", default="", help="HTTPS 개인키 PEM 경로")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--device-keys", default=None, help="DEVICE_KEYS. 생략하면 환경변수 DEVICE_KEYS, 그것도 없으면 시험용 기본값")
    parser.add_argument("--pairings", default="SL01:9", help="기기 접두어:대상자번호 (기본 SL01:9)")
    parser.add_argument("--elder-dongs", default="", help="동 중심 폴백용 대상자:동이름 (예: 9:명동). 비우면 폴백 없음")
    parser.add_argument("--default-elder", type=int, default=9)
    parser.add_argument("--max-accuracy-m", type=float, default=100.0, help="저장을 허용할 최대 위치 정확도(기본 100m)")
    parser.add_argument("--location-live-fresh-s", type=float, default=30.0, help="실시간 연결 판정 위치 신선도(기본 30초)")
    parser.add_argument("--sensor-fresh-s", type=float, default=5.0, help="센서 온라인 판정(기본 5초)")
    parser.add_argument("--location-ttl-s", type=float, default=900.0, help="위치 스냅샷 유효기간(기본 15분)")
    parser.add_argument("--max-fix-age-s", type=float, default=120.0, help="이보다 오래된 측정값은 거절(기본 120초)")
    parser.add_argument("--min-send-interval-ms", type=int, default=3000, help="페이지 위치 전송 최소 간격(기본 3000ms)")
    parser.add_argument("--allow-synthetic", action="store_true", help="시험용 합성 위치 전송 허용(기본 꺼짐)")
    parser.add_argument("--allow-insecure-phone-location", action="store_true", help="로컬 자동화 시험 전용: HTTP에서도 source=phone 허용(기본은 HTTPS만)")
    args = parser.parse_args(argv)
    if args.https_port and (not args.tls_cert or not args.tls_key):
        parser.error("--https-port를 쓰려면 --tls-cert와 --tls-key가 필요합니다")
    cfg = Config(args)
    store = GpsStore(cfg)
    httpd = build_http_server(cfg, store, cfg.port)
    servers = [(httpd, f"http://0.0.0.0:{cfg.port}")]
    if cfg.https_port:
        httpsd = build_http_server(cfg, store, cfg.https_port, cfg.tls_cert, cfg.tls_key)
        servers.append((httpsd, f"https://0.0.0.0:{cfg.https_port}"))
        threading.Thread(target=httpsd.serve_forever, name="gps-https", daemon=True).start()
    print(f"[gps-test] starting: http={cfg.port} https={cfg.https_port or 'off'} db={cfg.db_path} synthetic={'on' if cfg.allow_synthetic else 'off'} http_phone={'on' if cfg.allow_insecure_phone_location else 'off(https only)'}", flush=True)
    print(f"[gps-test] pairings={cfg.pairings} max_accuracy_m={cfg.max_accuracy_m:g} ttl_s={cfg.location_ttl_s:g} live_fresh_s={cfg.location_live_fresh_s:g} sensor_fresh_s={cfg.sensor_fresh_s:g}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for srv, _ in servers:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
