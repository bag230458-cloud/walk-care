"""걸음으로 잇는 돌봄 - 핵심 서비스(관측·판정·상담·동의·권한).

모든 시연 데이터는 가상이며, SQLite 파일 DB를 사용한다.
"""
from __future__ import annotations

import copy
import hashlib
import math
import json
import os
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from . import activity, baseline, realtime, sensor_incremental
from .gait_features import new_gait_state, summarize_gait
from .database import DEFAULT_DB_PATH, connect, create_schema, now_iso, table_names
from .calibration import validate_calibration_payload
from .ml_model import ModelRunner
from .model_runtime import ModelRuntime
from .sensor_input import adapt_sensor_packet
from .welfare import WelfareLookup

DEMO_START_DATE = "2026-11-19"  # 1일차
DEMO_DEADLINE_DATE = "2026-12-18"  # 30일차 마감 (KST)
OBSERVATION_SCOPE = "daily_steps_kst_0000_2400"
SENSOR_DAILY_SCOPE = "daily_sensor_kst_0000_2400"
KST = timezone(timedelta(hours=9))
FALL_SOURCE = "simulated_fall"
FALL_STATUS_LABELS = {
    "normal": "정상 상태",
    "fall_suspected": "낙상 의심 상황 발생",
    "awaiting_elder_check": "본인 안부 확인 대기",
    "elder_ok": "본인 괜찮음 응답",
    "elder_help_requested": "본인 도움 요청",
    "awaiting_guardian_check": "보호자 확인 대기",
    "handed_to_social_worker": "담당 복지사 인계",
    "social_worker_acknowledged": "담당자 접수",
    "completed": "처리 완료",
}
FALL_TERMINAL_STATUSES = ("elder_ok", "completed")
DEMO_SOURCE = "virtual_demo_30d"
SOURCE_LABEL = "가상 일별 입력 (시연)"
SESSION_HOURS = 8

PATTERN_A = [1250, 1350, 1450, 1550, 1650, 1750, 1850]
PATTERN_B = [3400, 3600, 3800, 4000, 4200, 4400, 4600]

STATUS_GUARDIAN_PENDING = "guardian_pending"
STATUS_GUARDIAN_RESPONDED = "guardian_responded"
STATUS_SW_CONFIRMED = "social_worker_confirmed"
STATUS_CONSULT_SAVED = "consult_saved"
STATUS_RECONTACT_PLANNED = "recontact_planned"
STATUS_WITHDRAWN = "participation_withdrawn"

STATUS_RANK = {
    STATUS_GUARDIAN_PENDING: 0,
    STATUS_GUARDIAN_RESPONDED: 1,
    STATUS_SW_CONFIRMED: 2,
    STATUS_CONSULT_SAVED: 3,
    STATUS_RECONTACT_PLANNED: 4,
    STATUS_WITHDRAWN: 99,
}
STATUS_LABELS = {
    STATUS_GUARDIAN_PENDING: "보호자 응답 대기",
    STATUS_GUARDIAN_RESPONDED: "보호자 응답 도착 · 복지사 확인 필요",
    STATUS_SW_CONFIRMED: "복지사 확인 단계",
    STATUS_CONSULT_SAVED: "상담 저장 완료",
    STATUS_RECONTACT_PLANNED: "재연락 예정",
    STATUS_WITHDRAWN: "참여 철회",
}
CAUSE_LABELS = {"activity_decline": "활동 확인", "device_missing": "기기 확인"}
USAGE_LABELS = {
    "unknown": "이용 여부 미확인",
    "currently_using": "기존 이용 중",
    "not_using": "이용하지 않음",
}
GUARDIAN_RESPONSE_LABELS = {
    "request_review": "걱정됨 · 복지사 확인 요청",
    "ok": "괜찮음 · 정기 확인",
    "decline_sharing": "공유 거부",
}
HANDOFF_EVENTS = {
    "guardian_unavailable": "보호자 부재",
    "sharing_declined": "공유 거부",
    "sharing_expired": "시험용 공유 만료",
    "sharing_revoked": "공유 철회",
    "elder_help_request": "본인 도움 요청",
    "virtual_high_risk": "별도 가상 고위험 조건",
}
SHARING_OFF_EVENTS = {"sharing_declined", "sharing_expired", "sharing_revoked"}

TEST_SCHEDULE_VERSION = "v1-virtual"


class ServiceError(Exception):
    def __init__(self, code: str, message: str, http_status: int = 400, details: Any | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _parse_iso_date(value: Any, field: str = "date") -> str:
    if not isinstance(value, str):
        raise ServiceError("invalid_date", f"{field}는 YYYY-MM-DD 문자열이어야 합니다.", 400)
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ServiceError("invalid_date", f"{field} 날짜 형식이 올바르지 않습니다: {value!r}", 400) from exc
    return parsed.isoformat()


def _validate_observation_fields(scheduled: Any, quality: Any, steps: Any) -> tuple[bool, str, int | None]:
    if not isinstance(scheduled, bool):
        raise ServiceError("invalid_observation", "scheduled는 불리언이어야 합니다.", 400)
    if quality not in ("valid", "missing", "insufficient", "not_scheduled"):
        raise ServiceError("invalid_observation", "quality가 올바르지 않습니다.", 400)
    if not scheduled or quality == "not_scheduled":
        if quality != "not_scheduled" or steps is not None:
            raise ServiceError("invalid_observation", "관측 예정이 아닌 날은 quality=not_scheduled, steps=null이어야 합니다.", 400)
        return False, "not_scheduled", None
    if quality == "valid":
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
            raise ServiceError("invalid_observation", "유효 관측의 steps는 0 이상의 정수여야 합니다(0은 유효).", 400)
        return True, "valid", steps
    if steps is not None:
        raise ServiceError("invalid_observation", "결측/관측 불충분의 steps는 null이어야 합니다.", 400)
    return True, quality, None


class WalkCareService:
    def __init__(
        self,
        db_path: str | os.PathLike[str] | None = None,
        *,
        device_token: str | None = None,
        model_path: str | None = None,
        model_dir: str | os.PathLike[str] | None = None,
        active_model: str | None = None,
    ):
        self.db_path = str(db_path) if db_path is not None else str(DEFAULT_DB_PATH)
        self._welfare_cache: dict[str, dict[str, Any]] = {}
        self._welfare_lookup_store: dict[str, dict[str, Any]] = {}
        self.device_token = device_token if device_token is not None else (os.environ.get("WALKCARE_DEVICE_TOKEN") or None)
        self.realtime_stale_sec = _env_float("WALKCARE_REALTIME_STALE_SEC", 2.5)
        self.realtime_offline_sec = _env_float("WALKCARE_REALTIME_OFFLINE_SEC", 6.0)
        self.peer_wait_ms = max(0.1, _env_float("WALKCARE_REALTIME_PEER_WAIT_MS", 2000.0))
        def _env_optional_float(name: str) -> float | None:
            raw = os.environ.get(name)
            if raw is None or str(raw).strip() == "":
                return None
            try:
                return float(raw)
            except (TypeError, ValueError):
                return None

        try:
            observe_start_hour = int(os.environ.get("WALKCARE_DAILY_OBSERVE_START_HOUR", "0"))
        except (TypeError, ValueError):
            observe_start_hour = 0
        try:
            observe_end_hour = int(os.environ.get("WALKCARE_DAILY_OBSERVE_END_HOUR", "24"))
        except (TypeError, ValueError):
            observe_end_hour = 24
        # 실측 일별 유효 기준은 기본 미설정(None)이다. 설정 전에는 센서 일별 기록을 valid로 올리지 않는다.
        self.daily_validity_config: dict[str, Any] = {
            "timezone": "Asia/Seoul",
            "observation_scope": SENSOR_DAILY_SCOPE,
            "observe_start_hour": max(0, min(24, observe_start_hour)),
            "observe_end_hour": max(0, min(24, observe_end_hour)),
            "min_valid_seconds": _env_optional_float("WALKCARE_DAILY_MIN_VALID_SECONDS"),
            "min_observed_span_seconds": _env_optional_float("WALKCARE_DAILY_MIN_OBSERVED_SPAN_SECONDS"),
            "min_coverage_ratio": _env_optional_float("WALKCARE_DAILY_MIN_COVERAGE_RATIO"),
        }
        self.fall_demo_config: dict[str, Any] = {
            "source": FALL_SOURCE,
            "demo_only": True,
            "elder_timeout_sec": max(0.1, _env_float("WALKCARE_FALL_ELDER_TIMEOUT_SEC", 15.0)),
            "guardian_timeout_sec": max(0.1, _env_float("WALKCARE_FALL_GUARDIAN_TIMEOUT_SEC", 20.0)),
            "timer_basis": "demo_unvalidated",
            "note": "실제 운영 기준으로 확정하지 않은 시연용 타이머다. 실제 전화·문자·푸시·119 신고는 실행하지 않는다.",
        }
        env_model_path = os.environ.get("WALKCARE_ML_MODEL_PATH")
        env_model_dir = os.environ.get("WALKCARE_MODEL_DIR")
        env_active_model = os.environ.get("WALKCARE_ACTIVE_MODEL")
        self.model_runtime: ModelRuntime | None = None
        if model_path is not None or model_dir is not None or env_model_path or env_model_dir or env_active_model:
            self.model_runtime = ModelRuntime(
                root=Path(__file__).resolve().parent.parent,
                lr_path=model_path or env_model_path,
                model_dir=model_dir or env_model_dir,
                active_model=active_model or env_active_model,
            )
            self.model_runner = self.model_runtime.lr_runner or ModelRunner(None)
        else:
            self.model_runner = ModelRunner(model_path if model_path is not None else env_model_path)
        self._clock = lambda: datetime.now(timezone.utc)
        from .replay import ReplayController
        self.replay = ReplayController(self)

    # ------------------------------------------------------------------ DB
    def close(self) -> None:
        try:
            if hasattr(self, "replay") and self.replay is not None:
                self.replay.stop()
        finally:
            if self.model_runtime is not None:
                self.model_runtime.close()

    def _connect(self) -> sqlite3.Connection:
        return connect(self.db_path)

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def initialize(self) -> bool:
        """새 DB 파일일 때만 스키마와 시연 자료를 만든다. 기존 DB는 절대 초기화하지 않는다."""
        path = Path(self.db_path)
        existed = path.exists() and path.stat().st_size > 0
        conn = self._connect()
        try:
            create_schema(conn)
            self._ensure_sensor_runtime_schema(conn)
            if not existed:
                with conn:
                    fresh = self._seed_initial(conn)
                return fresh
            # 기존 파일: 스키마가 전혀 없을 때만 생성하고, 이미 자료가 있으면 그대로 둔다.
            names = table_names(conn)
            meta_exists = "meta" in names
            seeded = False
            if meta_exists:
                row = conn.execute("SELECT value FROM meta WHERE key='demo_initialized'").fetchone()
                seeded = row is not None
            if not seeded and not names:
                create_schema(conn)
                with conn:
                    return self._seed_initial(conn)
            if not names:
                create_schema(conn)
                with conn:
                    return self._seed_initial(conn)
            return False
        finally:
            conn.close()

    def _ensure_sensor_runtime_schema(self, conn: sqlite3.Connection) -> None:
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(sensor_sessions)").fetchall()}
        additions = {
            "replay_source": "TEXT NOT NULL DEFAULT ''",
            "replay_file": "TEXT NOT NULL DEFAULT ''",
            "replay_participant_id": "TEXT NOT NULL DEFAULT ''",
        }
        for name, ddl in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE sensor_sessions ADD COLUMN {name} {ddl}")
        packet_columns = {r["name"] for r in conn.execute("PRAGMA table_info(sensor_packets)").fetchall()}
        if "meta_json" not in packet_columns:
            conn.execute("ALTER TABLE sensor_packets ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sensor_session_state (
               session_id TEXT PRIMARY KEY,
               state_json TEXT NOT NULL,
               updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sensor_session_daily (
               session_id TEXT NOT NULL,
               date TEXT NOT NULL,
               participant_id TEXT NOT NULL,
               device_pair_id TEXT NOT NULL,
               source TEXT NOT NULL,
               observation_scope TEXT NOT NULL,
               stats_json TEXT NOT NULL,
               updated_at TEXT NOT NULL,
               PRIMARY KEY (session_id, date)
            )"""
        )
        conn.execute(
            """CREATE INDEX IF NOT EXISTS sensor_session_daily_lookup
               ON sensor_session_daily(participant_id, source, device_pair_id, observation_scope, date)"""
        )

    def _seed_initial(self, conn: sqlite3.Connection) -> bool:
        # 테이블이 이미 있고 demo_initialized가 없으면(비정상 중단) 다시 심지 않는다.
        existing = conn.execute("SELECT value FROM meta WHERE key='demo_initialized'").fetchone()
        if existing is not None:
            return False
        now = now_iso()
        conn.execute("BEGIN IMMEDIATE")
        try:
            meta = {
                "demo_initialized": now,
                "demo_start_date": DEMO_START_DATE,
                "demo_deadline_date": DEMO_DEADLINE_DATE,
                "demo_day_count": "30",
                "data_kind": "virtual_demo",
                "test_schedule_version": TEST_SCHEDULE_VERSION,
                "app_llm_default": "off",
                "schema_version": "1",
            }
            for key, value in meta.items():
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))

            participants = [
                ("A", "가상 참여자 A", 1, 1),
                ("B", "가상 참여자 B", 1, 1),
                ("C", "가상 참여자 C", 1, 1),
            ]
            for pid, name, pc, sc in participants:
                conn.execute(
                    """INSERT INTO participants(id, display_name, is_virtual, participation_consent,
                       sharing_consent, created_at) VALUES (?, ?, 1, ?, ?, ?)""",
                    (pid, name, pc, sc, now),
                )
                conn.execute(
                    "INSERT INTO device_pairs(id, participant_id, label, source, created_at) VALUES (?, ?, ?, ?, ?)",
                    (f"DEMO-PAIR-{pid}", pid, f"가상 슬리퍼 기기 쌍 {pid}", DEMO_SOURCE, now),
                )
                token = "share-" + secrets.token_urlsafe(18)
                conn.execute(
                    """INSERT INTO guardian_links(guardian_account_id, participant_id, active, share_token, created_at)
                       VALUES (?, ?, 1, ?, ?)""",
                    (f"guardian_{pid.lower()}", pid, token, now),
                )

            accounts = [
                ("sw_kim", "social_worker", "김복지 (가상)", "담당 복지사 · A·B·C", None, 1),
                ("elder_a", "elder", "어르신 A (가상)", "본인", "A", 10),
                ("elder_b", "elder", "어르신 B (가상)", "본인", "B", 11),
                ("elder_c", "elder", "어르신 C (가상)", "본인", "C", 12),
                ("guardian_a", "guardian", "보호자 A (가상)", "A 보호자", "A", 20),
                ("guardian_b", "guardian", "보호자 B (가상)", "B 보호자", "B", 21),
                ("guardian_c", "guardian", "보호자 C (가상)", "C 보호자", "C", 22),
                ("sw_other", "social_worker", "박타팀 (가상)", "미배정 복지사(권한 시험용)", None, 90),
            ]
            conn.executemany(
                "INSERT INTO accounts(id, role, display_name, title, participant_id, sort_order) VALUES (?, ?, ?, ?, ?, ?)",
                accounts,
            )
            for pid in ("A", "B", "C"):
                conn.execute(
                    "INSERT INTO social_worker_assignments(account_id, participant_id) VALUES ('sw_kim', ?)", (pid,)
                )

            start = date.fromisoformat(DEMO_START_DATE)
            series: dict[str, list[tuple[str, dict[str, Any]]]] = {"A": [], "B": [], "C": []}
            for i in range(28):
                day_date = (start + timedelta(days=i)).isoformat()
                series["A"].append((day_date, {"scheduled": True, "quality": "valid", "steps": PATTERN_A[i % 7]}))
                series["B"].append((day_date, {"scheduled": True, "quality": "valid", "steps": PATTERN_B[i % 7]}))
                series["C"].append((day_date, {"scheduled": True, "quality": "valid", "steps": PATTERN_B[i % 7]}))
            series["A"].append(((start + timedelta(days=28)).isoformat(), {"scheduled": True, "quality": "valid", "steps": 1600}))
            series["A"].append(((start + timedelta(days=29)).isoformat(), {"scheduled": True, "quality": "valid", "steps": 1550}))
            series["B"].append(((start + timedelta(days=28)).isoformat(), {"scheduled": True, "quality": "valid", "steps": 1600}))
            series["B"].append(((start + timedelta(days=29)).isoformat(), {"scheduled": True, "quality": "valid", "steps": 1550}))
            # C는 29·30일차 결측(30일차까지 2일 연속). 셋째 결측은 시험 전용이므로 발표 DB에 넣지 않는다.
            series["C"].append(((start + timedelta(days=28)).isoformat(), {"scheduled": True, "quality": "missing", "steps": None}))
            series["C"].append(((start + timedelta(days=29)).isoformat(), {"scheduled": True, "quality": "missing", "steps": None}))

            for pid in ("A", "B", "C"):
                pair_id = f"DEMO-PAIR-{pid}"
                for day_date, values in series[pid]:
                    conn.execute(
                        """INSERT INTO observation_days(participant_id, device_pair_id, observation_scope, source,
                           date, scheduled, steps, quality, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            pid,
                            pair_id,
                            OBSERVATION_SCOPE,
                            DEMO_SOURCE,
                            day_date,
                            1 if values["scheduled"] else 0,
                            values["steps"],
                            values["quality"],
                            now,
                            now,
                        ),
                    )
            # 3단계 판정 함수로 근거와 케이스를 만든다(판정값 하드코딩 금지).
            for pid in ("A", "B", "C"):
                self._sync_series(
                    conn,
                    participant_id=pid,
                    device_pair_id=f"DEMO-PAIR-{pid}",
                    observation_scope=OBSERVATION_SCOPE,
                    source=DEMO_SOURCE,
                    through_date=DEMO_DEADLINE_DATE,
                    now=now,
                )
            conn.execute("COMMIT")
            return True
        except Exception:
            conn.execute("ROLLBACK")
            raise

    # -------------------------------------------------------- activity sync
    def _series_records(
        self, conn: sqlite3.Connection, participant_id: str, device_pair_id: str, scope: str, source: str
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """SELECT date, scheduled, steps, quality FROM observation_days
               WHERE participant_id=? AND device_pair_id=? AND observation_scope=? AND source=?
               ORDER BY date""",
            (participant_id, device_pair_id, scope, source),
        ).fetchall()
        return [
            {
                "date": r["date"],
                "scheduled": bool(r["scheduled"]),
                "steps": r["steps"],
                "quality": r["quality"],
            }
            for r in rows
        ]

    def _participant_can_collect(self, conn: sqlite3.Connection, participant_id: str) -> bool:
        row = conn.execute(
            "SELECT participation_consent, withdrawn_at FROM participants WHERE id=?", (participant_id,)
        ).fetchone()
        return bool(row and row["participation_consent"] == 1 and row["withdrawn_at"] is None)

    def _initial_case_status(self, conn: sqlite3.Connection, participant_id: str) -> str:
        p = conn.execute("SELECT * FROM participants WHERE id=?", (participant_id,)).fetchone()
        if not p or p["withdrawn_at"] is not None or p["participation_consent"] != 1:
            return STATUS_SW_CONFIRMED
        if p["sharing_consent"] != 1:
            return STATUS_SW_CONFIRMED
        link = conn.execute(
            "SELECT 1 FROM guardian_links WHERE participant_id=? AND active=1 LIMIT 1", (participant_id,)
        ).fetchone()
        return STATUS_GUARDIAN_PENDING if link else STATUS_SW_CONFIRMED

    def _notify_sw(
        self, conn: sqlite3.Connection, participant_id: str, case_id: str | None, kind: str, message: str, dedupe_key: str, now: str
    ) -> int:
        assigned = conn.execute(
            "SELECT account_id FROM social_worker_assignments WHERE participant_id=?", (participant_id,)
        ).fetchall()
        created = 0
        for row in assigned:
            cur = conn.execute(
                """INSERT OR IGNORE INTO notifications(account_id, case_id, kind, message, dedupe_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (row["account_id"], case_id, kind, message, dedupe_key, now),
            )
            created += cur.rowcount
        return created

    def _transition(
        self,
        conn: sqlite3.Connection,
        case_id: str,
        from_status: str | None,
        to_status: str,
        event: str,
        actor_account_id: str | None,
        detail: dict[str, Any] | None,
        now: str,
    ) -> None:
        conn.execute(
            """INSERT INTO case_transitions(case_id, from_status, to_status, event, actor_account_id, detail_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (case_id, from_status, to_status, event, actor_account_id, _json_dumps(detail or {}), now),
        )

    def _audit(
        self, conn: sqlite3.Connection, case_id: str, event_type: str, actor_account_id: str | None, detail: dict[str, Any] | None, now: str
    ) -> None:
        conn.execute(
            "INSERT INTO case_audit(case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (case_id, event_type, actor_account_id, _json_dumps(detail or {}), now),
        )

    def _sync_series(
        self,
        conn: sqlite3.Connection,
        *,
        participant_id: str,
        device_pair_id: str,
        observation_scope: str,
        source: str,
        through_date: str,
        now: str,
        actor_account_id: str | None = None,
    ) -> dict[str, Any]:
        """한 시리즈를 처음부터 재계산하고 케이스/근거를 멱등 동기화한다."""
        if not self._participant_can_collect(conn, participant_id):
            return {"skipped": True, "reason": "participation_inactive", "new_cases": 0, "evidence_added": 0, "evidence_removed": 0}
        records = self._series_records(conn, participant_id, device_pair_id, observation_scope, source)
        if not records:
            return {"skipped": False, "empty": True, "new_cases": 0, "evidence_added": 0, "evidence_removed": 0}
        start = records[0]["date"]
        result = activity.evaluate_activity(
            records, start_date=start, end_date=through_date, final_through=through_date
        )

        # 이 시리즈/기기 쌍에서 나와야 하는 유효 근거
        desired: dict[tuple[str, str], dict[str, Any]] = {}
        for item in result["items"]:
            if item.get("activity_signal"):
                for rule in item["signal_rules"]:
                    key = (item["date"], f"activity:{rule}")
                    desired[key] = {
                        "cause": "activity_decline",
                        "rule": rule,
                        "observation_date": item["date"],
                        "detail": {
                            "source_kind": "virtual_demo",
                            "x": item["x"],
                            "m": item["m"],
                            "decrease_rate_pct": item["decrease_rate_pct"],
                            "z": item["z"],
                            "d": item["d"],
                            "s": item["s"],
                            "z_streak": item["z_streak"],
                            "d_streak": item["d_streak"],
                            "reason": item["reason"],
                        },
                    }
            if item.get("device_check_new"):
                key = (item["date"], "device_check")
                desired[key] = {
                    "cause": "device_missing",
                    "rule": "device_check",
                    "observation_date": item["date"],
                    "detail": {
                        "source_kind": "virtual_demo",
                        "missing_streak": item["missing_streak"],
                        "observation_quality": item["observation_quality"],
                        "reason": item["reason"],
                    },
                }

        existing_rows = conn.execute(
            """SELECT * FROM activity_evidence
               WHERE participant_id=? AND device_pair_id=? AND observation_scope=? AND source=?
               ORDER BY id""",
            (participant_id, device_pair_id, observation_scope, source),
        ).fetchall()
        existing_by_key: dict[tuple[str, str], sqlite3.Row] = {
            (r["observation_date"], r["rule"]): r for r in existing_rows
        }
        # 정책상 activity:rapid_drop 의 rule은 'rapid_drop'로 저장된다. desired key의 규칙 부분과 맞춘다.
        # existing_by_key의 rule은 activity_evidence.rule 값(규칙명 또는 device_check)이다.
        normalized_existing: dict[tuple[str, str], sqlite3.Row] = {}
        for r in existing_rows:
            rule_name = r["rule"]
            lookup_rule = "device_check" if r["cause"] == "device_missing" else f"activity:{rule_name}"
            normalized_existing[(r["observation_date"], lookup_rule)] = r

        new_cases = 0
        evidence_added = 0
        evidence_removed = 0
        evidence_reactivated = 0
        touched_case_ids: set[str] = set()
        new_case_ids: list[str] = []

        for key in sorted(desired.keys()):
            want = desired[key]
            obs_date, _ = key
            rule_stored = "device_check" if want["cause"] == "device_missing" else want["rule"]
            dedup_key = f"{participant_id}|{observation_scope}|{source}|{want['cause']}"
            case = conn.execute(
                "SELECT * FROM cases WHERE dedup_key=? AND is_open=1", (dedup_key,)
            ).fetchone()
            if case is None:
                case_id = _new_id("case")
                initial_status = self._initial_case_status(conn, participant_id)
                conn.execute(
                    """INSERT INTO cases(id, dedup_key, participant_id, observation_scope, source, cause,
                       device_pair_id, status, is_open, trigger_date, opened_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                    (
                        case_id,
                        dedup_key,
                        participant_id,
                        observation_scope,
                        source,
                        want["cause"],
                        device_pair_id,
                        initial_status,
                        obs_date,
                        now,
                        now,
                    ),
                )
                self._transition(conn, case_id, None, initial_status, "case_opened", actor_account_id, {"cause": want["cause"], "trigger_date": obs_date}, now)
                self._audit(conn, case_id, "case_opened", actor_account_id, {"cause": want["cause"], "trigger_date": obs_date}, now)
                new_cases += 1
                new_case_ids.append(case_id)
                if initial_status == STATUS_SW_CONFIRMED:
                    self._notify_sw(
                        conn,
                        participant_id,
                        case_id,
                        "handoff",
                        f"{CAUSE_LABELS[want['cause']]} 건이 복지사 확인 단계로 배정되었습니다.",
                        f"case_open_handoff:{case_id}",
                        now,
                    )
                case = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            case_id = case["id"]
            touched_case_ids.add(case_id)
            existing = normalized_existing.get(key)
            if existing is None:
                # 같은 케이스에 이미 비활성 근거가 있는지 확인 (unique 제약)
                inactive = conn.execute(
                    """SELECT * FROM activity_evidence WHERE case_id=? AND device_pair_id=? AND observation_date=? AND rule=?""",
                    (case_id, device_pair_id, obs_date, rule_stored),
                ).fetchone()
                if inactive is not None:
                    conn.execute(
                        """UPDATE activity_evidence SET active=1, detail_json=?, deactivated_at=NULL,
                           deactivation_reason=NULL WHERE id=?""",
                        (_json_dumps(want["detail"]), inactive["id"]),
                    )
                    evidence_reactivated += 1
                    self._audit(conn, case_id, "evidence_reactivated", actor_account_id, {"evidence_id": inactive["id"], "date": obs_date, "rule": rule_stored, "device_pair_id": device_pair_id}, now)
                else:
                    conn.execute(
                        """INSERT INTO activity_evidence(case_id, participant_id, device_pair_id, observation_scope, source,
                           observation_date, cause, rule, detail_json, active, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                        (
                            case_id,
                            participant_id,
                            device_pair_id,
                            observation_scope,
                            source,
                            obs_date,
                            want["cause"],
                            rule_stored,
                            _json_dumps(want["detail"]),
                            now,
                        ),
                    )
                    evidence_added += 1
                    self._audit(conn, case_id, "evidence_added", actor_account_id, {"date": obs_date, "rule": rule_stored, "device_pair_id": device_pair_id}, now)
                if case["trigger_date"] > obs_date:
                    conn.execute("UPDATE cases SET trigger_date=?, updated_at=? WHERE id=?", (obs_date, now, case_id))
            else:
                # 이미 활성 근거: 상세만 갱신(새 근거/알림 없음)
                if existing["case_id"] == case_id and existing["detail_json"] != _json_dumps(want["detail"]):
                    conn.execute(
                        "UPDATE activity_evidence SET detail_json=? WHERE id=?",
                        (_json_dumps(want["detail"]), existing["id"]),
                    )

        # 더 이상 계산되지 않는 기존 활성 근거 비활성화
        for key, row in normalized_existing.items():
            if row["active"] != 1:
                continue
            if key in desired:
                continue
            conn.execute(
                """UPDATE activity_evidence SET active=0, deactivated_at=?, deactivation_reason=?
                   WHERE id=?""",
                (now, "recomputed_absent", row["id"]),
            )
            evidence_removed += 1
            touched_case_ids.add(row["case_id"])
            self._audit(conn, row["case_id"], "evidence_removed", actor_account_id, {"evidence_id": row["id"], "date": row["observation_date"], "rule": row["rule"], "reason": "recomputed_absent"}, now)

        # 모든 유효 근거가 사라진 경우에만 재검토 표시(상태/상담/응답/ID 보존, 재발송 없음)
        for case_id in sorted(touched_case_ids):
            case = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if case is None or case["status"] == STATUS_WITHDRAWN or case["is_open"] != 1:
                continue
            active_count = conn.execute(
                "SELECT COUNT(*) AS c FROM activity_evidence WHERE case_id=? AND active=1", (case_id,)
            ).fetchone()["c"]
            if active_count == 0 and case["review_required"] != 1:
                conn.execute(
                    "UPDATE cases SET review_required=1, review_reason=?, updated_at=? WHERE id=?",
                    ("정정으로 모든 유효 근거가 사라짐 — 재검토 필요(재발송 없음)", now, case_id),
                )
                self._audit(conn, case_id, "review_required", actor_account_id, {"reason": "all_evidence_inactive", "resend_count": 0}, now)

        return {
            "skipped": False,
            "new_cases": new_cases,
            "new_case_ids": new_case_ids,
            "evidence_added": evidence_added,
            "evidence_removed": evidence_removed,
            "evidence_reactivated": evidence_reactivated,
            "activity_signals": result["activity_signals"],
            "device_checks": result["device_checks"],
            "final_state": result["final_state"],
        }

    def sync_participant(self, participant_id: str, through_date: str | None = None, actor_account_id: str | None = None) -> dict[str, Any]:
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        with self._write() as conn:
            if not self._participant_can_collect(conn, participant_id):
                return {"skipped": True, "reason": "participation_inactive"}
            pairs = conn.execute(
                "SELECT DISTINCT device_pair_id, observation_scope, source FROM observation_days WHERE participant_id=? ORDER BY device_pair_id",
                (participant_id,),
            ).fetchall()
            now = now_iso()
            results = []
            for p in pairs:
                results.append(
                    self._sync_series(
                        conn,
                        participant_id=participant_id,
                        device_pair_id=p["device_pair_id"],
                        observation_scope=p["observation_scope"],
                        source=p["source"],
                        through_date=through,
                        now=now,
                        actor_account_id=actor_account_id,
                    )
                )
            return {"through_date": through, "series": results}

    def ingest_observation(
        self,
        participant_id: str,
        *,
        device_pair_id: str,
        observation_scope: str,
        source: str,
        date_value: str,
        scheduled: Any = True,
        quality: Any = "valid",
        steps: Any = None,
        actor_account_id: str | None = "system",
        reason: str | None = None,
        through_date: str | None = None,
    ) -> dict[str, Any]:
        """일별 관측 입력/정정. 같은 날짜·같은 내용은 무시, 다르면 정정 이력 후 재계산."""
        day = _parse_iso_date(date_value, "date")
        scheduled_b, quality_s, steps_v = _validate_observation_fields(scheduled, quality, steps)
        through = _parse_iso_date(through_date or max(day, DEMO_DEADLINE_DATE), "through_date")
        with self._write() as conn:
            participant = conn.execute("SELECT * FROM participants WHERE id=?", (participant_id,)).fetchone()
            if participant is None:
                raise ServiceError("not_found", "참여자를 찾을 수 없습니다.", 404)
            if participant["withdrawn_at"] is not None or participant["participation_consent"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 수집·판정이 중단된 참여자입니다.", 409)
            if conn.execute("SELECT 1 FROM device_pairs WHERE id=?", (device_pair_id,)).fetchone() is None:
                conn.execute(
                    "INSERT INTO device_pairs(id, participant_id, label, source, created_at) VALUES (?, ?, ?, ?, ?)",
                    (device_pair_id, participant_id, f"등록 기기 쌍 {device_pair_id}", source, now_iso()),
                )
            existing = conn.execute(
                """SELECT * FROM observation_days WHERE participant_id=? AND device_pair_id=? AND observation_scope=?
                   AND source=? AND date=?""",
                (participant_id, device_pair_id, observation_scope, source, day),
            ).fetchone()
            now = now_iso()
            before = _row_to_dict(existing)
            after = {
                "date": day,
                "scheduled": scheduled_b,
                "steps": steps_v,
                "quality": quality_s,
            }
            if existing is not None and (
                bool(existing["scheduled"]) == scheduled_b
                and existing["steps"] == steps_v
                and existing["quality"] == quality_s
            ):
                return {
                    "changed": False,
                    "duplicate_ignored": True,
                    "correction": False,
                    "participant_id": participant_id,
                    "device_pair_id": device_pair_id,
                    "date": day,
                    "observation": after,
                    "sync": None,
                }
            if existing is None:
                conn.execute(
                    """INSERT INTO observation_days(participant_id, device_pair_id, observation_scope, source,
                       date, scheduled, steps, quality, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        participant_id,
                        device_pair_id,
                        observation_scope,
                        source,
                        day,
                        1 if scheduled_b else 0,
                        steps_v,
                        quality_s,
                        now,
                        now,
                    ),
                )
                correction = False
            else:
                conn.execute(
                    """UPDATE observation_days SET scheduled=?, steps=?, quality=?, updated_at=?
                       WHERE participant_id=? AND device_pair_id=? AND observation_scope=? AND source=? AND date=?""",
                    (
                        1 if scheduled_b else 0,
                        steps_v,
                        quality_s,
                        now,
                        participant_id,
                        device_pair_id,
                        observation_scope,
                        source,
                        day,
                    ),
                )
                conn.execute(
                    """INSERT INTO observation_corrections(participant_id, device_pair_id, observation_scope, source, date,
                       before_json, after_json, actor_account_id, reason, corrected_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        participant_id,
                        device_pair_id,
                        observation_scope,
                        source,
                        day,
                        _json_dumps(before),
                        _json_dumps(after),
                        actor_account_id,
                        reason,
                        now,
                    ),
                )
                correction = True
            sync = self._sync_series(
                conn,
                participant_id=participant_id,
                device_pair_id=device_pair_id,
                observation_scope=observation_scope,
                source=source,
                through_date=through,
                now=now,
                actor_account_id=actor_account_id,
            )
            return {
                "changed": True,
                "duplicate_ignored": False,
                "correction": correction,
                "participant_id": participant_id,
                "device_pair_id": device_pair_id,
                "date": day,
                "observation": after,
                "sync": sync,
            }

    @staticmethod
    def _demo_pair_id(participant_id: str) -> str:
        """기존 A/B/C 가상 일별 시리즈의 고정 기기 쌍(실시간 기기 등록과 무관)."""
        return f"DEMO-PAIR-{participant_id}"

    def get_engine_result(self, participant_id: str, through_date: str | None = None, *, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        own = conn is None
        c = self._connect() if own else conn
        try:
            pair_id = self._demo_pair_id(participant_id)
            records = self._series_records(c, participant_id, pair_id, OBSERVATION_SCOPE, DEMO_SOURCE)
            if not records:
                return {"items": [], "activity_signals": [], "device_checks": []}
            return activity.evaluate_activity(
                records, start_date=records[0]["date"], end_date=through, final_through=through
            )
        finally:
            if own:
                c.close()

    # ----------------------------------------------------------- auth
    def authenticate_device(self, token: str | None) -> None:
        if not self.device_token:
            raise ServiceError("device_token_unconfigured", "센서 수신 기기 토큰이 서버에 설정되지 않았습니다.", 503)
        if not token or not secrets.compare_digest(str(token), str(self.device_token)):
            raise ServiceError("device_auth_failed", "기기 인증에 실패했습니다.", 401)

    def login(self, account_id: str) -> dict[str, Any]:
        with self._write() as conn:
            account = conn.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if account is None:
                raise ServiceError("invalid_account", "데모 계정을 찾을 수 없습니다.", 401)
            token = secrets.token_urlsafe(32)
            now = datetime.now(timezone.utc)
            created_at = now.isoformat(timespec="seconds")
            expires_at = (now + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token, account_id, created_at, expires_at),
            )
            return {
                "token": token,
                "expires_at": expires_at,
                "account": self._public_account(conn, account),
            }

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._write() as conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))

    def authenticate(self, token: str | None) -> dict[str, Any]:
        if not token:
            raise ServiceError("login_required", "로그인이 필요합니다.", 401)
        with self._read() as conn:
            row = conn.execute(
                """SELECT s.token, s.expires_at, a.* FROM sessions s JOIN accounts a ON a.id=s.account_id
                   WHERE s.token=?""",
                (token,),
            ).fetchone()
            if row is None:
                raise ServiceError("login_required", "로그인이 필요합니다.", 401)
            expires = datetime.fromisoformat(row["expires_at"])
            if expires <= datetime.now(timezone.utc):
                raise ServiceError("session_expired", "세션이 만료되었습니다. 다시 로그인해 주세요.", 401)
            return self._public_account(conn, row) | {"token": token, "expires_at": row["expires_at"]}

    def _public_account(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        data = {
            "id": row["id"],
            "role": row["role"],
            "display_name": row["display_name"],
            "title": row["title"],
            "participant_id": row["participant_id"],
        }
        if row["role"] == "social_worker":
            data["assigned_participant_ids"] = [
                r["participant_id"]
                for r in conn.execute(
                    "SELECT participant_id FROM social_worker_assignments WHERE account_id=? ORDER BY participant_id",
                    (row["id"],),
                ).fetchall()
            ]
        if row["role"] == "guardian":
            data["guardian_of"] = [
                r["participant_id"]
                for r in conn.execute(
                    "SELECT participant_id FROM guardian_links WHERE guardian_account_id=? AND active=1 ORDER BY participant_id",
                    (row["id"],),
                ).fetchall()
            ]
        return data

    def list_demo_accounts(self) -> list[dict[str, Any]]:
        with self._read() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY sort_order, id").fetchall()
            return [self._public_account(conn, r) for r in rows]

    # -------------------------------------------------------- access checks
    def _get_participant(self, conn: sqlite3.Connection, participant_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM participants WHERE id=?", (participant_id,)).fetchone()
        if row is None:
            raise ServiceError("not_found", "참여자를 찾을 수 없습니다.", 404)
        return row

    def _get_case(self, conn: sqlite3.Connection, case_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise ServiceError("not_found", "상담 건을 찾을 수 없습니다.", 404)
        return row

    def _assert_sw_assigned(self, conn: sqlite3.Connection, account: dict[str, Any], participant_id: str) -> None:
        if account["role"] != "social_worker":
            raise ServiceError("forbidden", "복지사 계정만 접근할 수 있습니다.", 403)
        allowed = conn.execute(
            "SELECT 1 FROM social_worker_assignments WHERE account_id=? AND participant_id=?",
            (account["id"], participant_id),
        ).fetchone()
        if allowed is None:
            raise ServiceError("forbidden", "담당 대상이 아니어서 접근할 수 없습니다.", 403)

    def _assert_elder_self(self, account: dict[str, Any], participant_id: str) -> None:
        if account["role"] != "elder" or account.get("participant_id") != participant_id:
            raise ServiceError("forbidden", "본인 계정만 접근할 수 있습니다.", 403)

    def _guardian_link(self, conn: sqlite3.Connection, account: dict[str, Any], participant_id: str, share_token: str | None = None) -> sqlite3.Row:
        if account["role"] != "guardian":
            raise ServiceError("forbidden", "보호자 계정만 접근할 수 있습니다.", 403)
        link = conn.execute(
            "SELECT * FROM guardian_links WHERE guardian_account_id=? AND participant_id=?",
            (account["id"], participant_id),
        ).fetchone()
        if link is None or link["active"] != 1:
            raise ServiceError("sharing_inactive", "공유가 중단되어 보호자 접근이 차단되었습니다.", 403)
        p = conn.execute("SELECT * FROM participants WHERE id=?", (participant_id,)).fetchone()
        if (
            p is None
            or p["sharing_consent"] != 1
            or p["sharing_revoked_at"] is not None
            or p["sharing_expired_at"] is not None
            or p["withdrawn_at"] is not None
        ):
            raise ServiceError("sharing_inactive", "공유가 중단되어 보호자 접근이 차단되었습니다.", 403)
        if share_token is not None and not secrets.compare_digest(str(share_token), str(link["share_token"])):
            raise ServiceError("stale_share_link", "이전 공유 링크는 더 이상 유효하지 않습니다.", 403)
        return link

    def _guardian_active_participant(self, conn: sqlite3.Connection, account: dict[str, Any], share_token: str | None = None) -> sqlite3.Row:
        if account["role"] != "guardian":
            raise ServiceError("forbidden", "보호자 계정만 접근할 수 있습니다.", 403)
        link = conn.execute(
            "SELECT * FROM guardian_links WHERE guardian_account_id=? AND active=1 ORDER BY participant_id LIMIT 1",
            (account["id"],),
        ).fetchone()
        if link is None:
            raise ServiceError("sharing_inactive", "공유가 중단되어 보호자 접근이 차단되었습니다.", 403)
        self._guardian_link(conn, account, link["participant_id"], share_token)
        return self._get_participant(conn, link["participant_id"])

    # --------------------------------------------------- snapshot builders
    def _series_observation_rows(self, conn: sqlite3.Connection, participant_id: str, through: str) -> list[sqlite3.Row]:
        pair_id = self._demo_pair_id(participant_id)
        return conn.execute(
            """SELECT date, scheduled, steps, quality FROM observation_days
               WHERE participant_id=? AND device_pair_id=? AND observation_scope=? AND source=? AND date<=?
               ORDER BY date""",
            (participant_id, pair_id, OBSERVATION_SCOPE, DEMO_SOURCE, through),
        ).fetchall()

    def _case_summary(self, conn: sqlite3.Connection, case: sqlite3.Row, include_internal: bool = False) -> dict[str, Any]:
        active_count = conn.execute(
            "SELECT COUNT(*) AS c FROM activity_evidence WHERE case_id=? AND active=1", (case["id"],)
        ).fetchone()["c"]
        total_count = conn.execute(
            "SELECT COUNT(*) AS c FROM activity_evidence WHERE case_id=?", (case["id"],)
        ).fetchone()["c"]
        data = {
            "id": case["id"],
            "participant_id": case["participant_id"],
            "cause": case["cause"],
            "cause_label": CAUSE_LABELS.get(case["cause"], case["cause"]),
            "status": case["status"],
            "status_label": STATUS_LABELS.get(case["status"], case["status"]),
            "is_open": bool(case["is_open"]),
            "trigger_date": case["trigger_date"],
            "review_required": bool(case["review_required"]),
            "review_reason": case["review_reason"],
            "active_evidence_count": active_count,
            "opened_at": case["opened_at"],
            "updated_at": case["updated_at"],
            "recontact_planned_at": case["recontact_planned_at"],
        }
        if include_internal:
            data.update(
                {
                    "dedup_key": case["dedup_key"],
                    "observation_scope": case["observation_scope"],
                    "source": case["source"],
                    "device_pair_id": case["device_pair_id"],
                    "total_evidence_count": total_count,
                }
            )
        return data

    def _snapshot(self, conn: sqlite3.Connection, participant_id: str, through: str | None = None) -> dict[str, Any]:
        through = _parse_iso_date(through or DEMO_DEADLINE_DATE, "through_date")
        participant = self._get_participant(conn, participant_id)
        evaluation = self.get_engine_result(participant_id, through, conn=conn)
        items = evaluation["items"]
        latest = items[-1] if items else None
        obs_rows = self._series_observation_rows(conn, participant_id, through)
        baseline_values = []
        recent_days = []
        if latest is not None:
            idx = latest["day_index"] - 1
            baseline_values = [
                {"date": it["date"], "steps": it["steps"], "observation_quality": it["observation_quality"]}
                for it in items[: max(0, idx)][-28:]
            ]
            recent_days = [
                {
                    "date": it["date"],
                    "day_index": it["day_index"],
                    "steps": it["steps"],
                    "m": it["m"],
                    "decrease_rate_pct": it["decrease_rate_pct"],
                    "z": it["z"],
                    "s": it["s"],
                    "observation_quality": it["observation_quality"],
                    "activity_status": it["activity_status"],
                    "activity_signal": it["activity_signal"],
                    "signal_rules": it["signal_rules"],
                    "signal_type": it["signal_type"],
                    "device_check": it["device_check"],
                    "reason": it["reason"],
                    "next_action": it["next_action"],
                }
                for it in items[-5:]
            ]
        cases = [
            self._case_summary(conn, r, include_internal=True)
            for r in conn.execute(
                "SELECT * FROM cases WHERE participant_id=? ORDER BY opened_at, id", (participant_id,)
            ).fetchall()
        ]
        case = cases[0] if cases else None
        guardian_responses = []
        consultation = None
        welfare_evidence = []
        if case:
            guardian_responses = [
                {
                    "id": r["id"],
                    "case_id": r["case_id"],
                    "guardian_account_id": r["guardian_account_id"],
                    "response_type": r["response_type"],
                    "response_label": GUARDIAN_RESPONSE_LABELS.get(r["response_type"], r["response_type"]),
                    "message": r["message"],
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    "SELECT * FROM guardian_responses WHERE case_id=? ORDER BY id", (case["id"],)
                ).fetchall()
            ]
            c = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case["id"],)).fetchone()
            if c is not None:
                consultation = self._consultation_dict(conn, c)
            welfare_evidence = [
                self._welfare_evidence_dict(r)
                for r in conn.execute(
                    "SELECT * FROM welfare_evidence WHERE case_id=? AND active=1 ORDER BY id", (case["id"],)
                ).fetchall()
            ]
        latest_quality = latest["observation_quality"] if latest else "데이터 없음"
        collection_state = {
            "유효": "valid",
            "데이터 없음": "missing",
            "관측 불충분": "insufficient",
            "관측 예정 아님": "not_scheduled",
        }.get(latest_quality, "missing")
        last_obs_date = max((r["date"] for r in obs_rows), default=None)
        # 마지막 '유효' 관측일
        last_valid_date = None
        for r in reversed(obs_rows):
            if r["quality"] == "valid" and r["steps"] is not None:
                last_valid_date = r["date"]
                break
        share_active = (
            participant["sharing_consent"] == 1
            and participant["sharing_revoked_at"] is None
            and participant["sharing_expired_at"] is None
            and participant["withdrawn_at"] is None
        )
        return {
            "participant": {
                "id": participant["id"],
                "display_name": participant["display_name"],
                "is_virtual": bool(participant["is_virtual"]),
                "participation_consent": bool(participant["participation_consent"]),
                "sharing_consent": bool(participant["sharing_consent"]),
                "sharing_active": share_active,
                "sharing_revoked_at": participant["sharing_revoked_at"],
                "sharing_expired_at": participant["sharing_expired_at"],
                "withdrawn_at": participant["withdrawn_at"],
            },
            "demo": {
                "kind": "virtual_demo",
                "label": "가상 시연 · 30일차 마감",
                "start_date": DEMO_START_DATE,
                "deadline_date": DEMO_DEADLINE_DATE,
                "through_date": through,
                "source": SOURCE_LABEL,
                "device_pair_id": f"DEMO-PAIR-{participant_id}",
                "test_schedule_version": TEST_SCHEDULE_VERSION,
            },
            "baseline": {
                "m": latest["m"] if latest else None,
                "mad": self._mad_for(latest, items) if latest else None,
                "sigma": self._sigma_for(latest, items) if latest else None,
                "days": latest["baseline_days"] if latest else 0,
                "values": baseline_values,
            },
            "today": {
                "date": through,
                "day_index": latest["day_index"] if latest else None,
                "steps": latest["steps"] if latest else None,
                "m": latest["m"] if latest else None,
                "decrease_rate_pct": latest["decrease_rate_pct"] if latest else None,
                "z": latest["z"] if latest else None,
                "d": latest["d"] if latest else None,
                "s": latest["s"] if latest else None,
                "z_streak": latest["z_streak"] if latest else 0,
                "d_streak": latest["d_streak"] if latest else 0,
                "observation_quality": latest_quality,
                "collection_state": collection_state,
                "activity_status": latest["activity_status"] if latest else "판정 보류",
                "activity_signal": bool(latest["activity_signal"]) if latest else False,
                "signal_rules": latest["signal_rules"] if latest else [],
                "signal_type": latest["signal_type"] if latest else None,
                "device_check": bool(latest["device_check"]) if latest else False,
                "missing_streak": latest["missing_streak"] if latest else 0,
                "reason": latest["reason"] if latest else "관측 자료 없음",
                "next_action": latest["next_action"] if latest else "관측 확인",
            },
            "recent_days": recent_days,
            "timeline": [
                {
                    "date": it["date"],
                    "day_index": it["day_index"],
                    "steps": it["steps"],
                    "m": it["m"],
                    "observation_quality": it["observation_quality"],
                    "activity_status": it["activity_status"],
                    "activity_signal": it["activity_signal"],
                    "signal_rules": it["signal_rules"],
                    "device_check": it["device_check"],
                    "s": it["s"],
                    "z": it["z"],
                }
                for it in items
            ],
            "last_observation_date": last_obs_date,
            "last_valid_observation_date": last_valid_date,
            "case": case,
            "cases": cases,
            "guardian_response": guardian_responses[-1] if guardian_responses else None,
            "guardian_responses": guardian_responses,
            "consultation": consultation,
            "welfare_evidence": welfare_evidence,
            "evaluation": {
                "activity_signals": evaluation["activity_signals"],
                "device_checks": evaluation["device_checks"],
                "final_state": evaluation["final_state"],
            },
        }

    @staticmethod
    def _mad_for(latest: dict[str, Any], items: list[dict[str, Any]]) -> float | None:
        if latest.get("day_index") is None:
            return None
        vals = [it["steps"] for it in items[: latest["day_index"] - 1][-28:] if it.get("steps") is not None]
        if len(vals) < 2:
            return None
        m = sorted(vals)[len(vals) // 2] if len(vals) % 2 else (sorted(vals)[len(vals) // 2 - 1] + sorted(vals)[len(vals) // 2]) / 2
        devs = sorted(abs(v - m) for v in vals)
        return float(devs[len(devs) // 2] if len(devs) % 2 else (devs[len(devs) // 2 - 1] + devs[len(devs) // 2]) / 2)

    @staticmethod
    def _sigma_for(latest: dict[str, Any], items: list[dict[str, Any]]) -> float | None:
        if latest.get("day_index") is None:
            return None
        vals = [it["steps"] for it in items[: latest["day_index"] - 1][-28:] if it.get("steps") is not None]
        if len(vals) < 2:
            return None
        m = sum(vals) / len(vals)
        return (sum((v - m) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5

    def _consultation_dict(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        revisions = conn.execute(
            "SELECT version, editor_account_id, created_at, payload_json FROM consultation_revisions WHERE consultation_id=? ORDER BY version",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "case_id": row["case_id"],
            "author_account_id": row["author_account_id"],
            "consultation_text": row["consultation_text"],
            "desired_support": row["desired_support"],
            "recontact_date": row["recontact_date"],
            "service_usage_status": row["service_usage_status"],
            "service_usage_label": USAGE_LABELS.get(row["service_usage_status"], row["service_usage_status"]),
            "recommendation_json": _loads(row["recommendation_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "version": row["version"],
            "history": [
                {
                    "version": r["version"],
                    "editor_account_id": r["editor_account_id"],
                    "created_at": r["created_at"],
                    "payload": _loads(r["payload_json"], {}),
                }
                for r in revisions
            ],
        }

    def _welfare_evidence_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "case_id": row["case_id"],
            "evidence_key": row["evidence_key"],
            "kind": row["kind"],
            "service_id": row["service_id"],
            "org_id": row["org_id"],
            "snapshot": _loads(row["snapshot_json"], {}),
            "attached_by": row["attached_by"],
            "attached_at": row["attached_at"],
            "active": bool(row["active"]),
        }

    # ------------------------------------------------------- read endpoints
    def get_dashboard(self, account: dict[str, Any], through_date: str | None = None) -> dict[str, Any]:
        if account["role"] != "social_worker":
            raise ServiceError("forbidden", "복지사 계정만 대시보드에 접근할 수 있습니다.", 403)
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        with self._read() as conn:
            assigned = [
                r["participant_id"]
                for r in conn.execute(
                    "SELECT participant_id FROM social_worker_assignments WHERE account_id=? ORDER BY participant_id",
                    (account["id"],),
                ).fetchall()
            ]
            snaps = [self._snapshot(conn, pid, through) for pid in assigned]
            notifications = [
                dict(r)
                for r in conn.execute(
                    """SELECT n.* FROM notifications n LEFT JOIN cases c ON c.id=n.case_id
                       WHERE n.account_id=? AND (n.case_id IS NULL OR c.participant_id IN (
                           SELECT participant_id FROM social_worker_assignments WHERE account_id=?
                       )) ORDER BY n.id DESC LIMIT 20""",
                    (account["id"], account["id"]),
                ).fetchall()
            ]
        return {
            "demo": {
                "label": "가상 시연 · 30일차 마감",
                "start_date": DEMO_START_DATE,
                "deadline_date": DEMO_DEADLINE_DATE,
                "through_date": through,
                "source": SOURCE_LABEL,
                "note": "모든 인물·걸음 수·응답은 가상 시연 자료입니다.",
            },
            "account": account,
            "participants": snaps,
            "notifications": notifications,
            "score_rubric": self._score_rubric(),
        }

    @staticmethod
    def _score_rubric() -> dict[str, Any]:
        return {
            "weights": {"activity": 40, "stability": 20, "welfare_gap": 30, "environment": 10},
            "total": None,
            "total_display": "— (산식·근거 부족으로 합산 보류)",
            "items": [
                {"key": "activity", "label": "활동", "weight": 40, "status": "산식 없음", "missing": "배점 산식과 근거 지표 미확정"},
                {"key": "stability", "label": "안정성", "weight": 20, "status": "근거 없음", "missing": "안정성 근거 없음(낙상·주거 등 미수집)"},
                {"key": "welfare_gap", "label": "복지 공백", "weight": 30, "status": "근거 없음", "missing": "공백 판정 근거 없음(서비스 이용 미확인)"},
                {"key": "environment", "label": "환경", "weight": 10, "status": "근거 없음", "missing": "환경 자료 없음(날씨·주거 등 미연결)"},
            ],
            "missing": ["활동 40점 산식", "안정성 20점 근거", "복지 공백 30점 근거", "환경 10점 근거"],
            "note": "근거와 산식이 없는 항목은 0점으로 채우지 않고 총점을 비웁니다.",
        }

    def get_case_detail(self, account: dict[str, Any], case_id: str, through_date: str | None = None) -> dict[str, Any]:
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        with self._read() as conn:
            case = self._get_case(conn, case_id)
            if account["role"] == "social_worker":
                self._assert_sw_assigned(conn, account, case["participant_id"])
                snap = self._snapshot(conn, case["participant_id"], through)
                evidence = [
                    {
                        "id": r["id"],
                        "device_pair_id": r["device_pair_id"],
                        "observation_date": r["observation_date"],
                        "cause": r["cause"],
                        "rule": r["rule"],
                        "active": bool(r["active"]),
                        "detail": _loads(r["detail_json"], {}),
                        "created_at": r["created_at"],
                        "deactivated_at": r["deactivated_at"],
                        "deactivation_reason": r["deactivation_reason"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM activity_evidence WHERE case_id=? ORDER BY observation_date, id", (case["id"],)
                    ).fetchall()
                ]
                transitions = [
                    {
                        "id": r["id"],
                        "from_status": r["from_status"],
                        "from_label": STATUS_LABELS.get(r["from_status"], r["from_status"]) if r["from_status"] else None,
                        "to_status": r["to_status"],
                        "to_label": STATUS_LABELS.get(r["to_status"], r["to_status"]),
                        "event": r["event"],
                        "actor_account_id": r["actor_account_id"],
                        "detail": _loads(r["detail_json"], {}),
                        "created_at": r["created_at"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM case_transitions WHERE case_id=? ORDER BY id", (case["id"],)
                    ).fetchall()
                ]
                audit = [
                    {
                        "id": r["id"],
                        "event_type": r["event_type"],
                        "actor_account_id": r["actor_account_id"],
                        "detail": _loads(r["detail_json"], {}),
                        "created_at": r["created_at"],
                    }
                    for r in conn.execute(
                        "SELECT * FROM case_audit WHERE case_id=? ORDER BY id", (case["id"],)
                    ).fetchall()
                ]
                guardian_link = conn.execute(
                    "SELECT * FROM guardian_links WHERE participant_id=? AND active=1 ORDER BY guardian_account_id LIMIT 1",
                    (case["participant_id"],),
                ).fetchone()
                return {
                    "mode": "social_worker",
                    "demo": snap["demo"],
                    "case": self._case_summary(conn, case, include_internal=True),
                    "participant": snap["participant"],
                    "baseline": snap["baseline"],
                    "today": snap["today"],
                    "recent_days": snap["recent_days"],
                    "timeline": snap["timeline"],
                    "last_observation_date": snap["last_observation_date"],
                    "last_valid_observation_date": snap["last_valid_observation_date"],
                    "evidence": evidence,
                    "transitions": transitions,
                    "audit": audit,
                    "guardian_response": snap["guardian_response"],
                    "guardian_responses": snap["guardian_responses"],
                    "consultation": snap["consultation"],
                    "welfare_evidence": snap["welfare_evidence"],
                    "share": {
                        "active": snap["participant"]["sharing_active"],
                        "guardian_account_id": guardian_link["guardian_account_id"] if guardian_link else None,
                        "share_token": guardian_link["share_token"] if (guardian_link and snap["participant"]["sharing_active"]) else None,
                    },
                    "score_rubric": self._score_rubric(),
                    "allowed_actions": self._allowed_actions(conn, case, snap),
                    "ai": {"enabled": False, "calls": 0, "note": "앱 LLM 기본 꺼짐 — 호출 0회"},
                }
            if account["role"] == "elder":
                self._assert_elder_self(account, case["participant_id"])
                snap = self._snapshot(conn, case["participant_id"], through)
                return self._limited_case_view(conn, snap, "elder")
            if account["role"] == "guardian":
                self._guardian_link(conn, account, case["participant_id"])
                snap = self._snapshot(conn, case["participant_id"], through)
                return self._limited_case_view(conn, snap, "guardian")
            raise ServiceError("forbidden", "접근 권한이 없습니다.", 403)

    def _limited_case_view(self, conn: sqlite3.Connection, snap: dict[str, Any], mode: str) -> dict[str, Any]:
        case = snap["case"]
        participant_id = snap["participant"]["id"]
        responses = snap["guardian_responses"] if mode == "guardian" else []
        if mode == "elder":
            # 어르신 본인: 본인 상태와 자기 응답만. 복지사 상담 원문/내부 근거는 제외.
            own_responses = [
                {
                    "id": r["id"],
                    "response_type": r["response_type"],
                    "message": r["message"],
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    "SELECT * FROM elder_responses WHERE participant_id=? ORDER BY id DESC LIMIT 10", (participant_id,)
                ).fetchall()
            ]
        else:
            own_responses = []
        limited_case = None
        if case:
            limited_case = {
                "id": case["id"],
                "cause": case["cause"],
                "cause_label": case["cause_label"],
                "status": case["status"],
                "status_label": case["status_label"],
                "trigger_date": case["trigger_date"],
                "review_required": case["review_required"],
            }
        return {
            "mode": mode,
            "demo": snap["demo"],
            "participant": snap["participant"],
            "case": limited_case,
            "today": {
                "date": snap["today"]["date"],
                "day_index": snap["today"]["day_index"],
                "steps": snap["today"]["steps"],
                "observation_quality": snap["today"]["observation_quality"],
                "collection_state": snap["today"]["collection_state"],
                "activity_status": snap["today"]["activity_status"],
                "activity_signal": snap["today"]["activity_signal"],
                "reason": snap["today"]["reason"],
                "next_action": snap["today"]["next_action"],
                "missing_streak": snap["today"]["missing_streak"],
                "decrease_rate_pct": snap["today"]["decrease_rate_pct"],
                "m": snap["today"]["m"],
                "device_check": snap["today"]["device_check"],
            },
            "guardian_responses": responses,
            "own_responses": own_responses,
            "share_active": snap["participant"]["sharing_active"],
        }

    def _allowed_actions(self, conn: sqlite3.Connection, case: sqlite3.Row, snap: dict[str, Any]) -> list[str]:
        actions: list[str] = []
        if case["is_open"] != 1 or case["status"] == STATUS_WITHDRAWN:
            return actions
        if case["status"] == STATUS_GUARDIAN_RESPONDED:
            actions.append("confirm_guardian_response")
        if case["status"] in (STATUS_SW_CONFIRMED, STATUS_CONSULT_SAVED, STATUS_RECONTACT_PLANNED):
            actions.append("save_consultation")
        if case["status"] == STATUS_CONSULT_SAVED and snap.get("consultation"):
            actions.append("plan_recontact")
        if case["status"] == STATUS_RECONTACT_PLANNED:
            actions.append("edit_consultation")
        if snap["participant"]["sharing_active"]:
            actions.append("simulate_sharing_events")
        actions.extend(["simulate_guardian_unavailable", "simulate_virtual_high_risk"])
        return sorted(set(actions))

    def get_elder_overview(self, account: dict[str, Any], through_date: str | None = None) -> dict[str, Any]:
        if account["role"] != "elder" or not account.get("participant_id"):
            raise ServiceError("forbidden", "어르신 본인 계정만 접근할 수 있습니다.", 403)
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        with self._read() as conn:
            snap = self._snapshot(conn, account["participant_id"], through)
            responses = [
                {
                    "id": r["id"],
                    "response_type": r["response_type"],
                    "message": r["message"],
                    "case_id": r["case_id"],
                    "created_at": r["created_at"],
                }
                for r in conn.execute(
                    "SELECT * FROM elder_responses WHERE participant_id=? ORDER BY id DESC LIMIT 10",
                    (account["participant_id"],),
                ).fetchall()
            ]
            notifications = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM notifications WHERE account_id=? ORDER BY id DESC LIMIT 20", (account["id"],)
                ).fetchall()
            ]
        return {
            "mode": "elder",
            "demo": snap["demo"],
            "account": account,
            "participant": snap["participant"],
            "today": snap["today"],
            "case": {
                "id": snap["case"]["id"],
                "cause": snap["case"]["cause"],
                "cause_label": snap["case"]["cause_label"],
                "status": snap["case"]["status"],
                "status_label": snap["case"]["status_label"],
                "review_required": snap["case"]["review_required"],
            }
            if snap["case"]
            else None,
            "my_responses": responses,
            "check_in_question": "오늘 식사나 외출에 불편함이 있으셨나요?",
            "notifications": notifications,
            "ai": {"enabled": False, "calls": 0, "note": "앱 LLM 기본 꺼짐 — 호출 0회"},
        }

    def get_guardian_summary(self, account: dict[str, Any], participant_id: str | None = None, share_token: str | None = None, through_date: str | None = None) -> dict[str, Any]:
        through = _parse_iso_date(through_date or DEMO_DEADLINE_DATE, "through_date")
        with self._read() as conn:
            if participant_id:
                link = self._guardian_link(conn, account, participant_id, share_token)
                pid = participant_id
            else:
                p = self._guardian_active_participant(conn, account, share_token)
                pid = p["id"]
                link = self._guardian_link(conn, account, pid, share_token)
            snap = self._snapshot(conn, pid, through)
            case = snap["case"]
            own_responses = snap["guardian_responses"]
            guardian_notifications = []
            if snap["participant"]["sharing_active"]:
                guardian_notifications = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM notifications WHERE account_id=? AND (case_id=? OR case_id IS NULL) ORDER BY id DESC LIMIT 20",
                        (account["id"], case["id"] if case else "__none__"),
                    ).fetchall()
                ]
        # 보호자에게는 동의된 요약과 자기 응답만 제공(상담 원문·내부 근거·타인 응답 제외)
        return {
            "mode": "guardian",
            "demo": snap["demo"],
            "account": account,
            "participant": {
                "id": snap["participant"]["id"],
                "display_name": snap["participant"]["display_name"],
                "is_virtual": snap["participant"]["is_virtual"],
                "sharing_active": snap["participant"]["sharing_active"],
                "sharing_consent": snap["participant"]["sharing_consent"],
            },
            "share_link": {
                "share_token": link["share_token"],
                "active": snap["participant"]["sharing_active"],
                "note": "이전 링크는 공유 철회·만료 시 즉시 무효화됩니다.",
            },
            "summary": {
                "today_steps": snap["today"]["steps"],
                "baseline_m": snap["today"]["m"],
                "decrease_rate_pct": snap["today"]["decrease_rate_pct"],
                "collection_state": snap["today"]["collection_state"],
                "observation_quality": snap["today"]["observation_quality"],
                "activity_status": snap["today"]["activity_status"],
                "activity_signal": snap["today"]["activity_signal"],
                "device_check": snap["today"]["device_check"],
                "reason": snap["today"]["reason"],
                "next_action": snap["today"]["next_action"],
                "last_observation_date": snap["last_observation_date"],
                "guardian_check_in": "오늘 어르신의 식사나 외출에 평소와 다른 점이 있으셨나요?",
            },
            "case": {
                "id": case["id"],
                "cause": case["cause"],
                "cause_label": case["cause_label"],
                "status": case["status"],
                "status_label": case["status_label"],
                "trigger_date": case["trigger_date"],
                "review_required": case["review_required"],
            }
            if case
            else None,
            "my_responses": own_responses,
            "notifications": guardian_notifications,
            "actual_push": False,
            "push_note": "실제 푸시는 보내지 않습니다. 시연 계정에서만 확인합니다.",
        }

    def get_notifications(self, account: dict[str, Any]) -> list[dict[str, Any]]:
        with self._read() as conn:
            if account["role"] == "guardian":
                self._guardian_active_participant(conn, account)
            rows = conn.execute(
                "SELECT * FROM notifications WHERE account_id=? ORDER BY id DESC LIMIT 50", (account["id"],)
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------ workflow actions
    def _disable_sharing(self, conn: sqlite3.Connection, participant_id: str, mode: str, now: str) -> None:
        if mode == "expired":
            conn.execute(
                "UPDATE participants SET sharing_consent=0, sharing_expired_at=COALESCE(sharing_expired_at, ?) WHERE id=?",
                (now, participant_id),
            )
        else:
            conn.execute(
                "UPDATE participants SET sharing_consent=0, sharing_revoked_at=COALESCE(sharing_revoked_at, ?) WHERE id=?",
                (now, participant_id),
            )
        links = conn.execute("SELECT guardian_account_id FROM guardian_links WHERE participant_id=?", (participant_id,)).fetchall()
        conn.execute(
            "UPDATE guardian_links SET active=0, revoked_at=COALESCE(revoked_at, ?), share_token=? WHERE participant_id=?",
            (now, "revoked-" + secrets.token_urlsafe(12), participant_id),
        )
        # 보호자 알림 읽기/쓰기 차단: 미읽음 알림도 즉시 닫음
        for lnk in links:
            conn.execute(
                """UPDATE notifications SET read_at=COALESCE(read_at, ?)
                   WHERE account_id=? AND (case_id IN (SELECT id FROM cases WHERE participant_id=?) OR case_id IS NULL)""",
                (now, lnk["guardian_account_id"], participant_id),
            )

    def _handoff_to_sw(
        self, conn: sqlite3.Connection, case: sqlite3.Row, event_type: str, actor_account_id: str | None, detail: dict[str, Any] | None, now: str
    ) -> dict[str, Any]:
        p = conn.execute("SELECT * FROM participants WHERE id=?", (case["participant_id"],)).fetchone()
        if p is None or p["participation_consent"] != 1 or p["withdrawn_at"] is not None:
            return {"handed_off": False, "reason": "participation_inactive", "status": case["status"]}
        if case["is_open"] != 1 or case["status"] == STATUS_WITHDRAWN:
            return {"handed_off": False, "reason": "case_inactive", "status": case["status"]}
        if STATUS_RANK.get(case["status"], 0) >= STATUS_RANK[STATUS_SW_CONFIRMED]:
            return {"handed_off": False, "reason": "already_at_or_beyond_sw_stage", "status": case["status"]}
        old = case["status"]
        new = STATUS_SW_CONFIRMED
        conn.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (new, now, case["id"]))
        self._transition(conn, case["id"], old, new, f"handoff:{event_type}", actor_account_id, {"event_type": event_type, **(detail or {})}, now)
        self._audit(conn, case["id"], "handoff", actor_account_id, {"event_type": event_type, "from": old, "to": new, **(detail or {})}, now)
        self._notify_sw(
            conn,
            case["participant_id"],
            case["id"],
            "handoff",
            f"{CAUSE_LABELS.get(case['cause'], case['cause'])} 건이 복지사 확인 단계로 넘어왔습니다 ({HANDOFF_EVENTS.get(event_type, event_type)}).",
            f"handoff:{case['id']}",
            now,
        )
        return {"handed_off": True, "from_status": old, "to_status": new}

    def guardian_respond(
        self,
        account: dict[str, Any],
        case_id: str,
        response_type: str,
        message: str = "",
        share_token: str | None = None,
    ) -> dict[str, Any]:
        if response_type not in GUARDIAN_RESPONSE_LABELS:
            raise ServiceError("invalid_response", "보호자 응답 유형이 올바르지 않습니다.", 400)
        if not isinstance(message, str):
            raise ServiceError("invalid_response", "응답 메시지는 문자열이어야 합니다.", 400)
        message = message.strip()
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._guardian_link(conn, account, case["participant_id"], share_token)
            now = now_iso()
            existing = conn.execute(
                "SELECT * FROM guardian_responses WHERE case_id=? AND guardian_account_id=?",
                (case_id, account["id"]),
            ).fetchone()
            if existing is not None:
                if existing["response_type"] == response_type and existing["message"] == message:
                    return {
                        "accepted": False,
                        "duplicate": True,
                        "state_changed": False,
                        "case_status": case["status"],
                        "response": dict(existing),
                    }
                raise ServiceError("response_already_recorded", "이미 다른 응답을 기록했습니다. 상태는 되돌리지 않습니다.", 409)

            if response_type == "decline_sharing":
                if case["status"] != STATUS_GUARDIAN_PENDING:
                    raise ServiceError("late_response_ignored", "이미 복지사 단계로 넘어간 건에는 공유 거부 응답이 상태를 되돌리지 않습니다.", 409)
                conn.execute(
                    "INSERT INTO guardian_responses(case_id, guardian_account_id, response_type, message, created_at) VALUES (?, ?, ?, ?, ?)",
                    (case_id, account["id"], response_type, message, now),
                )
                self._disable_sharing(conn, case["participant_id"], "revoked", now)
                handoff = self._handoff_to_sw(conn, case, "sharing_declined", account["id"], {"guardian_account_id": account["id"]}, now)
                conn.execute(
                    "INSERT INTO case_events(participant_id, case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (case["participant_id"], case_id, "sharing_declined", account["id"], _json_dumps({"handoff": handoff}), now),
                )
                updated = conn.execute("SELECT status FROM cases WHERE id=?", (case_id,)).fetchone()["status"]
                return {
                    "accepted": True,
                    "duplicate": False,
                    "state_changed": handoff["handed_off"],
                    "case_status": updated,
                    "handoff": handoff,
                    "sharing_active": False,
                }

            if case["status"] != STATUS_GUARDIAN_PENDING:
                raise ServiceError("late_response_ignored", "이미 진행된 건의 늦은 응답은 상태를 되돌리지 않습니다.", 409)
            if not case["is_open"]:
                raise ServiceError("case_inactive", "종료된 건에는 응답할 수 없습니다.", 409)
            conn.execute(
                "INSERT INTO guardian_responses(case_id, guardian_account_id, response_type, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (case_id, account["id"], response_type, message, now),
            )
            new_status = STATUS_GUARDIAN_RESPONDED
            conn.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (new_status, now, case_id))
            self._transition(conn, case_id, STATUS_GUARDIAN_PENDING, new_status, "guardian_response", account["id"], {"response_type": response_type}, now)
            self._audit(conn, case_id, "guardian_response", account["id"], {"response_type": response_type}, now)
            self._notify_sw(
                conn,
                case["participant_id"],
                case_id,
                "guardian_response",
                f"보호자 응답이 도착했습니다: {GUARDIAN_RESPONSE_LABELS[response_type]}",
                f"guardian_response:{case_id}",
                now,
            )
            return {
                "accepted": True,
                "duplicate": False,
                "state_changed": True,
                "from_status": STATUS_GUARDIAN_PENDING,
                "case_status": new_status,
                "response_type": response_type,
                "response_label": GUARDIAN_RESPONSE_LABELS[response_type],
            }

    def simulate_case_event(self, account: dict[str, Any], case_id: str, event_type: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
        if event_type not in HANDOFF_EVENTS:
            raise ServiceError("invalid_event", "지원하지 않는 시연 이벤트입니다.", 400)
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._assert_sw_assigned(conn, account, case["participant_id"])
            now = now_iso()
            sharing_result = None
            if event_type in SHARING_OFF_EVENTS:
                p = self._get_participant(conn, case["participant_id"])
                if p["participation_consent"] != 1 or p["withdrawn_at"] is not None:
                    conn.execute(
                        "INSERT INTO case_events(participant_id, case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (case["participant_id"], case_id, event_type, account["id"], _json_dumps({"ignored": "participation_inactive"}), now),
                    )
                    return {"accepted": False, "reason": "participation_inactive", "state_changed": False, "case_status": case["status"]}
                mode = "expired" if event_type == "sharing_expired" else "revoked"
                self._disable_sharing(conn, case["participant_id"], mode, now)
                sharing_result = {"sharing_active": False}
            handoff = self._handoff_to_sw(conn, case, event_type, account["id"], detail or {}, now)
            conn.execute(
                "INSERT INTO case_events(participant_id, case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (case["participant_id"], case_id, event_type, account["id"], _json_dumps({"handoff": handoff, **(detail or {})}), now),
            )
            status = conn.execute("SELECT status FROM cases WHERE id=?", (case_id,)).fetchone()["status"]
            inactive = handoff.get("reason") in ("participation_inactive", "case_inactive")
            return {
                "accepted": not inactive,
                "reason": handoff.get("reason") if inactive else None,
                "event_type": event_type,
                "label": HANDOFF_EVENTS[event_type],
                "state_changed": bool(handoff.get("handed_off")),
                "handoff": handoff,
                "case_status": status,
                **(sharing_result or {}),
            }

    def elder_respond(self, account: dict[str, Any], response_type: str, message: str = "") -> dict[str, Any]:
        if account["role"] != "elder" or not account.get("participant_id"):
            raise ServiceError("forbidden", "어르신 본인 계정만 접근할 수 있습니다.", 403)
        if response_type not in ("ok", "need_help", "help_request"):
            raise ServiceError("invalid_response", "안부 응답 유형이 올바르지 않습니다.", 400)
        if not isinstance(message, str):
            raise ServiceError("invalid_response", "메시지는 문자열이어야 합니다.", 400)
        message = message.strip()
        pid = account["participant_id"]
        with self._write() as conn:
            p = self._get_participant(conn, pid)
            if p["withdrawn_at"] is not None or p["participation_consent"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 응답·연락이 중단되었습니다.", 409)
            now = now_iso()
            cases = conn.execute("SELECT * FROM cases WHERE participant_id=? AND is_open=1 ORDER BY opened_at", (pid,)).fetchall()
            primary_case_id = cases[0]["id"] if cases else None
            cur = conn.execute(
                "INSERT INTO elder_responses(participant_id, case_id, response_type, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (pid, primary_case_id, response_type, message, now),
            )
            result: dict[str, Any] = {
                "accepted": True,
                "response_id": cur.lastrowid,
                "response_type": response_type,
                "case_status": None,
                "handoff": None,
            }
            if response_type in ("help_request", "need_help"):
                handoffs = []
                if cases:
                    for c in cases:
                        h = self._handoff_to_sw(conn, c, "elder_help_request", account["id"], {"message": message}, now)
                        handoffs.append({"case_id": c["id"], **h})
                else:
                    # 열린 건이 없어도 본인 도움 요청은 담당 복지사에게 전달(가상 인앱 알림)
                    self._notify_sw(
                        conn,
                        pid,
                        None,
                        "handoff",
                        "본인 도움 요청이 접수되었습니다.",
                        f"elder_help_request:{pid}:{now[:10]}",
                        now,
                    )
                    handoffs.append({"case_id": None, "handed_off": True, "to_status": STATUS_SW_CONFIRMED})
                conn.execute(
                    "INSERT INTO case_events(participant_id, case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (pid, primary_case_id, "elder_help_request", account["id"], _json_dumps({"handoffs": handoffs, "message": message}), now),
                )
                result["handoff"] = handoffs[0] if handoffs else None
                result["handoffs"] = handoffs
                own = conn.execute("SELECT status FROM cases WHERE id=?", (primary_case_id,)).fetchone() if primary_case_id else None
                result["case_status"] = own["status"] if own else None
            else:
                if primary_case_id:
                    result["case_status"] = conn.execute("SELECT status FROM cases WHERE id=?", (primary_case_id,)).fetchone()["status"]
            return result

    def withdraw_participation(self, account: dict[str, Any], participant_id: str, reason: str = "") -> dict[str, Any]:
        pid = participant_id
        if account["role"] == "elder":
            self._assert_elder_self(account, pid)
        elif account["role"] == "social_worker":
            # 시연·시험 편의를 위해 담당 복지사도 철회 처리를 대행할 수 있다(서버에서 담당 확인).
            with self._read() as conn:
                self._assert_sw_assigned(conn, account, pid)
        else:
            raise ServiceError("forbidden", "참여 철회는 본인(또는 담당 복지사 대행)만 할 수 있습니다.", 403)
        with self._write() as conn:
            p = self._get_participant(conn, pid)
            now = now_iso()
            if p["withdrawn_at"] is not None:
                return {"withdrawn": True, "duplicate": True, "participant_id": pid, "withdrawn_at": p["withdrawn_at"], "cases_changed": []}
            conn.execute(
                """UPDATE participants SET participation_consent=0, sharing_consent=0,
                   withdrawn_at=?, sharing_revoked_at=COALESCE(sharing_revoked_at, ?) WHERE id=?""",
                (now, now, pid),
            )
            links = conn.execute("SELECT guardian_account_id FROM guardian_links WHERE participant_id=?", (pid,)).fetchall()
            conn.execute(
                "UPDATE guardian_links SET active=0, revoked_at=COALESCE(revoked_at, ?), share_token=? WHERE participant_id=?",
                (now, "withdrawn-" + secrets.token_urlsafe(12), pid),
            )
            for lnk in links:
                conn.execute(
                    "UPDATE notifications SET read_at=COALESCE(read_at, ?) WHERE account_id=?",
                    (now, lnk["guardian_account_id"]),
                )
            cases = conn.execute("SELECT * FROM cases WHERE participant_id=? AND is_open=1", (pid,)).fetchall()
            changed = []
            for c in cases:
                conn.execute(
                    "UPDATE cases SET status=?, is_open=0, closed_at=?, updated_at=? WHERE id=?",
                    (STATUS_WITHDRAWN, now, now, c["id"]),
                )
                self._transition(conn, c["id"], c["status"], STATUS_WITHDRAWN, "participation_withdrawn", account["id"], {"reason": reason}, now)
                self._audit(conn, c["id"], "participation_withdrawn", account["id"], {"reason": reason, "contact_stopped": True}, now)
                changed.append(c["id"])
            conn.execute(
                "INSERT INTO case_events(participant_id, case_id, event_type, actor_account_id, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (pid, changed[0] if changed else None, "participation_withdrawn", account["id"], _json_dumps({"reason": reason, "cases": changed}), now),
            )
            # 진행 중인 가상 낙상 시연 이벤트도 연락 중단·비활성 처리한다(상담 건과 별도 테이블).
            for fall_row in conn.execute("SELECT * FROM fall_events WHERE participant_id=? AND is_active=1", (pid,)).fetchall():
                conn.execute(
                    """UPDATE fall_events SET status='completed', resolution='participation_withdrawn', completed_at=?,
                       updated_at=?, is_active=0, guardian_deadline_at=NULL, reset_at=? WHERE event_id=?""",
                    (now, now, now, fall_row["event_id"]),
                )
                self._fall_history_add(
                    conn,
                    fall_row["event_id"],
                    now,
                    "completed",
                    "participation_withdrawn",
                    account["id"],
                    {"previous_status": fall_row["status"], "reason": reason},
                )
            return {"withdrawn": True, "duplicate": False, "participant_id": pid, "withdrawn_at": now, "cases_changed": changed}

    def confirm_guardian_response(self, account: dict[str, Any], case_id: str, note: str = "") -> dict[str, Any]:
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._assert_sw_assigned(conn, account, case["participant_id"])
            if case["status"] == STATUS_WITHDRAWN or case["is_open"] != 1:
                raise ServiceError("case_inactive", "종료되었거나 철회된 건입니다.", 409)
            if case["status"] == STATUS_GUARDIAN_PENDING:
                raise ServiceError("guardian_response_required", "보호자 응답 또는 복지사 인계 사유가 먼저 필요합니다.", 409)
            if STATUS_RANK[case["status"]] >= STATUS_RANK[STATUS_SW_CONFIRMED]:
                return {"accepted": True, "changed": False, "duplicate": True, "case_status": case["status"]}
            now = now_iso()
            new = STATUS_SW_CONFIRMED
            conn.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (new, now, case_id))
            self._transition(conn, case_id, case["status"], new, "social_worker_confirmed", account["id"], {"note": note}, now)
            self._audit(conn, case_id, "social_worker_confirmed", account["id"], {"note": note}, now)
            return {"accepted": True, "changed": True, "duplicate": False, "from_status": case["status"], "case_status": new}

    def save_consultation(self, account: dict[str, Any], case_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        text = payload.get("consultation_text")
        desired_support = payload.get("desired_support", "")
        recontact_date = payload.get("recontact_date")
        usage = payload.get("service_usage_status", "unknown")
        if not isinstance(text, str) or not text.strip():
            raise ServiceError("invalid_consultation", "상담 문구를 입력해 주세요.", 400)
        if not isinstance(desired_support, str):
            raise ServiceError("invalid_consultation", "희망 지원은 문자열이어야 합니다.", 400)
        if recontact_date in ("", None):
            recontact_date = None
        else:
            recontact_date = _parse_iso_date(recontact_date, "recontact_date")
        if usage not in USAGE_LABELS:
            raise ServiceError("invalid_consultation", "실제 이용 상태 값이 올바르지 않습니다.", 400)
        data = {
            "consultation_text": text.strip(),
            "desired_support": desired_support.strip(),
            "recontact_date": recontact_date,
            "service_usage_status": usage,
        }
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._assert_sw_assigned(conn, account, case["participant_id"])
            if case["status"] == STATUS_WITHDRAWN or case["is_open"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 상담 저장·연락이 중단되었습니다.", 409)
            if case["status"] in (STATUS_GUARDIAN_PENDING, STATUS_GUARDIAN_RESPONDED):
                raise ServiceError("not_ready_for_consultation", "보호자 응답 확인(복지사 확인 단계) 후 상담을 저장할 수 있습니다.", 409)
            now = now_iso()
            existing = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case_id,)).fetchone()
            if existing is not None:
                current_payload = {
                    "consultation_text": existing["consultation_text"],
                    "desired_support": existing["desired_support"],
                    "recontact_date": existing["recontact_date"],
                    "service_usage_status": existing["service_usage_status"],
                }
                if current_payload == data:
                    return {
                        "accepted": True,
                        "changed": False,
                        "duplicate": True,
                        "consultation": self._consultation_dict(conn, existing),
                        "case_status": case["status"],
                    }
                new_version = existing["version"] + 1
                conn.execute(
                    """UPDATE consultations SET consultation_text=?, desired_support=?, recontact_date=?,
                       service_usage_status=?, updated_at=?, version=?, author_account_id=? WHERE case_id=?""",
                    (
                        data["consultation_text"],
                        data["desired_support"],
                        data["recontact_date"],
                        data["service_usage_status"],
                        now,
                        new_version,
                        account["id"],
                        case_id,
                    ),
                )
                consultation_id = existing["id"]
                conn.execute(
                    "INSERT INTO consultation_revisions(consultation_id, version, payload_json, editor_account_id, created_at) VALUES (?, ?, ?, ?, ?)",
                    (consultation_id, new_version, _json_dumps(data), account["id"], now),
                )
                self._audit(conn, case_id, "consultation_updated", account["id"], {"consultation_id": consultation_id, "version": new_version, "recontact_planned_preserved": case["status"] == STATUS_RECONTACT_PLANNED}, now)
                new_status = case["status"]
                if STATUS_RANK[new_status] < STATUS_RANK[STATUS_CONSULT_SAVED]:
                    new_status = STATUS_CONSULT_SAVED
                    conn.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (new_status, now, case_id))
                    self._transition(conn, case_id, case["status"], new_status, "consultation_saved", account["id"], {"version": new_version}, now)
                else:
                    conn.execute("UPDATE cases SET updated_at=? WHERE id=?", (now, case_id))
                updated = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case_id,)).fetchone()
                return {
                    "accepted": True,
                    "changed": True,
                    "duplicate": False,
                    "consultation": self._consultation_dict(conn, updated),
                    "case_status": new_status,
                }

            consultation_id = _new_id("consult")
            version = 1
            conn.execute(
                """INSERT INTO consultations(id, case_id, author_account_id, consultation_text, desired_support,
                   recontact_date, service_usage_status, recommendation_json, created_at, updated_at, version)
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)""",
                (
                    consultation_id,
                    case_id,
                    account["id"],
                    data["consultation_text"],
                    data["desired_support"],
                    data["recontact_date"],
                    data["service_usage_status"],
                    now,
                    now,
                    version,
                ),
            )
            conn.execute(
                "INSERT INTO consultation_revisions(consultation_id, version, payload_json, editor_account_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (consultation_id, version, _json_dumps(data), account["id"], now),
            )
            new_status = STATUS_CONSULT_SAVED
            conn.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (new_status, now, case_id))
            self._transition(conn, case_id, case["status"], new_status, "consultation_saved", account["id"], {"version": version, "recommendation_required": False}, now)
            self._audit(conn, case_id, "consultation_saved", account["id"], {"consultation_id": consultation_id, "version": version, "recommendation_linked": False}, now)
            created_row = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case_id,)).fetchone()
            return {
                "accepted": True,
                "changed": True,
                "duplicate": False,
                "consultation": self._consultation_dict(conn, created_row),
                "case_status": new_status,
            }

    def plan_recontact(self, account: dict[str, Any], case_id: str, recontact_date: Any) -> dict[str, Any]:
        day = _parse_iso_date(recontact_date, "recontact_date")
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._assert_sw_assigned(conn, account, case["participant_id"])
            if case["status"] == STATUS_WITHDRAWN or case["is_open"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 연락 계획을 세울 수 없습니다.", 409)
            consultation = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case_id,)).fetchone()
            if consultation is None:
                raise ServiceError("consultation_required", "상담 저장 후 재연락 예정을 등록할 수 있습니다.", 409)
            if case["status"] == STATUS_RECONTACT_PLANNED and consultation["recontact_date"] == day:
                return {
                    "accepted": True,
                    "changed": False,
                    "duplicate": True,
                    "case_status": case["status"],
                    "recontact_date": day,
                    "consultation": self._consultation_dict(conn, consultation),
                }
            if STATUS_RANK[case["status"]] < STATUS_RANK[STATUS_CONSULT_SAVED]:
                raise ServiceError("consultation_required", "상담 저장 후 재연락 예정을 등록할 수 있습니다.", 409)
            now = now_iso()
            conn.execute(
                "UPDATE consultations SET recontact_date=?, updated_at=? WHERE case_id=?", (day, now, case_id)
            )
            new_status = STATUS_RECONTACT_PLANNED
            if case["status"] != new_status:
                conn.execute(
                    "UPDATE cases SET status=?, recontact_planned_at=?, updated_at=? WHERE id=?",
                    (new_status, now, now, case_id),
                )
                self._transition(conn, case_id, case["status"], new_status, "recontact_planned", account["id"], {"recontact_date": day}, now)
                self._audit(conn, case_id, "recontact_planned", account["id"], {"recontact_date": day}, now)
            else:
                conn.execute(
                    "UPDATE cases SET recontact_planned_at=COALESCE(recontact_planned_at, ?), updated_at=? WHERE id=?",
                    (now, now, case_id),
                )
                self._audit(conn, case_id, "recontact_updated", account["id"], {"recontact_date": day}, now)
            updated_consult = conn.execute("SELECT * FROM consultations WHERE case_id=?", (case_id,)).fetchone()
            return {
                "accepted": True,
                "changed": True,
                "duplicate": False,
                "case_status": new_status,
                "recontact_date": day,
                "consultation": self._consultation_dict(conn, updated_consult),
            }

    def add_guardian_response_demo(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self.guardian_respond(*args, **kwargs)

    # ------------------------------------------------------- 4C welfare
    def lookup_welfare(
        self,
        account: dict[str, Any],
        *,
        region: str = "서울 중구",
        keyword: str = "식사 지원",
        scenario: str = "normal",
        dataset: str = "auto",
    ) -> dict[str, Any]:
        if account["role"] != "social_worker":
            raise ServiceError("forbidden", "복지사 계정만 복지정보 조회를 할 수 있습니다.", 403)
        lookup = WelfareLookup(self.db_path, self._welfare_cache)
        return lookup.lookup(region=region, keyword=keyword, scenario=scenario, dataset=dataset)

    def attach_welfare_evidence(
        self,
        account: dict[str, Any],
        case_id: str,
        lookup_id: str,
        card_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(lookup_id, str) or not lookup_id:
            raise ServiceError("invalid_evidence", "조회 결과 ID(lookup_id)가 필요합니다.", 400)
        if card_keys is not None and not isinstance(card_keys, list):
            raise ServiceError("invalid_evidence", "card_keys는 배열이어야 합니다.", 400)
        lookup = WelfareLookup(self.db_path, self._welfare_cache)
        with self._write() as conn:
            case = self._get_case(conn, case_id)
            self._assert_sw_assigned(conn, account, case["participant_id"])
            if case["status"] == STATUS_WITHDRAWN or case["is_open"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 상담 근거를 연결할 수 없습니다.", 409)
            result = lookup.get_logged_result(lookup_id)
            if result is None:
                raise ServiceError("lookup_not_found", "조회 결과를 찾을 수 없습니다. 먼저 복지정보를 조회해 주세요.", 404)
            cards = {c["card_key"]: c for c in result.get("cards", []) if isinstance(c, dict) and c.get("card_key")}
            keys = card_keys if card_keys else list(cards.keys())
            if not keys:
                raise ServiceError("no_evidence_cards", "연결할 근거 카드가 없습니다. 조회 실패·0건 결과에는 가상 근거를 붙이지 않습니다.", 400)
            now = now_iso()
            attached: list[dict[str, Any]] = []
            # 카드가 하나도 없으면 아무것도 저장하지 않는다.
            selected = []
            for key in keys:
                if key in cards:
                    selected.append(cards[key])
            if not selected:
                raise ServiceError("no_evidence_cards", "선택한 근거 카드를 조회 결과에서 찾지 못했습니다.", 400)
            for card in selected:
                snapshot = {**dict(card), "lookup_id": lookup_id, "query": result.get("query", {})}
                kind = card.get("kind") or "service"
                existing = conn.execute(
                    "SELECT * FROM welfare_evidence WHERE case_id=? AND evidence_key=?",
                    (case_id, card["card_key"]),
                ).fetchone()
                if existing is not None:
                    conn.execute(
                        """UPDATE welfare_evidence SET kind=?, service_id=?, org_id=?, snapshot_json=?, attached_by=?,
                           attached_at=?, active=1 WHERE id=?""",
                        (
                            kind,
                            card.get("service_id"),
                            card.get("org_id"),
                            _json_dumps(snapshot),
                            account["id"],
                            now,
                            existing["id"],
                        ),
                    )
                    evidence_id = existing["id"]
                    created = False
                else:
                    cur = conn.execute(
                        """INSERT INTO welfare_evidence(case_id, evidence_key, kind, service_id, org_id, snapshot_json,
                           attached_by, attached_at, active) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                        (
                            case_id,
                            card["card_key"],
                            kind,
                            card.get("service_id"),
                            card.get("org_id"),
                            _json_dumps(snapshot),
                            account["id"],
                            now,
                        ),
                    )
                    evidence_id = cur.lastrowid
                    created = True
                if created:
                    self._audit(conn, case_id, "welfare_evidence_attached", account["id"], {"evidence_key": card["card_key"], "lookup_id": lookup_id}, now)
                attached.append(
                    {
                        "id": evidence_id,
                        "evidence_key": card["card_key"],
                        "kind": kind,
                        "service_id": card.get("service_id"),
                        "org_id": card.get("org_id"),
                        "created": created,
                        "snapshot": snapshot,
                    }
                )
            return {
                "accepted": True,
                "case_id": case_id,
                "lookup_id": lookup_id,
                "attached": attached,
                "ai_summary": result.get("ai_summary", {"enabled": False, "used": False, "calls": 0}),
            }

    def _calibration_for_session(self, conn: sqlite3.Connection, session: dict[str, Any]) -> dict[str, Any]:
        source = session.get("source", "")
        replay_source = session.get("replay_source") or ""
        required = source == "arduino_realtime" and replay_source != "simul_public_imu"
        pair_id = session.get("device_pair_id")
        rows = conn.execute(
            "SELECT side, status, data_json, updated_at FROM sensor_calibrations WHERE device_pair_id=? ORDER BY side",
            (pair_id,),
        ).fetchall()
        sides = {}
        for r in rows:
            sides[r["side"]] = {"status": r["status"], "data": json.loads(r["data_json"] or "{}"), "updated_at": r["updated_at"]}
        if not required:
            if replay_source == "simul_public_imu":
                label = "SIMUL 공개 데이터 재생 · 실측 보정 아님"
                note = "IMU 전용 공개 데이터이며 압력·실측 보정값 없음"
            else:
                label = "시뮬레이터 · 실측 보정 아님"
                note = "가상 원시 데이터이며 실제 센서 보정 완료가 아님"
            return {"required": False, "status": "simulation", "label": label, "sides": sides, "note": note}
        if not sides:
            return {"required": True, "status": "uncalibrated", "label": "보정 미완료", "sides": {}, "note": "실제 아두이노 보정 데이터가 아직 제출되지 않음"}
        calibrated_sides = set()
        for side in ("left", "right"):
            if side in sides and sides[side]["status"] == "calibrated":
                calibrated_sides.add(side)
            elif "both" in sides and sides["both"]["status"] == "calibrated":
                calibrated_sides.add(side)
        if calibrated_sides == {"left", "right"}:
            status, label = "calibrated", "실측 보정 완료"
        elif any(v["status"] in ("calibrated", "partial") for v in sides.values()):
            status, label = "partial", "부분 보정 · 보정 미완료"
        else:
            status, label = "uncalibrated", "보정 미완료"
        return {"required": True, "status": status, "label": label, "sides": sides, "note": "좌우 센서 보정 상태"}

    def submit_sensor_calibration(self, payload: dict[str, Any]) -> dict[str, Any]:
        normalized, errors = validate_calibration_payload(payload)
        if normalized is None:
            raise ServiceError("invalid_calibration", "센서 보정 데이터 형식이 올바르지 않습니다.", 400, {"errors": errors})
        with self._write() as conn:
            pair = conn.execute("SELECT * FROM device_pairs WHERE id=?", (normalized["device_pair_id"],)).fetchone()
            if pair is None:
                raise ServiceError("device_pair_not_found", "등록된 기기 쌍을 찾을 수 없습니다.", 404)
            p = self._get_participant(conn, pair["participant_id"])
            if p["withdrawn_at"] is not None or p["participation_consent"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 보정 데이터를 저장할 수 없습니다.", 409)
            now_text = self._clock().astimezone(timezone.utc).isoformat(timespec="seconds")
            data = {k: v for k, v in normalized.items() if k not in ("device_pair_id", "side", "status")}
            conn.execute(
                """INSERT INTO sensor_calibrations(device_pair_id, side, status, data_json, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(device_pair_id, side) DO UPDATE SET status=excluded.status,
                   data_json=excluded.data_json, updated_at=excluded.updated_at""",
                (normalized["device_pair_id"], normalized["side"], normalized["status"], _json_dumps(data), now_text),
            )
            session_ids = [r["session_id"] for r in conn.execute("SELECT session_id FROM sensor_sessions WHERE device_pair_id=?", (normalized["device_pair_id"],)).fetchall()]
            for sid in session_ids:
                self._recompute_sensor_session(conn, sid)
        return {"ok": True, "device_pair_id": normalized["device_pair_id"], "side": normalized["side"], "status": normalized["status"], "saved_at": now_text}

    def get_sensor_calibration(self, device_pair_id: str) -> dict[str, Any]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT side, status, data_json, updated_at FROM sensor_calibrations WHERE device_pair_id=? ORDER BY side",
                (device_pair_id,),
            ).fetchall()
            sides = {r["side"]: {"status": r["status"], "data": json.loads(r["data_json"] or "{}"), "updated_at": r["updated_at"]} for r in rows}
            return {"device_pair_id": device_pair_id, "sides": sides}

    def _require_replay_account(self, account: dict[str, Any]) -> None:
        if account.get("role") != "social_worker":
            raise ServiceError("forbidden", "운영자·복지사 계정만 공개 데이터 재생을 제어할 수 있습니다.", 403)

    def get_replay_catalog(self, account: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        return self.replay.catalog()

    def get_replay_status(self, account: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        return self.replay.status()

    def start_replay(self, account: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        try:
            return self.replay.start(payload)
        except ValueError as exc:
            raise ServiceError("invalid_replay", str(exc), 400) from exc

    def pause_replay(self, account: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        return self.replay.pause()

    def resume_replay(self, account: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        return self.replay.resume()

    def stop_replay(self, account: dict[str, Any]) -> dict[str, Any]:
        self._require_replay_account(account)
        return self.replay.stop()

    def register_sensor_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ServiceError("invalid_request", "요청 본문은 객체여야 합니다.", 400)
        session_id = payload.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ServiceError("invalid_session", "session_id가 필요합니다.", 400)
        session_id = session_id.strip()
        with self._write() as conn:
            existing = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
            now_dt = self._clock()
            now_text = now_dt.astimezone(timezone.utc).isoformat(timespec="seconds")
            if existing is not None:
                participant_id = existing["participant_id"]
                device_pair_id = existing["device_pair_id"]
                source = existing["source"]
                for field_name, current_value in (
                    ("participant_id", participant_id),
                    ("device_pair_id", device_pair_id),
                    ("source", source),
                ):
                    provided = payload.get(field_name)
                    if provided not in (None, "") and provided != current_value:
                        raise ServiceError("session_mismatch", f"{field_name}는 세션 생성 후 변경할 수 없습니다.", 409)
                p = self._get_participant(conn, participant_id)
                if p["withdrawn_at"] is not None or p["participation_consent"] != 1:
                    raise ServiceError("participation_withdrawn", "참여 철회로 센서 수집이 중단된 참여자입니다.", 409)
                measurement_active = bool(existing["measurement_active"])
                wear_state = existing["wear_state"]
                closed = bool(existing["closed"])
                if "measurement_active" in payload:
                    if not isinstance(payload["measurement_active"], bool):
                        raise ServiceError("invalid_session", "measurement_active는 불리언이어야 합니다.", 400)
                    measurement_active = payload["measurement_active"]
                if "wear_state" in payload:
                    if payload["wear_state"] not in realtime.WEAR_LABELS:
                        raise ServiceError("invalid_session", "wear_state가 올바르지 않습니다.", 400)
                    wear_state = payload["wear_state"]
                if "closed" in payload:
                    if not isinstance(payload["closed"], bool):
                        raise ServiceError("invalid_session", "closed는 불리언이어야 합니다.", 400)
                    closed = payload["closed"]
                conn.execute(
                    "UPDATE sensor_sessions SET measurement_active=?, wear_state=?, closed=?, updated_at=? WHERE session_id=?",
                    (1 if measurement_active else 0, wear_state, 1 if closed else 0, now_text, session_id),
                )
            else:
                participant_id = payload.get("participant_id")
                device_pair_id = payload.get("device_pair_id")
                source = payload.get("source")
                if not isinstance(participant_id, str) or not participant_id.strip():
                    raise ServiceError("invalid_session", "participant_id가 필요합니다.", 400)
                if not isinstance(device_pair_id, str) or not device_pair_id.strip():
                    raise ServiceError("invalid_session", "device_pair_id가 필요합니다.", 400)
                if source not in realtime.SENSOR_SOURCES:
                    raise ServiceError("invalid_source", "source는 sensor_simulator 또는 arduino_realtime이어야 합니다.", 400)
                participant_id = participant_id.strip()
                device_pair_id = device_pair_id.strip()
                p = self._get_participant(conn, participant_id)
                if p["withdrawn_at"] is not None or p["participation_consent"] != 1:
                    raise ServiceError("participation_withdrawn", "참여 철회로 센서 수집이 중단된 참여자입니다.", 409)
                pair = conn.execute("SELECT * FROM device_pairs WHERE id=?", (device_pair_id,)).fetchone()
                if pair is not None and pair["participant_id"] != participant_id:
                    raise ServiceError("device_pair_mismatch", "기기 쌍이 다른 참여자에게 등록되어 있습니다.", 409)
                if pair is None:
                    label_prefix = "가상 센서 시뮬레이터" if source == "sensor_simulator" else "실제 아두이노"
                    conn.execute(
                        "INSERT INTO device_pairs(id, participant_id, label, source, created_at) VALUES (?, ?, ?, ?, ?)",
                        (device_pair_id, participant_id, f"{label_prefix} 기기 쌍 {device_pair_id}", source, now_text),
                    )
                measurement_active = payload.get("measurement_active", True)
                if not isinstance(measurement_active, bool):
                    raise ServiceError("invalid_session", "measurement_active는 불리언이어야 합니다.", 400)
                wear_state = payload.get("wear_state", "unconfirmed")
                if wear_state not in realtime.WEAR_LABELS:
                    raise ServiceError("invalid_session", "wear_state가 올바르지 않습니다.", 400)
                closed = payload.get("closed", False)
                if not isinstance(closed, bool):
                    raise ServiceError("invalid_session", "closed는 불리언이어야 합니다.", 400)
                replay_source = payload.get("replay_source", "")
                replay_file = payload.get("replay_file", "")
                replay_participant_id = payload.get("replay_participant_id", "")
                if replay_source not in ("", "simul_public_imu"):
                    raise ServiceError("invalid_session", "replay_source가 올바르지 않습니다.", 400)
                if not isinstance(replay_file, str) or not isinstance(replay_participant_id, str):
                    raise ServiceError("invalid_session", "replay_file과 replay_participant_id는 문자열이어야 합니다.", 400)
                conn.execute(
                    """INSERT INTO sensor_sessions(session_id, participant_id, device_pair_id, source,
                       measurement_active, wear_state, closed, started_at, updated_at,
                       replay_source, replay_file, replay_participant_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session_id,
                        participant_id,
                        device_pair_id,
                        source,
                        1 if measurement_active else 0,
                        wear_state,
                        1 if closed else 0,
                        now_text,
                        now_text,
                        replay_source,
                        Path(replay_file).name if replay_file else "",
                        replay_participant_id,
                    ),
                )
            self._recompute_sensor_session(conn, session_id)
            updated_row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
            snapshot = self._sensor_snapshot_from_row(updated_row)
            return {"ok": True, "session_id": session_id, "snapshot": snapshot}

    def _sensor_state_load(self, conn: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
        row = conn.execute("SELECT state_json FROM sensor_session_state WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return None
        try:
            parsed = json.loads(row["state_json"])
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    def _sensor_state_save(self, conn: sqlite3.Connection, session_id: str, state: dict[str, Any]) -> None:
        now_text = self._clock().astimezone(timezone.utc).isoformat(timespec="seconds")
        conn.execute(
            """INSERT INTO sensor_session_state(session_id, state_json, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(session_id) DO UPDATE SET state_json=excluded.state_json, updated_at=excluded.updated_at""",
            (session_id, _json_dumps(state), now_text),
        )

    def _rebuild_sensor_state(self, conn: sqlite3.Connection, session_dict: dict[str, Any], calibration: dict[str, Any]) -> dict[str, Any]:
        packets = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sensor_packets WHERE session_id=? ORDER BY t0_ms, side, seq",
                (session_dict["session_id"],),
            ).fetchall()
        ]
        state = sensor_incremental.build_state_by_replay(packets, session_dict, calibration)
        if state is None:
            # 정렬 순서로 재생해도 상태를 만들 수 없는 예외 상황은 전체 평가로 안전하게 대체한다.
            state = sensor_incremental.new_state()
            state["calibration_signature"] = sensor_incremental.calibration_signature(calibration)
            state["source"] = session_dict["source"]
            state["processing"]["actual_calibration_allowed"] = session_dict["source"] == "arduino_realtime" and (session_dict.get("replay_source") or "") != "simul_public_imu"
            # 빈 상태 대신 전체 evaluate 결과를 latest_result_json에 저장하도록 표시한다.
            state["_fallback_full"] = True
        return state

    def _recompute_sensor_session(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        *,
        new_packet_row: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            return None
        session_dict = dict(row)
        previous: dict[str, Any] = {}
        if isinstance(session_dict.get("latest_result_json"), str) and session_dict["latest_result_json"]:
            try:
                parsed_prev = json.loads(session_dict["latest_result_json"])
                if isinstance(parsed_prev, dict):
                    previous = parsed_prev
            except (TypeError, ValueError):
                previous = {}
        calibration = self._calibration_for_session(conn, session_dict)
        state = self._sensor_state_load(conn, session_id)
        needs_full = state is None or state.get("version") != sensor_incremental.STATE_VERSION or state.get("calibration_signature") != sensor_incremental.calibration_signature(calibration) or state.get("source") != session_dict["source"]
        if new_packet_row is not None and not needs_full:
            state, needs_rebuild = sensor_incremental.append_packet(state, new_packet_row, session_dict, calibration)
            needs_full = needs_rebuild
        elif new_packet_row is None and not needs_full:
            # 세션 착용/측정 상태 변경 등은 기존 증분 상태를 그대로 재렌더링한다.
            pass
        if needs_full:
            state = self._rebuild_sensor_state(conn, session_dict, calibration)
        if state is None:
            return None
        if state.get("_fallback_full"):
            state.pop("_fallback_full", None)
            base = realtime.evaluate_session(
                session_dict,
                [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM sensor_packets WHERE session_id=? ORDER BY t0_ms, side, seq",
                        (session_id,),
                    ).fetchall()
                ],
                ml_runner=self.model_runner,
                model_runtime=self.model_runtime,
                calibration=calibration,
            )
        else:
            base = sensor_incremental.render_base(
                state,
                session_dict,
                calibration_info=calibration,
                model_runtime=self.model_runtime,
                ml_runner=self.model_runner,
                peer_wait_ms=self.peer_wait_ms,
            )
            self._sensor_state_save(conn, session_id, state)
            self._sync_sensor_daily_rows(conn, session_dict, state)
        now_dt = self._clock()
        now_text = now_dt.astimezone(timezone.utc).isoformat(timespec="seconds")
        temp_snapshot = realtime.finalize_snapshot(
            base,
            session_dict,
            now=now_dt,
            stale_after_sec=self.realtime_stale_sec,
            offline_after_sec=self.realtime_offline_sec,
        )
        ml_state = temp_snapshot.get("ml") or {}
        history = list(previous.get("activity_history") or []) if isinstance(previous.get("activity_history"), list) else []
        signature = [
            temp_snapshot.get("activity_state"),
            ml_state.get("model"),
            ml_state.get("label"),
            ml_state.get("prediction_status"),
            ml_state.get("hold_reason"),
        ]
        if not history or history[-1].get("signature") != signature:
            history.append(
                {
                    "at": now_text,
                    "activity_state": temp_snapshot.get("activity_state"),
                    "activity_label": temp_snapshot.get("activity_label"),
                    "rule_available": temp_snapshot.get("rule_available"),
                    "rule_state": temp_snapshot.get("activity_state"),
                    "model": ml_state.get("model"),
                    "model_label": ml_state.get("model_label"),
                    "model_version": ml_state.get("model_version"),
                    "prediction_status": ml_state.get("prediction_status"),
                    "model_label_ko": ml_state.get("label_ko"),
                    "hold_reason": ml_state.get("hold_reason"),
                    "probabilities": ml_state.get("probabilities"),
                    "signature": signature,
                }
            )
        history = history[-30:]
        base["activity_history"] = history
        base["snapshot_version"] = "2e"
        conn.execute(
            "UPDATE sensor_sessions SET latest_result_json=?, latest_result_at=? WHERE session_id=?",
            (_json_dumps(base), now_text, session_id),
        )
        return base

    # --------------------------------------------------- realtime -> daily
    @staticmethod
    def _logical_source(session: dict[str, Any]) -> str:
        if (session.get("replay_source") or "") == "simul_public_imu":
            return "simul_public_replay"
        return str(session.get("source") or "")

    def _sync_sensor_daily_rows(self, conn: sqlite3.Connection, session_dict: dict[str, Any], state: dict[str, Any]) -> None:
        """세션 증분 상태의 KST 날짜별 집계를 sensor_session_daily에 반영한다."""
        daily = state.get("daily") if isinstance(state.get("daily"), dict) else {}
        source = self._logical_source(session_dict)
        scope = SENSOR_DAILY_SCOPE
        now_text = self._clock().astimezone(timezone.utc).isoformat(timespec="seconds")
        hourly_by_date: dict[str, dict[str, dict[str, Any]]] = {}
        for bucket_key, bucket in (state.get("minute_buckets") or {}).items():
            if not isinstance(bucket, dict):
                continue
            try:
                minute_ms = float(bucket.get("minute_start_ms", bucket_key))
            except (TypeError, ValueError):
                continue
            date_key = sensor_incremental.kst_date_from_ms(minute_ms)
            hour_key = str(datetime.fromtimestamp(minute_ms / 1000.0, tz=KST).hour)
            hours = hourly_by_date.setdefault(date_key, {str(h): {"steps": 0, "valid_seconds": 0, "stationary_seconds": 0, "insufficient_seconds": 0, "window_count": 0} for h in range(24)})
            target = hours.setdefault(hour_key, {"steps": 0, "valid_seconds": 0, "stationary_seconds": 0, "insufficient_seconds": 0, "window_count": 0})
            target["steps"] += int((bucket.get("steps") or {}).get("total") or 0)
            target["valid_seconds"] += int(bucket.get("valid_seconds") or 0)
            target["stationary_seconds"] += int(bucket.get("stationary_seconds") or 0)
            target["insufficient_seconds"] += int(bucket.get("insufficient_seconds") or 0)
            target["window_count"] += int(bucket.get("window_count") or 0)
        dates = sorted(daily.keys())
        existing = {
            r["date"]
            for r in conn.execute("SELECT date FROM sensor_session_daily WHERE session_id=?", (session_dict["session_id"],)).fetchall()
        }
        for date_key in dates:
            day = daily.get(date_key)
            if not isinstance(day, dict):
                continue
            stats = copy.deepcopy(day)
            stats["activity_by_hour"] = hourly_by_date.get(date_key, {str(h): {"steps": 0, "valid_seconds": 0, "stationary_seconds": 0, "insufficient_seconds": 0, "window_count": 0} for h in range(24)})
            stats["pressure_available"] = source != "simul_public_replay"
            conn.execute(
                """INSERT INTO sensor_session_daily(session_id, date, participant_id, device_pair_id, source, observation_scope, stats_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id, date) DO UPDATE SET participant_id=excluded.participant_id,
                   device_pair_id=excluded.device_pair_id, source=excluded.source, observation_scope=excluded.observation_scope,
                   stats_json=excluded.stats_json, updated_at=excluded.updated_at""",
                (
                    session_dict["session_id"],
                    date_key,
                    session_dict["participant_id"],
                    session_dict["device_pair_id"],
                    source,
                    scope,
                    _json_dumps(stats),
                    now_text,
                ),
            )
        for stale in existing - set(dates):
            conn.execute("DELETE FROM sensor_session_daily WHERE session_id=? AND date=?", (session_dict["session_id"], stale))

    @staticmethod
    def _merge_gait_state(target: dict[str, Any], incoming: dict[str, Any]) -> None:
        if not isinstance(incoming, dict):
            return
        for section in ("contact", "step_interval", "heel_to_ball"):
            for side in ("left", "right"):
                src = ((incoming.get(section) or {}).get(side) or {})
                dst = target.setdefault(section, {}).setdefault(side, {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None})
                dst["count"] = int(dst.get("count", 0)) + int(src.get("count", 0))
                dst["total_ms"] = float(dst.get("total_ms", 0.0)) + float(src.get("total_ms", 0.0))
                dst["sum_sq_ms"] = float(dst.get("sum_sq_ms", 0.0)) + float(src.get("sum_sq_ms", 0.0))
                if src.get("last_ms") is not None:
                    dst["last_ms"] = max(float(dst["last_ms"]), float(src["last_ms"])) if dst.get("last_ms") is not None else float(src["last_ms"])
                if section == "step_interval":
                    if src.get("last_start_ms") is not None:
                        dst["last_start_ms"] = max(float(dst["last_start_ms"]), float(src["last_start_ms"])) if dst.get("last_start_ms") is not None else float(src["last_start_ms"])
        src_alt = incoming.get("alternating_interval") or {}
        dst_alt = target.setdefault("alternating_interval", {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None, "last_start_ms": None, "last_side": None})
        dst_alt["count"] = int(dst_alt.get("count", 0)) + int(src_alt.get("count", 0))
        dst_alt["total_ms"] = float(dst_alt.get("total_ms", 0.0)) + float(src_alt.get("total_ms", 0.0))
        dst_alt["sum_sq_ms"] = float(dst_alt.get("sum_sq_ms", 0.0)) + float(src_alt.get("sum_sq_ms", 0.0))
        if src_alt.get("last_ms") is not None:
            dst_alt["last_ms"] = max(float(dst_alt["last_ms"]), float(src_alt["last_ms"])) if dst_alt.get("last_ms") is not None else float(src_alt["last_ms"])
        if src_alt.get("last_start_ms") is not None:
            dst_alt["last_start_ms"] = max(float(dst_alt["last_start_ms"]), float(src_alt["last_start_ms"])) if dst_alt.get("last_start_ms") is not None else float(src_alt["last_start_ms"])

    @staticmethod
    def _combined_gait_stat(gait: dict[str, Any], section: str) -> tuple[float | None, float | None, float | None, int]:
        count = 0
        total = 0.0
        sum_sq = 0.0
        for side in ("left", "right"):
            stat = ((gait.get(section) or {}).get(side) or {})
            count += int(stat.get("count", 0))
            total += float(stat.get("total_ms", 0.0))
            sum_sq += float(stat.get("sum_sq_ms", 0.0))
        if count <= 0:
            return None, None, None, 0
        mean = total / count
        variance = max(0.0, sum_sq / count - mean * mean)
        std = math.sqrt(variance)
        cv = (std / mean) if mean > 0 else None
        return mean, std, cv, count

    def _sensor_daily_quality(self, source: str, stats: dict[str, Any]) -> tuple[str, str, list[str]]:
        if source == "simul_public_replay":
            return "insufficient", "public_replay_pressure_unavailable", ["공개 데이터 재생은 압력·걸음 특징이 없어 일별 판정에 사용하지 않음"]
        cfg = self.daily_validity_config
        valid_seconds = int(stats.get("valid_seconds", 0))
        observed_start = stats.get("observed_start_ms")
        observed_end = stats.get("observed_end_ms")
        span_sec = ((float(observed_end) - float(observed_start)) / 1000.0) if (observed_start is not None and observed_end is not None and float(observed_end) >= float(observed_start)) else 0.0
        span_hours = max(0, int(cfg.get("observe_end_hour", 24)) - int(cfg.get("observe_start_hour", 0)))
        scope_seconds = float(span_hours) * 3600.0 if span_hours > 0 else 86400.0
        coverage_ratio = (float(valid_seconds) / scope_seconds) if scope_seconds > 0 else None
        reasons: list[str] = []
        configured = any(cfg.get(key) is not None for key in ("min_valid_seconds", "min_observed_span_seconds", "min_coverage_ratio"))
        if not configured:
            return "insufficient", "daily_validity_threshold_unconfigured", ["일별 유효 관측 기준이 설정되지 않아 실측 일별 판정을 보류함"]
        if valid_seconds <= 0:
            reasons.append("유효 관측 시간이 0초임(센서 포화·미착용·결측 등)")
        if cfg.get("min_valid_seconds") is not None and valid_seconds < float(cfg["min_valid_seconds"]):
            reasons.append(f"유효 관찰 시간 {valid_seconds}초 < 기준 {cfg['min_valid_seconds']}초")
        if cfg.get("min_observed_span_seconds") is not None and span_sec < float(cfg["min_observed_span_seconds"]):
            reasons.append(f"관측 범위 {span_sec:.1f}초 < 기준 {cfg['min_observed_span_seconds']}초")
        if cfg.get("min_coverage_ratio") is not None and (coverage_ratio is None or coverage_ratio < float(cfg["min_coverage_ratio"])):
            reasons.append(f"관찰 비율 {coverage_ratio if coverage_ratio is None else round(coverage_ratio, 6)} < 기준 {cfg['min_coverage_ratio']}")
        if reasons:
            return "insufficient", "daily_observation_below_threshold", reasons
        return "valid", "threshold_met", []

    def _sensor_daily_aggregated_rows(self, conn: sqlite3.Connection, participant_id: str, source: str, device_pair_id: str | None, scope: str) -> list[dict[str, Any]]:
        params: list[Any] = [participant_id, source, scope]
        sql = """SELECT date, session_id, stats_json FROM sensor_session_daily
                 WHERE participant_id=? AND source=? AND observation_scope=?"""
        if device_pair_id is not None:
            sql += " AND device_pair_id=?"
            params.append(device_pair_id)
        sql += " ORDER BY date, session_id"
        rows = conn.execute(sql, tuple(params)).fetchall()
        by_date: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                stats = json.loads(row["stats_json"])
            except (TypeError, ValueError):
                continue
            date_key = row["date"]
            merged = by_date.setdefault(
                date_key,
                {
                    "date": date_key,
                    "steps_left": 0,
                    "steps_right": 0,
                    "valid_seconds": 0,
                    "insufficient_seconds": 0,
                    "stationary_seconds": 0,
                    "pressure_unreliable_seconds": 0,
                    "window_count": 0,
                    "observed_start_ms": None,
                    "observed_end_ms": None,
                    "sessions": [],
                    "gait": new_gait_state(),
                    "hourly": {str(h): {"steps": 0, "valid_seconds": 0, "stationary_seconds": 0, "insufficient_seconds": 0, "window_count": 0} for h in range(24)},
                },
            )
            merged["sessions"].append(row["session_id"])
            merged["steps_left"] += int(stats.get("steps_left", 0))
            merged["steps_right"] += int(stats.get("steps_right", 0))
            merged["valid_seconds"] += int(stats.get("valid_seconds", 0))
            merged["insufficient_seconds"] += int(stats.get("insufficient_seconds", 0))
            merged["stationary_seconds"] += int(stats.get("stationary_seconds", 0))
            merged["pressure_unreliable_seconds"] += int(stats.get("pressure_unreliable_seconds", 0))
            merged["window_count"] += int(stats.get("window_count", 0))
            for key_ms in ("observed_start_ms", "observed_end_ms"):
                value = stats.get(key_ms)
                if isinstance(value, (int, float)):
                    if key_ms == "observed_start_ms":
                        merged[key_ms] = float(value) if merged[key_ms] is None else min(float(merged[key_ms]), float(value))
                    else:
                        merged[key_ms] = float(value) if merged[key_ms] is None else max(float(merged[key_ms]), float(value))
            self._merge_gait_state(merged["gait"], stats.get("gait"))
            hourly = stats.get("activity_by_hour") if isinstance(stats.get("activity_by_hour"), dict) else {}
            for hour_key, hour_stats in hourly.items():
                if hour_key not in merged["hourly"] or not isinstance(hour_stats, dict):
                    continue
                target = merged["hourly"][hour_key]
                target["steps"] += int(hour_stats.get("steps", 0))
                target["valid_seconds"] += int(hour_stats.get("valid_seconds", 0))
                target["stationary_seconds"] += int(hour_stats.get("stationary_seconds", 0))
                target["insufficient_seconds"] += int(hour_stats.get("insufficient_seconds", 0))
                target["window_count"] += int(hour_stats.get("window_count", 0))
        result: list[dict[str, Any]] = []
        for date_key in sorted(by_date):
            merged = by_date[date_key]
            quality, reason_code, reasons = self._sensor_daily_quality(source, merged)
            steps_total = int(merged["steps_left"]) + int(merged["steps_right"])
            observed_span_seconds = 0.0
            if merged["observed_start_ms"] is not None and merged["observed_end_ms"] is not None:
                observed_span_seconds = max(0.0, (float(merged["observed_end_ms"]) - float(merged["observed_start_ms"])) / 1000.0)
            gait_summary = summarize_gait(
                merged["gait"],
                pressure_available=source != "simul_public_replay",
                steps={"left": int(merged["steps_left"]), "right": int(merged["steps_right"]), "total": steps_total} if source != "simul_public_replay" else {"left": None, "right": None, "total": None},
                stationary_seconds=int(merged["stationary_seconds"]) if source != "simul_public_replay" else None,
                activity_by_minute=[],
            )
            alt = gait_summary.get("alternating_step_interval_ms") or {}
            same_mean, same_std, same_cv, same_count = self._combined_gait_stat(merged["gait"], "step_interval")
            h2b_mean, h2b_std, h2b_cv, h2b_count = self._combined_gait_stat(merged["gait"], "heel_to_ball")
            measured_metrics = {
                "steps": steps_total if source != "simul_public_replay" else None,
                "activity_time_sec": int(merged["valid_seconds"]) if source != "simul_public_replay" else None,
                "stationary_time_sec": int(merged["stationary_seconds"]) if source != "simul_public_replay" else None,
                "step_interval_mean_ms": alt.get("mean_ms"),
                "step_interval_cv": alt.get("cv"),
                "same_foot_step_interval_mean_ms": same_mean,
                "same_foot_step_interval_cv": same_cv,
                "contact_time_left_mean_ms": (gait_summary.get("contact_time_ms", {}).get("left") or {}).get("mean_ms"),
                "contact_time_right_mean_ms": (gait_summary.get("contact_time_ms", {}).get("right") or {}).get("mean_ms"),
                "contact_time_asymmetry_pct": gait_summary.get("contact_time_asymmetry_pct"),
                "heel_to_ball_mean_ms": h2b_mean,
                "activity_by_hour": {h: merged["hourly"][h]["steps"] for h in merged["hourly"]},
            }
            valid = quality == "valid"
            record = {
                "date": date_key,
                "scheduled": True,
                "quality": "valid" if valid else "insufficient",
                "steps": steps_total if valid else None,
                "metrics": measured_metrics if valid else {},
                "measured_metrics": measured_metrics,
                "activity_by_hour": merged["hourly"],
                "gait_features": gait_summary,
                "sessions": sorted(set(merged["sessions"])),
                "session_count": len(set(merged["sessions"])),
                "valid_seconds": int(merged["valid_seconds"]),
                "insufficient_seconds": int(merged["insufficient_seconds"]),
                "stationary_seconds": int(merged["stationary_seconds"]),
                "pressure_unreliable_seconds": int(merged["pressure_unreliable_seconds"]),
                "window_count": int(merged["window_count"]),
                "observed_start_ms": merged["observed_start_ms"],
                "observed_end_ms": merged["observed_end_ms"],
                "observed_span_seconds": observed_span_seconds,
                "daily_quality": quality,
                "daily_quality_reason_code": reason_code,
                "daily_quality_reasons": reasons,
                "daily_validity_config": copy.deepcopy(self.daily_validity_config),
            }
            result.append(record)
        return result

    # ---------------------------------------------- simulated fall demo API
    @staticmethod
    def _fall_iso(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")

    def _fall_parse_dt(self, value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

    def _fall_history_add(self, conn: sqlite3.Connection, event_id: str, at: str, status: str, event_type: str, actor_account_id: str | None, detail: dict[str, Any] | None = None) -> None:
        conn.execute(
            "INSERT INTO fall_event_history(event_id, at, status, event_type, actor_account_id, detail_json) VALUES (?, ?, ?, ?, ?, ?)",
            (event_id, at, status, event_type, actor_account_id, _json_dumps(detail or {})),
        )

    def _fall_guardian_account(self, conn: sqlite3.Connection, participant_id: str) -> str | None:
        p = conn.execute("SELECT * FROM participants WHERE id=?", (participant_id,)).fetchone()
        if p is None or p["participation_consent"] != 1 or p["withdrawn_at"] is not None:
            return None
        if p["sharing_consent"] != 1 or p["sharing_revoked_at"] is not None or p["sharing_expired_at"] is not None:
            return None
        link = conn.execute(
            "SELECT guardian_account_id FROM guardian_links WHERE participant_id=? AND active=1 ORDER BY guardian_account_id LIMIT 1",
            (participant_id,),
        ).fetchone()
        return link["guardian_account_id"] if link else None

    def _fall_active_participant(self, conn: sqlite3.Connection, participant_id: str) -> sqlite3.Row:
        p = self._get_participant(conn, participant_id)
        if p["withdrawn_at"] is not None or p["participation_consent"] != 1:
            raise ServiceError("participation_withdrawn", "참여 철회로 낙상 시연 이벤트를 처리할 수 없습니다.", 409)
        return p

    def _fall_event_row(self, conn: sqlite3.Connection, event_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM fall_events WHERE event_id=?", (event_id,)).fetchone()
        if row is None:
            raise ServiceError("fall_event_not_found", "낙상 시연 이벤트를 찾을 수 없습니다.", 404)
        return row

    def _fall_current_row(self, conn: sqlite3.Connection, participant_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM fall_events WHERE participant_id=? AND is_active=1 ORDER BY occurred_at DESC, rowid DESC LIMIT 1",
            (participant_id,),
        ).fetchone()

    def _fall_notify_guardian(self, conn: sqlite3.Connection, account_id: str, event_id: str, now: str) -> None:
        conn.execute(
            """INSERT OR IGNORE INTO notifications(account_id, case_id, kind, message, dedupe_key, created_at)
               VALUES (?, NULL, 'fall_check', ?, ?, ?)""",
            (account_id, "가상 낙상 의심 시연: 보호자 확인 요청이 도착했습니다. (내부 데모 알림)", f"fall_guardian_request:{event_id}", now),
        )

    def _fall_handoff_to_sw(self, conn: sqlite3.Connection, row: sqlite3.Row, *, reason: str, actor_account_id: str | None, now_dt: datetime, detail: dict[str, Any] | None = None) -> sqlite3.Row:
        event = dict(row)
        if event.get("status") in ("handed_to_social_worker", "social_worker_acknowledged", "completed"):
            return self._fall_event_row(conn, event["event_id"])
        now = self._fall_iso(now_dt)
        assigned = conn.execute(
            "SELECT account_id FROM social_worker_assignments WHERE participant_id=? ORDER BY account_id LIMIT 1",
            (event["participant_id"],),
        ).fetchone()
        to_account = assigned["account_id"] if assigned else None
        # 조건부 상태 변경: 다른 요청이 먼저 같은 전이를 완료했다면 이력·알림을 추가하지 않는다.
        cur = conn.execute(
            """UPDATE fall_events SET status='handed_to_social_worker', handoff_reason=?, handed_off_at=?,
               handoff_to_account_id=?, guardian_deadline_at=NULL, updated_at=?
               WHERE event_id=? AND is_active=1 AND status=?""",
            (reason, now, to_account, now, event["event_id"], event["status"]),
        )
        if cur.rowcount != 1:
            return self._fall_event_row(conn, event["event_id"])
        self._fall_history_add(
            conn,
            event["event_id"],
            now,
            "handed_to_social_worker",
            "handoff_to_social_worker",
            actor_account_id,
            {"reason": reason, "to_account_id": to_account, **(detail or {})},
        )
        self._notify_sw(
            conn,
            event["participant_id"],
            None,
            "fall_handoff",
            "가상 낙상 의심 시연 이벤트가 담당 복지사에게 인계되었습니다. (내부 데모 알림)",
            f"fall_handoff:{event['event_id']}",
            now,
        )
        return self._fall_event_row(conn, event["event_id"])

    def _fall_close_event(self, conn: sqlite3.Connection, row: sqlite3.Row, *, status: str, resolution: str, now_dt: datetime, actor_account_id: str | None, event_type: str, detail: dict[str, Any] | None = None, deactivate: bool = False, expected_status: str | None = None) -> sqlite3.Row:
        now = self._fall_iso(now_dt)
        expected = expected_status if expected_status is not None else row["status"]
        cur = conn.execute(
            """UPDATE fall_events SET status=?, resolution=?, completed_at=?, updated_at=?, guardian_deadline_at=NULL,
               is_active=?, reset_at=CASE WHEN ? THEN ? ELSE reset_at END
               WHERE event_id=? AND is_active=1 AND status=?""",
            (status, resolution, now, now, 0 if deactivate else 1, 1 if deactivate else 0, now if deactivate else None, row["event_id"], expected),
        )
        if cur.rowcount != 1:
            return self._fall_event_row(conn, row["event_id"])
        self._fall_history_add(conn, row["event_id"], now, status, event_type, actor_account_id, detail or {"resolution": resolution})
        return self._fall_event_row(conn, row["event_id"])

    def _fall_advance_timeouts(self, conn: sqlite3.Connection, row: sqlite3.Row | None, now_dt: datetime) -> sqlite3.Row | None:
        if row is None or not row["is_active"]:
            return row
        # 트랜잭션 안에서 최신 상태를 다시 읽어 오래된 Row로 중복 전이하지 않게 한다.
        row = self._fall_event_row(conn, row["event_id"])
        if not row["is_active"]:
            return row
        config = self.fall_demo_config
        if row["status"] == "awaiting_elder_check":
            deadline = self._fall_parse_dt(row["elder_deadline_at"])
            if deadline is not None and now_dt >= deadline:
                p = conn.execute("SELECT * FROM participants WHERE id=?", (row["participant_id"],)).fetchone()
                if p is None or p["withdrawn_at"] is not None or p["participation_consent"] != 1:
                    return row
                guardian = self._fall_guardian_account(conn, row["participant_id"])
                if guardian:
                    now = self._fall_iso(now_dt)
                    g_deadline = self._fall_iso(now_dt + timedelta(seconds=float(config["guardian_timeout_sec"])))
                    cur = conn.execute(
                        """UPDATE fall_events SET status='awaiting_guardian_check', guardian_account_id=?, guardian_requested_at=?,
                           guardian_deadline_at=?, updated_at=?
                           WHERE event_id=? AND is_active=1 AND status='awaiting_elder_check'""",
                        (guardian, now, g_deadline, now, row["event_id"]),
                    )
                    if cur.rowcount != 1:
                        return self._fall_event_row(conn, row["event_id"])
                    self._fall_history_add(
                        conn,
                        row["event_id"],
                        now,
                        "awaiting_guardian_check",
                        "guardian_check_requested",
                        None,
                        {"reason": "elder_response_timeout", "guardian_account_id": guardian},
                    )
                    self._fall_notify_guardian(conn, guardian, row["event_id"], now)
                    return self._fall_event_row(conn, row["event_id"])
                return self._fall_handoff_to_sw(conn, row, reason="elder_timeout_no_guardian", actor_account_id=None, now_dt=now_dt)
        if row["status"] == "awaiting_guardian_check":
            guardian = self._fall_guardian_account(conn, row["participant_id"])
            if not guardian or guardian != row["guardian_account_id"]:
                return self._fall_handoff_to_sw(conn, row, reason="guardian_unavailable", actor_account_id=None, now_dt=now_dt)
            deadline = self._fall_parse_dt(row["guardian_deadline_at"])
            if deadline is not None and now_dt >= deadline:
                return self._fall_handoff_to_sw(conn, row, reason="guardian_timeout", actor_account_id=None, now_dt=now_dt)
        return row

    def _fall_normal_dict(self, participant_id: str | None = None) -> dict[str, Any]:
        return {
            "event_id": None,
            "participant_id": participant_id,
            "source": FALL_SOURCE,
            "demo_only": True,
            "status": "normal",
            "status_label": FALL_STATUS_LABELS["normal"],
            "is_active": False,
            "occurred_at": None,
            "updated_at": None,
            "current_state": "normal",
            "current_state_label": FALL_STATUS_LABELS["normal"],
            "remaining_response_seconds": None,
            "remaining_response_ms": None,
            "handoff_reason": None,
            "acknowledged_at": None,
            "history": [],
            "timer_config": copy.deepcopy(self.fall_demo_config),
            "notice": "가상 낙상 시연 이벤트 없음(정상 상태). source=simulated_fall, demo_only=true — 실제 낙상 감지·확률·정확도가 아니며 실제 전화·문자·푸시·119 신고를 실행하지 않는다.",
        }

    def _fall_event_dict(self, conn: sqlite3.Connection, row: sqlite3.Row, now_dt: datetime, *, include_history: bool = True) -> dict[str, Any]:
        event = dict(row)
        status = event["status"]
        deadline = None
        if status == "awaiting_elder_check":
            deadline = self._fall_parse_dt(event.get("elder_deadline_at"))
        elif status == "awaiting_guardian_check":
            deadline = self._fall_parse_dt(event.get("guardian_deadline_at"))
        remaining_sec = max(0.0, (deadline - now_dt).total_seconds()) if deadline is not None else None
        history: list[dict[str, Any]] = []
        if include_history:
            for r in conn.execute("SELECT * FROM fall_event_history WHERE event_id=? ORDER BY id", (event["event_id"],)).fetchall():
                history.append(
                    {
                        "at": r["at"],
                        "status": r["status"],
                        "status_label": FALL_STATUS_LABELS.get(r["status"], r["status"]),
                        "event_type": r["event_type"],
                        "actor_account_id": r["actor_account_id"],
                        "detail": _loads(r["detail_json"], {}),
                    }
                )
        output = {
            "event_id": event["event_id"],
            "participant_id": event["participant_id"],
            "source": event["source"],
            "demo_only": bool(event["demo_only"]),
            "status": status,
            "status_label": FALL_STATUS_LABELS.get(status, status),
            "current_state": status,
            "current_state_label": FALL_STATUS_LABELS.get(status, status),
            "is_active": bool(event["is_active"]),
            "occurred_at": event["occurred_at"],
            "updated_at": event["updated_at"],
            "elder_deadline_at": event.get("elder_deadline_at"),
            "guardian_deadline_at": event.get("guardian_deadline_at"),
            "remaining_response_seconds": remaining_sec,
            "remaining_response_ms": (remaining_sec * 1000.0) if remaining_sec is not None else None,
            "elder_response": {
                "response_type": event.get("elder_response_type"),
                "message": event.get("elder_response_message"),
                "responded_at": event.get("elder_responded_at"),
            } if event.get("elder_response_type") else None,
            "guardian_account_id": event.get("guardian_account_id"),
            "guardian_requested_at": event.get("guardian_requested_at"),
            "guardian_response": {
                "response_type": event.get("guardian_response_type"),
                "message": event.get("guardian_response_message"),
                "responded_at": event.get("guardian_responded_at"),
            } if event.get("guardian_response_type") else None,
            "handoff_reason": event.get("handoff_reason"),
            "handed_off_at": event.get("handed_off_at"),
            "handoff_to_account_id": event.get("handoff_to_account_id"),
            "acknowledged_at": event.get("acknowledged_at"),
            "acknowledged_by": event.get("acknowledged_by"),
            "completed_at": event.get("completed_at"),
            "resolution": event.get("resolution"),
            "reset_at": event.get("reset_at"),
            "timer_config": copy.deepcopy(self.fall_demo_config),
            "history": history,
            "notice": "가상 낙상 의심 시연 이벤트(source=simulated_fall, demo_only=true) — 실제 낙상 감지 확률·정확도가 아니며 실제 전화·문자·푸시·119 신고를 실행하지 않는다. 기존 활동량 감소·상담 건과 분리된 내부 데모 이벤트다.",
        }
        return output

    def trigger_simulated_fall(self, account: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, Any]:
        body = payload if isinstance(payload, dict) else {}
        participant_id = body.get("participant_id") or "A"
        if not isinstance(participant_id, str) or not participant_id.strip():
            raise ServiceError("invalid_request", "participant_id가 올바르지 않습니다.", 400)
        participant_id = participant_id.strip()
        if body.get("source") not in (None, FALL_SOURCE):
            raise ServiceError("invalid_source", "가상 낙상 시연 source는 simulated_fall만 허용합니다.", 400)
        with self._write() as conn:
            self._assert_sw_assigned(conn, account, participant_id)
            self._fall_active_participant(conn, participant_id)
            now_dt = self._clock()
            now = self._fall_iso(now_dt)
            existing = self._fall_current_row(conn, participant_id)
            if existing is not None:
                existing = self._fall_advance_timeouts(conn, existing, now_dt) or existing
                out = self._fall_event_dict(conn, existing, now_dt)
                out["accepted"] = False
                out["duplicate"] = True
                out["notice"] = "이미 진행/보관 중인 가상 낙상 시연 이벤트가 있어 새로 만들지 않았습니다. 다음 시연은 reset 후 시작하세요. " + out["notice"]
                return out
            event_id = f"fall-{uuid.uuid4().hex[:12]}"
            elder_deadline = self._fall_iso(now_dt + timedelta(seconds=float(self.fall_demo_config["elder_timeout_sec"])))
            conn.execute(
                """INSERT INTO fall_events(event_id, participant_id, source, demo_only, status, occurred_at, updated_at,
                   elder_deadline_at, is_active) VALUES (?, ?, ?, 1, 'fall_suspected', ?, ?, ?, 1)""",
                (event_id, participant_id, FALL_SOURCE, now, now, elder_deadline),
            )
            self._fall_history_add(conn, event_id, now, "fall_suspected", "simulated_fall_triggered", account["id"], {"demo_only": True})
            conn.execute(
                "UPDATE fall_events SET status='awaiting_elder_check', updated_at=? WHERE event_id=?",
                (now, event_id),
            )
            self._fall_history_add(conn, event_id, now, "awaiting_elder_check", "elder_check_waiting", account["id"], {"elder_deadline_at": elder_deadline})
            elder_account = conn.execute("SELECT id FROM accounts WHERE role='elder' AND participant_id=?", (participant_id,)).fetchone()
            if elder_account is not None:
                conn.execute(
                    """INSERT OR IGNORE INTO notifications(account_id, case_id, kind, message, dedupe_key, created_at)
                       VALUES (?, NULL, 'fall_check', ?, ?, ?)""",
                    (elder_account["id"], "가상 낙상 의심 시연: 괜찮으신지 확인해 주세요. (내부 데모 알림)", f"fall_elder_check:{event_id}", now),
                )
            row = self._fall_event_row(conn, event_id)
            out = self._fall_event_dict(conn, row, now_dt)
            out["accepted"] = True
            out["duplicate"] = False
            return out

    def get_current_fall_event(self, account: dict[str, Any], participant_id: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._write() as conn:
            if account["role"] == "social_worker":
                pid = participant_id or "A"
                self._assert_sw_assigned(conn, account, pid)
            elif account["role"] == "elder":
                pid = account.get("participant_id")
                if not pid:
                    raise ServiceError("forbidden", "어르신 본인 계정만 접근할 수 있습니다.", 403)
                if participant_id and participant_id != pid:
                    raise ServiceError("forbidden", "본인 이벤트만 조회할 수 있습니다.", 403)
            elif account["role"] == "guardian":
                if participant_id:
                    self._guardian_link(conn, account, participant_id, share_token)
                    pid = participant_id
                else:
                    pid = self._guardian_active_participant(conn, account, share_token)["id"]
            else:
                raise ServiceError("forbidden", "접근 권한이 없습니다.", 403)
            now_dt = self._clock()
            row = self._fall_current_row(conn, pid)
            if row is None:
                return self._fall_normal_dict(pid)
            row = self._fall_advance_timeouts(conn, row, now_dt)
            return self._fall_event_dict(conn, row, now_dt)

    def get_fall_event(self, account: dict[str, Any], event_id: str, share_token: str | None = None) -> dict[str, Any]:
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._require_participant_read(conn, account, row["participant_id"], share_token)
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            return self._fall_event_dict(conn, row, now_dt)

    def get_fall_event_history(self, account: dict[str, Any], event_id: str, share_token: str | None = None) -> dict[str, Any]:
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._require_participant_read(conn, account, row["participant_id"], share_token)
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            event = self._fall_event_dict(conn, row, now_dt, include_history=True)
            return {
                "event_id": event["event_id"],
                "participant_id": event["participant_id"],
                "source": event["source"],
                "demo_only": True,
                "status": event["status"],
                "status_label": event["status_label"],
                "occurred_at": event["occurred_at"],
                "updated_at": event["updated_at"],
                "handoff_reason": event["handoff_reason"],
                "acknowledged_at": event["acknowledged_at"],
                "remaining_response_seconds": event["remaining_response_seconds"],
                "history": event["history"],
                "notice": event["notice"],
            }

    def respond_fall_elder(self, account: dict[str, Any], event_id: str, response_type: Any, message: Any = "") -> dict[str, Any]:
        if account["role"] != "elder" or not account.get("participant_id"):
            raise ServiceError("forbidden", "어르신 본인 계정만 응답할 수 있습니다.", 403)
        if response_type not in ("ok", "need_help", "help_request"):
            raise ServiceError("invalid_response", "낙상 시연 본인 응답 유형이 올바르지 않습니다.", 400)
        if not isinstance(message, str):
            raise ServiceError("invalid_response", "메시지는 문자열이어야 합니다.", 400)
        message = message.strip()
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            if row["participant_id"] != account.get("participant_id"):
                raise ServiceError("forbidden", "본인 이벤트만 응답할 수 있습니다.", 403)
            self._fall_active_participant(conn, row["participant_id"])
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            if row["elder_response_type"]:
                if row["elder_response_type"] == response_type and (row["elder_response_message"] or "") == message:
                    out = self._fall_event_dict(conn, row, now_dt)
                    out.update({"accepted": False, "duplicate": True, "changed": False})
                    return out
                raise ServiceError("response_already_recorded", "이미 다른 본인 응답을 기록했습니다.", 409)
            if not row["is_active"] or row["status"] in ("completed",):
                raise ServiceError("fall_event_closed", "종료된 낙상 시연 이벤트입니다.", 409)
            if row["status"] != "awaiting_elder_check":
                raise ServiceError("late_response_ignored", "본인 응답 가능 시간이 지났거나 이미 다음 단계로 진행되었습니다.", 409, {"current_status": row["status"]})
            now = self._fall_iso(now_dt)
            cur = conn.execute(
                """UPDATE fall_events SET elder_response_type=?, elder_response_message=?, elder_responded_at=?, updated_at=?
                   WHERE event_id=? AND is_active=1 AND status='awaiting_elder_check'""",
                (response_type, message, now, now, event_id),
            )
            if cur.rowcount != 1:
                fresh = self._fall_event_row(conn, event_id)
                if fresh["elder_response_type"]:
                    raise ServiceError("response_already_recorded", "이미 다른 본인 응답을 기록했습니다.", 409)
                raise ServiceError("late_response_ignored", "본인 응답 가능 시간이 지났거나 이미 다음 단계로 진행되었습니다.", 409, {"current_status": fresh["status"]})
            row = self._fall_event_row(conn, event_id)
            if response_type == "ok":
                row = self._fall_close_event(
                    conn, row, status="elder_ok", resolution="elder_reported_ok", now_dt=now_dt,
                    actor_account_id=account["id"], event_type="elder_response_ok", detail={"message": message},
                    expected_status="awaiting_elder_check",
                )
            else:
                cur2 = conn.execute(
                    "UPDATE fall_events SET status='elder_help_requested', updated_at=? WHERE event_id=? AND is_active=1 AND status='awaiting_elder_check'",
                    (now, event_id),
                )
                if cur2.rowcount != 1:
                    raise ServiceError("late_response_ignored", "본인 응답 가능 시간이 지났거나 이미 다음 단계로 진행되었습니다.", 409)
                self._fall_history_add(conn, event_id, now, "elder_help_requested", "elder_response_help_requested", account["id"], {"message": message})
                row = self._fall_event_row(conn, event_id)
                row = self._fall_handoff_to_sw(conn, row, reason="elder_help_request", actor_account_id=account["id"], now_dt=now_dt, detail={"message": message})
            out = self._fall_event_dict(conn, row, now_dt)
            out.update({"accepted": True, "duplicate": False, "changed": True})
            return out

    def respond_fall_guardian(self, account: dict[str, Any], event_id: str, response_type: Any, message: Any = "", share_token: str | None = None) -> dict[str, Any]:
        if response_type not in ("ok", "request_review", "need_help"):
            raise ServiceError("invalid_response", "보호자 응답 유형이 올바르지 않습니다.", 400)
        if not isinstance(message, str):
            raise ServiceError("invalid_response", "메시지는 문자열이어야 합니다.", 400)
        message = message.strip()
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._guardian_link(conn, account, row["participant_id"], share_token)
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            if row["guardian_response_type"]:
                if row["guardian_response_type"] == response_type and (row["guardian_response_message"] or "") == message:
                    out = self._fall_event_dict(conn, row, now_dt)
                    out.update({"accepted": False, "duplicate": True, "changed": False})
                    return out
                raise ServiceError("response_already_recorded", "이미 다른 보호자 응답을 기록했습니다.", 409)
            if row["guardian_account_id"] and row["guardian_account_id"] != account["id"]:
                raise ServiceError("forbidden", "요청받은 보호자 계정만 응답할 수 있습니다.", 403)
            if row["status"] != "awaiting_guardian_check":
                if row["status"] in ("handed_to_social_worker", "social_worker_acknowledged", "completed"):
                    raise ServiceError("late_response_ignored", "보호자 응답 가능 시간이 지나 복지사 단계로 진행되었습니다.", 409, {"current_status": row["status"]})
                raise ServiceError("guardian_not_requested", "보호자 확인 요청 단계가 아닙니다.", 409, {"current_status": row["status"]})
            now = self._fall_iso(now_dt)
            cur = conn.execute(
                """UPDATE fall_events SET guardian_response_type=?, guardian_response_message=?, guardian_responded_at=?, updated_at=?
                   WHERE event_id=? AND is_active=1 AND status='awaiting_guardian_check'""",
                (response_type, message, now, now, event_id),
            )
            if cur.rowcount != 1:
                fresh = self._fall_event_row(conn, event_id)
                if fresh["guardian_response_type"]:
                    raise ServiceError("response_already_recorded", "이미 다른 보호자 응답을 기록했습니다.", 409)
                raise ServiceError("late_response_ignored", "보호자 응답 가능 시간이 지나 복지사 단계로 진행되었습니다.", 409, {"current_status": fresh["status"]})
            row = self._fall_event_row(conn, event_id)
            if response_type == "ok":
                row = self._fall_close_event(
                    conn, row, status="completed", resolution="guardian_reported_ok", now_dt=now_dt,
                    actor_account_id=account["id"], event_type="guardian_response_ok", detail={"message": message},
                    expected_status="awaiting_guardian_check",
                )
            else:
                row = self._fall_handoff_to_sw(conn, row, reason="guardian_request_review", actor_account_id=account["id"], now_dt=now_dt, detail={"guardian_response_type": response_type, "message": message})
            out = self._fall_event_dict(conn, row, now_dt)
            out.update({"accepted": True, "duplicate": False, "changed": True})
            return out

    def handoff_fall_event(self, account: dict[str, Any], event_id: str, reason: Any = None) -> dict[str, Any]:
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._assert_sw_assigned(conn, account, row["participant_id"])
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            if row["status"] in ("handed_to_social_worker", "social_worker_acknowledged"):
                out = self._fall_event_dict(conn, row, now_dt)
                out.update({"accepted": True, "duplicate": True, "changed": False})
                return out
            if row["status"] in ("completed", "elder_ok") or not row["is_active"]:
                raise ServiceError("fall_event_closed", "이미 종료된 낙상 시연 이벤트입니다.", 409)
            reason_text = reason if isinstance(reason, str) and reason.strip() else "manual_social_worker_handoff"
            row = self._fall_handoff_to_sw(conn, row, reason=reason_text, actor_account_id=account["id"], now_dt=now_dt)
            out = self._fall_event_dict(conn, row, now_dt)
            out.update({"accepted": True, "duplicate": False, "changed": True})
            return out

    def acknowledge_fall_event(self, account: dict[str, Any], event_id: str) -> dict[str, Any]:
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._assert_sw_assigned(conn, account, row["participant_id"])
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            if row["status"] == "social_worker_acknowledged":
                out = self._fall_event_dict(conn, row, now_dt)
                out.update({"accepted": True, "duplicate": True, "changed": False})
                return out
            if row["status"] == "completed":
                raise ServiceError("fall_event_closed", "이미 완료된 낙상 시연 이벤트입니다.", 409)
            if row["status"] != "handed_to_social_worker":
                raise ServiceError("not_handed_off", "담당 복지사 인계 단계가 아닙니다.", 409, {"current_status": row["status"]})
            now = self._fall_iso(now_dt)
            cur = conn.execute(
                """UPDATE fall_events SET status='social_worker_acknowledged', acknowledged_at=?, acknowledged_by=?, updated_at=?
                   WHERE event_id=? AND is_active=1 AND status='handed_to_social_worker'""",
                (now, account["id"], now, event_id),
            )
            if cur.rowcount != 1:
                fresh = self._fall_event_row(conn, event_id)
                if fresh["status"] == "social_worker_acknowledged":
                    out = self._fall_event_dict(conn, fresh, now_dt)
                    out.update({"accepted": True, "duplicate": True, "changed": False})
                    return out
                raise ServiceError("not_handed_off", "담당 복지사 인계 단계가 아닙니다.", 409, {"current_status": fresh["status"]})
            self._fall_history_add(conn, event_id, now, "social_worker_acknowledged", "social_worker_acknowledged", account["id"], {"account_id": account["id"]})
            row = self._fall_event_row(conn, event_id)
            out = self._fall_event_dict(conn, row, now_dt)
            out.update({"accepted": True, "duplicate": False, "changed": True})
            return out

    def complete_fall_event(self, account: dict[str, Any], event_id: str) -> dict[str, Any]:
        with self._write() as conn:
            row = self._fall_event_row(conn, event_id)
            self._assert_sw_assigned(conn, account, row["participant_id"])
            now_dt = self._clock()
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            if row["status"] == "completed":
                out = self._fall_event_dict(conn, row, now_dt)
                out.update({"accepted": True, "duplicate": True, "changed": False})
                return out
            if not row["is_active"] or row["status"] in ("awaiting_elder_check", "awaiting_guardian_check"):
                raise ServiceError("not_ready_for_completion", "응답 대기 중에는 완료할 수 없습니다.", 409, {"current_status": row["status"]})
            row_after = self._fall_close_event(
                conn, row, status="completed", resolution="completed_by_social_worker", now_dt=now_dt,
                actor_account_id=account["id"], event_type="social_worker_completed", detail={"previous_status": row["status"]},
            )
            out = self._fall_event_dict(conn, row_after, now_dt)
            out.update({"accepted": True, "duplicate": False, "changed": True})
            return out

    def reset_fall_demo(self, account: dict[str, Any], participant_id: str | None = None) -> dict[str, Any]:
        pid = participant_id or "A"
        if not isinstance(pid, str) or not pid.strip():
            raise ServiceError("invalid_request", "participant_id가 올바르지 않습니다.", 400)
        pid = pid.strip()
        with self._write() as conn:
            self._assert_sw_assigned(conn, account, pid)
            now_dt = self._clock()
            now = self._fall_iso(now_dt)
            rows = conn.execute("SELECT * FROM fall_events WHERE participant_id=? AND is_active=1 ORDER BY occurred_at", (pid,)).fetchall()
            closed: list[str] = []
            for row in rows:
                previous_status = row["status"]
                if previous_status != "completed":
                    conn.execute(
                        "UPDATE fall_events SET status='completed', resolution='demo_reset', completed_at=?, updated_at=?, is_active=0, reset_at=?, guardian_deadline_at=NULL WHERE event_id=?",
                        (now, now, now, row["event_id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE fall_events SET is_active=0, reset_at=?, updated_at=? WHERE event_id=?",
                        (now, now, row["event_id"]),
                    )
                self._fall_history_add(conn, row["event_id"], now, "completed", "demo_reset", account["id"], {"previous_status": previous_status, "next_demo_ready": True})
                closed.append(row["event_id"])
            return {
                "ok": True,
                "participant_id": pid,
                "source": FALL_SOURCE,
                "demo_only": True,
                "closed_event_ids": closed,
                "reset_at": now,
                "next_event_ready": True,
                "fall_event": self._fall_normal_dict(pid),
                "notice": "가상 낙상 시연을 종료하고 다음 시연을 준비했습니다. 다음 트리거는 새 이벤트 ID를 발급합니다.",
            }

    def _fall_realtime_event(self, participant_id: str, now_dt: datetime) -> dict[str, Any] | None:
        # /api/realtime은 읽기 연결을 공유하므로, 지연 타이머 전이는 별도 BEGIN IMMEDIATE
        # 트랜잭션에서 원자적으로 처리한다. 세 화면이 동시에 조회해도 이력·알림은 1회만 생성된다.
        with self._write() as conn:
            row = self._fall_current_row(conn, participant_id)
            if row is None:
                return None
            row = self._fall_advance_timeouts(conn, row, now_dt) or row
            return self._fall_event_dict(conn, row, now_dt, include_history=False)

    def _require_participant_read(self, conn: sqlite3.Connection, account: dict[str, Any], participant_id: str, share_token: str | None = None) -> sqlite3.Row:
        if account["role"] == "social_worker":
            self._assert_sw_assigned(conn, account, participant_id)
        elif account["role"] == "elder":
            self._assert_elder_self(account, participant_id)
        elif account["role"] == "guardian":
            self._guardian_link(conn, account, participant_id, share_token)
        else:
            raise ServiceError("forbidden", "접근 권한이 없습니다.", 403)
        return self._get_participant(conn, participant_id)

    def _resolve_extended_series(
        self,
        conn: sqlite3.Connection,
        participant_id: str,
        *,
        source: str | None = None,
        device_pair_id: str | None = None,
        observation_scope: str | None = None,
        through_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> dict[str, Any]:
        source_kind = (source or DEMO_SOURCE).strip()
        if source_kind == "virtual_demo":
            source_kind = DEMO_SOURCE
        if source_kind == DEMO_SOURCE:
            pair_id = device_pair_id or self._demo_pair_id(participant_id)
            scope = observation_scope or OBSERVATION_SCOPE
            records = self._series_records(conn, participant_id, pair_id, scope, DEMO_SOURCE)
            through = _parse_iso_date(through_date, "through_date") if through_date else DEMO_DEADLINE_DATE
            start = _parse_iso_date(start_date, "start_date") if start_date else (records[0]["date"] if records else None)
            end = _parse_iso_date(end_date, "end_date") if end_date else through
            return {
                "participant_id": participant_id,
                "source": DEMO_SOURCE,
                "source_kind": DEMO_SOURCE,
                "series_type": "virtual_demo",
                "data_kind": "virtual_demo_30d",
                "virtual_demo": True,
                "device_pair_id": pair_id,
                "observation_scope": scope,
                "through_date": through,
                "start_date": start,
                "end_date": end,
                "records": records,
            }
        if source_kind in ("sensor_simulator", "arduino_realtime", "simul_public_replay"):
            scope = observation_scope or SENSOR_DAILY_SCOPE
            pair_id = device_pair_id
            if not pair_id:
                pairs = [
                    r["device_pair_id"]
                    for r in conn.execute(
                        "SELECT DISTINCT device_pair_id FROM sensor_session_daily WHERE participant_id=? AND source=? AND observation_scope=? ORDER BY device_pair_id",
                        (participant_id, source_kind, scope),
                    ).fetchall()
                ]
                if len(pairs) > 1:
                    raise ServiceError("device_pair_required", "여러 기기 쌍이 있어 device_pair_id를 지정해야 합니다.", 400, {"device_pair_ids": pairs})
                pair_id = pairs[0] if pairs else None
            records = self._sensor_daily_aggregated_rows(conn, participant_id, source_kind, pair_id, scope) if pair_id else []
            today_kst = datetime.now(KST).date().isoformat()
            through = _parse_iso_date(through_date, "through_date") if through_date else (records[-1]["date"] if records else today_kst)
            start = _parse_iso_date(start_date, "start_date") if start_date else (records[0]["date"] if records else None)
            end = _parse_iso_date(end_date, "end_date") if end_date else through
            return {
                "participant_id": participant_id,
                "source": source_kind,
                "source_kind": source_kind,
                "series_type": "sensor_daily",
                "data_kind": source_kind,
                "virtual_demo": False,
                "device_pair_id": pair_id,
                "observation_scope": scope,
                "through_date": through,
                "start_date": start,
                "end_date": end,
                "records": records,
            }
        raise ServiceError("invalid_source", "source는 virtual_demo_30d, sensor_simulator, arduino_realtime, simul_public_replay 중 하나여야 합니다.", 400)

    def _extended_series_result(self, conn: sqlite3.Connection, participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        selection = self._resolve_extended_series(
            conn,
            participant_id,
            source=source,
            device_pair_id=device_pair_id,
            observation_scope=observation_scope,
            through_date=through_date,
            start_date=start_date,
            end_date=end_date,
        )
        records = selection["records"]
        if records:
            evaluation = baseline.evaluate_personal_baseline(
                records,
                start_date=selection["start_date"],
                end_date=selection["end_date"],
                final_through=selection["through_date"],
                source_kind=selection["source_kind"],
            )
        else:
            evaluation = baseline.evaluate_personal_baseline(
                [],
                source_kind=selection["source_kind"],
            )
        return selection, evaluation

    def _series_envelope(self, selection: dict[str, Any]) -> dict[str, Any]:
        return {
            "participant_id": selection["participant_id"],
            "source": selection["source"],
            "data_kind": selection["data_kind"],
            "virtual_demo": bool(selection["virtual_demo"]),
            "device_pair_id": selection["device_pair_id"],
            "observation_scope": selection["observation_scope"],
            "through_date": selection["through_date"],
            "start_date": selection["start_date"],
            "end_date": selection["end_date"],
            "generated_at": self._clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        }

    def _observation_status_for_series(self, conn: sqlite3.Connection, selection: dict[str, Any], evaluation: dict[str, Any]) -> dict[str, Any]:
        items = evaluation.get("items") or []
        latest = items[-1] if items else None
        obs_dates = [it["date"] for it in items if it.get("observation_quality") == "유효" and it.get("steps") is not None]
        quality_counts = {
            "valid": sum(1 for it in items if it.get("observation_quality") == "유효"),
            "missing": sum(1 for it in items if it.get("observation_quality") == "데이터 없음"),
            "insufficient": sum(1 for it in items if it.get("observation_quality") == "관측 불충분"),
            "not_scheduled": sum(1 for it in items if it.get("observation_quality") == "관측 예정 아님"),
        }
        latest_quality_label = latest.get("observation_quality") if latest else "데이터 없음"
        collection_state = {"유효": "valid", "데이터 없음": "missing", "관측 불충분": "insufficient", "관측 예정 아님": "not_scheduled"}.get(latest_quality_label, "missing")
        device_status: dict[str, Any] | None = None
        if selection["series_type"] == "sensor_daily":
            source_kind = selection["source_kind"]
            sql = "SELECT * FROM sensor_sessions WHERE participant_id=? AND device_pair_id=?"
            params: list[Any] = [selection["participant_id"], selection["device_pair_id"]]
            if source_kind == "simul_public_replay":
                sql += " AND replay_source='simul_public_imu'"
                params.append("")
            elif source_kind == "sensor_simulator":
                sql += " AND source='sensor_simulator' AND replay_source=''"
            elif source_kind == "arduino_realtime":
                sql += " AND source='arduino_realtime' AND replay_source=''"
            sql += " ORDER BY COALESCE(last_packet_at, updated_at) DESC, started_at DESC, rowid DESC LIMIT 1"
            if params and params[-1] == "":
                params.pop()
            row = conn.execute(sql, tuple(params)).fetchone() if selection.get("device_pair_id") else None
            if row is not None:
                try:
                    snap = self._sensor_snapshot_from_row(row)
                    device_status = {
                        "session_id": snap.get("session_id"),
                        "source": snap.get("source"),
                        "connection_status": snap.get("connection_status"),
                        "connection_label": snap.get("connection_label"),
                        "wear_state": snap.get("wear_state"),
                        "wear_label": snap.get("wear_label"),
                        "measurement_active": snap.get("measurement_active"),
                        "last_packet_at": snap.get("last_packet_at"),
                        "calibration": snap.get("calibration"),
                        "display": snap.get("display"),
                    }
                except Exception:
                    device_status = None
        records = selection.get("records") or []
        latest_record = next((r for r in reversed(records) if r["date"] == (latest or {}).get("date")), records[-1] if records else None)
        daily_quality = None
        daily_quality_reason = None
        daily_reasons: list[str] = []
        if selection["series_type"] == "sensor_daily" and latest_record is not None:
            daily_quality = latest_record.get("daily_quality")
            daily_quality_reason = latest_record.get("daily_quality_reason_code")
            daily_reasons = list(latest_record.get("daily_quality_reasons") or [])
        return {
            "latest_date": latest.get("date") if latest else None,
            "latest_observation_quality": latest_quality_label,
            "collection_state": collection_state,
            "latest_result_status": latest.get("result_status") if latest else "데이터 부족",
            "activity_status": latest.get("activity_status") if latest else None,
            "device_check": bool(latest.get("device_check")) if latest else False,
            "device_check_new": bool(latest.get("device_check_new")) if latest else False,
            "missing_streak": latest.get("missing_streak") if latest else 0,
            "last_observation_date": max(obs_dates) if obs_dates else None,
            "last_valid_observation_date": obs_dates[-1] if obs_dates else None,
            "quality_counts": quality_counts,
            "daily_quality": daily_quality,
            "daily_quality_reason_code": daily_quality_reason,
            "daily_quality_reasons": daily_reasons,
            "daily_validity_config": copy.deepcopy(self.daily_validity_config) if selection["series_type"] == "sensor_daily" else None,
            "device_status": device_status,
            "source_note": "가상 일별 입력" if selection["virtual_demo"] else ("공개 데이터 재생(압력 없음, 일별 판정 제외)" if selection["source_kind"] == "simul_public_replay" else "실시간 센서 일별 집계 — 유효 기준 설정 전에는 판정 보류"),
        }

    def _baseline_payload(self, conn: sqlite3.Connection, account: dict[str, Any], participant_id: str, *, source: str | None, device_pair_id: str | None, observation_scope: str | None, through_date: str | None, start_date: str | None, end_date: str | None, share_token: str | None = None) -> dict[str, Any]:
        self._require_participant_read(conn, account, participant_id, share_token)
        selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
        items = evaluation.get("items") or []
        latest = items[-1] if items else None
        observation_status = self._observation_status_for_series(conn, selection, evaluation)
        return {
            "participant_id": participant_id,
            "role": account["role"],
            "series": self._series_envelope(selection),
            "latest": {
                "date": latest.get("date"),
                "day_index": latest.get("day_index"),
                "steps": latest.get("steps"),
                "observation_quality": latest.get("observation_quality"),
                "activity_status": latest.get("activity_status"),
                "result_status": latest.get("result_status"),
                "decline_pattern": latest.get("decline_pattern"),
                "activity_signal": latest.get("activity_signal"),
                "signal_rules": latest.get("signal_rules"),
                "m": latest.get("m"),
                "mad": (evaluation.get("baseline_metrics", {}).get("steps") or {}).get("mad"),
                "sigma": (evaluation.get("baseline_metrics", {}).get("steps") or {}).get("sigma"),
                "decrease_rate_pct": latest.get("decrease_rate_pct"),
                "z": latest.get("z"),
                "d": latest.get("d"),
                "s": latest.get("s"),
                "z_streak": latest.get("z_streak"),
                "d_streak": latest.get("d_streak"),
                "baseline_days": latest.get("baseline_days"),
                "reason": latest.get("reason"),
                "next_action": latest.get("next_action"),
            } if latest else None,
            "baseline_metrics": evaluation.get("baseline_metrics") or {},
            "activity_by_hour_baseline": evaluation.get("activity_by_hour_baseline") or [],
            "metric_values": evaluation.get("metric_values") or {},
            "trends": evaluation.get("trends") or {},
            "observation_status": observation_status,
            "activity_signals": evaluation.get("activity_signals") or [],
            "device_checks": evaluation.get("device_checks") or [],
            "stability": evaluation.get("stability"),
            "note": "동일한 걸음 수라도 개인별 직전 최대 28개 유효일 기준선과 비교한다. 값이 없는 지표는 0이 아니라 미확인으로 유지한다.",
        }

    def get_participant_baseline(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            return self._baseline_payload(conn, account, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date, share_token=share_token)

    def get_participant_daily(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            self._require_participant_read(conn, account, participant_id, share_token)
            selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
            records_by_date = {r["date"]: r for r in selection["records"]}
            days = []
            for item in evaluation.get("items") or []:
                raw = records_by_date.get(item["date"], {})
                days.append(
                    {
                        "date": item["date"],
                        "day_index": item.get("day_index"),
                        "scheduled": item.get("scheduled"),
                        "observation_quality": item.get("observation_quality"),
                        "result_status": item.get("result_status"),
                        "activity_status": item.get("activity_status"),
                        "decline_pattern": item.get("decline_pattern"),
                        "steps": item.get("steps"),
                        "m": item.get("m"),
                        "mad": (item.get("metric_baselines", {}).get("steps") or {}).get("mad"),
                        "sigma": (item.get("metric_baselines", {}).get("steps") or {}).get("sigma"),
                        "decrease_rate_pct": item.get("decrease_rate_pct"),
                        "z": item.get("z"),
                        "d": item.get("d"),
                        "s": item.get("s"),
                        "z_streak": item.get("z_streak"),
                        "d_streak": item.get("d_streak"),
                        "baseline_days": item.get("baseline_days"),
                        "activity_signal": item.get("activity_signal"),
                        "signal_rules": item.get("signal_rules"),
                        "signal_type": item.get("signal_type"),
                        "device_check": item.get("device_check"),
                        "device_check_new": item.get("device_check_new"),
                        "missing_streak": item.get("missing_streak"),
                        "reason": item.get("reason"),
                        "next_action": item.get("next_action"),
                        "metrics": item.get("metrics"),
                        "hourly_metrics": item.get("hourly_metrics"),
                        "gait_features": raw.get("gait_features") if isinstance(raw, dict) else None,
                        "daily_quality": raw.get("daily_quality") if isinstance(raw, dict) else None,
                        "daily_quality_reason_code": raw.get("daily_quality_reason_code") if isinstance(raw, dict) else None,
                        "daily_quality_reasons": raw.get("daily_quality_reasons") if isinstance(raw, dict) else None,
                        "sessions": raw.get("sessions") if isinstance(raw, dict) else None,
                        "session_count": raw.get("session_count") if isinstance(raw, dict) else None,
                        "pressure_unreliable_seconds": raw.get("pressure_unreliable_seconds") if isinstance(raw, dict) else None,
                    }
                )
            return {
                "participant_id": participant_id,
                "role": account["role"],
                "series": self._series_envelope(selection),
                "days": days,
                "observation_status": self._observation_status_for_series(conn, selection, evaluation),
            }

    def get_participant_trends(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            self._require_participant_read(conn, account, participant_id, share_token)
            selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
            return {
                "participant_id": participant_id,
                "role": account["role"],
                "series": self._series_envelope(selection),
                "trends": evaluation.get("trends") or {},
                "baseline_metrics": evaluation.get("baseline_metrics") or {},
                "observation_status": self._observation_status_for_series(conn, selection, evaluation),
            }

    def get_participant_gait_stability(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            self._require_participant_read(conn, account, participant_id, share_token)
            selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
            latest_record = selection["records"][-1] if selection.get("records") else None
            gait_metric_keys = [key for key, spec in baseline.METRIC_SPECS.items() if spec["kind"] in ("gait", "stability")]
            metric_baselines = {k: v for k, v in (evaluation.get("baseline_metrics") or {}).items() if k in gait_metric_keys}
            return {
                "participant_id": participant_id,
                "role": account["role"],
                "series": self._series_envelope(selection),
                "stability": evaluation.get("stability"),
                "metrics": metric_baselines,
                "latest_daily_gait_features": (latest_record or {}).get("gait_features") if isinstance(latest_record, dict) else None,
                "observation_status": self._observation_status_for_series(conn, selection, evaluation),
                "note": "보행 특징은 같은 발 연속 접촉 간격과 양발 번갈아 접촉 간격을 구분한다. 실측 임계값은 검증 전 미확정이며 보행 지표만으로 질환·낙상 위험을 확정하지 않는다.",
            }

    def get_participant_anomalies(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            self._require_participant_read(conn, account, participant_id, share_token)
            selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
            items = evaluation.get("items") or []
            signals = []
            for item in items:
                if item.get("activity_signal"):
                    signals.append(
                        {
                            "date": item["date"],
                            "result_status": item.get("result_status"),
                            "decline_pattern": item.get("decline_pattern"),
                            "signal_rules": item.get("signal_rules") or [],
                            "activity_status": item.get("activity_status"),
                            "x": item.get("x"),
                            "m": item.get("m"),
                            "decrease_rate_pct": item.get("decrease_rate_pct"),
                            "z": item.get("z"),
                            "d": item.get("d"),
                            "s": item.get("s"),
                            "z_streak": item.get("z_streak"),
                            "d_streak": item.get("d_streak"),
                            "reason": item.get("reason"),
                            "next_action": item.get("next_action"),
                        }
                    )
            device_events = [
                {
                    "date": item["date"],
                    "device_check": bool(item.get("device_check")),
                    "device_check_new": bool(item.get("device_check_new")),
                    "missing_streak": item.get("missing_streak"),
                    "observation_quality": item.get("observation_quality"),
                    "reason": item.get("reason"),
                }
                for item in items
                if item.get("device_check")
            ]
            latest = items[-1] if items else None
            return {
                "participant_id": participant_id,
                "role": account["role"],
                "series": self._series_envelope(selection),
                "latest": {
                    "date": latest.get("date"),
                    "result_status": latest.get("result_status"),
                    "activity_status": latest.get("activity_status"),
                    "decline_pattern": latest.get("decline_pattern"),
                    "activity_signal": latest.get("activity_signal"),
                    "signal_rules": latest.get("signal_rules") or [],
                    "activity_signal_dates": evaluation.get("activity_signals") or [],
                    "device_check": latest.get("device_check"),
                    "device_check_new": latest.get("device_check_new"),
                    "missing_streak": latest.get("missing_streak"),
                    "observation_quality": latest.get("observation_quality"),
                    "reason": latest.get("reason"),
                    "next_action": latest.get("next_action"),
                    "m": latest.get("m"),
                    "x": latest.get("x", latest.get("steps")),
                    "decrease_rate_pct": latest.get("decrease_rate_pct"),
                    "modified_z": latest.get("z"),
                    "cusum_s": latest.get("s"),
                    "z_streak": latest.get("z_streak"),
                    "d_streak": latest.get("d_streak"),
                    "metric_baselines": latest.get("metric_baselines"),
                } if latest else None,
                "signals": signals,
                "device_events": device_events,
                "activity_signals": evaluation.get("activity_signals") or [],
                "device_checks": evaluation.get("device_checks") or [],
                "transitions": evaluation.get("transitions") or [],
                "history": [
                    {
                        "date": item["date"],
                        "steps": item.get("steps"),
                        "result_status": item.get("result_status"),
                        "activity_status": item.get("activity_status"),
                        "observation_quality": item.get("observation_quality"),
                        "m": item.get("m"),
                        "decrease_rate_pct": item.get("decrease_rate_pct"),
                        "z": item.get("z"),
                        "d": item.get("d"),
                        "s": item.get("s"),
                        "activity_signal": item.get("activity_signal"),
                        "device_check": item.get("device_check"),
                    }
                    for item in items[-30:]
                ],
                "observation_status": self._observation_status_for_series(conn, selection, evaluation),
                "note": "활동량 감소와 기기 결측은 독립적으로 관리한다. 결측만으로 활동 경보를 만들지 않으며 보행만으로 질환·복지 위기를 확정하지 않는다.",
            }

    def get_participant_observation_status(self, account: dict[str, Any], participant_id: str, *, source: str | None = None, device_pair_id: str | None = None, observation_scope: str | None = None, through_date: str | None = None, start_date: str | None = None, end_date: str | None = None, share_token: str | None = None) -> dict[str, Any]:
        with self._read() as conn:
            self._require_participant_read(conn, account, participant_id, share_token)
            selection, evaluation = self._extended_series_result(conn, participant_id, source=source, device_pair_id=device_pair_id, observation_scope=observation_scope, through_date=through_date, start_date=start_date, end_date=end_date)
            status = self._observation_status_for_series(conn, selection, evaluation)
            return {
                "participant_id": participant_id,
                "role": account["role"],
                "series": self._series_envelope(selection),
                "observation_status": status,
                "qualifying_source_note": "가상 A/B/C는 기존 일별 입력, 센서 소스는 KST 일별 집계와 설정된 유효 기준으로만 판정한다.",
            }

    def _sensor_snapshot_from_row(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        session = dict(row)
        raw = session.get("latest_result_json")
        base: dict[str, Any] | None = None
        if isinstance(raw, str) and raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    base = parsed
            except (TypeError, ValueError):
                base = None
        if base is None:
            calibration = {
                "required": session.get("source") == "arduino_realtime" and (session.get("replay_source") or "") != "simul_public_imu",
                "status": "simulation" if session.get("source") != "arduino_realtime" else "uncalibrated",
                "label": "시뮬레이션 · 실측 보정 아님" if session.get("source") != "arduino_realtime" else "보정 미완료",
                "sides": {},
                "note": "보정 상태 사전 계산 전",
            }
            base = realtime.evaluate_session(
                session, [], ml_runner=self.model_runner, model_runtime=self.model_runtime, calibration=calibration
            )
        return realtime.finalize_snapshot(
            base,
            session,
            now=self._clock(),
            stale_after_sec=self.realtime_stale_sec,
            offline_after_sec=self.realtime_offline_sec,
        )

    def ingest_sensor_packet(self, payload: dict[str, Any]) -> dict[str, Any]:
        received_at_monotonic = time.monotonic()
        server_received_at_ms = int(time.time() * 1000)
        if not isinstance(payload, dict):
            raise ServiceError("invalid_request", "요청 본문은 객체여야 합니다.", 400)
        session_id = payload.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            raise ServiceError("invalid_session", "session_id가 필요합니다.", 400)
        session_id = session_id.strip()
        with self._write() as conn:
            session_row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
            if session_row is None:
                raise ServiceError("session_not_found", "센서 세션을 먼저 등록해 주세요.", 404)
            participant = self._get_participant(conn, session_row["participant_id"])
            if participant["withdrawn_at"] is not None or participant["participation_consent"] != 1:
                raise ServiceError("participation_withdrawn", "참여 철회로 센서 수집이 중단된 참여자입니다.", 409)
            supplied_pair = payload.get("device_pair_id")
            if supplied_pair not in (None, "") and supplied_pair != session_row["device_pair_id"]:
                raise ServiceError("device_pair_mismatch", "패킷의 기기 쌍이 세션과 다릅니다.", 400)
            packet, packet_errors = adapt_sensor_packet(payload, default_device_pair_id=session_row["device_pair_id"])
            if packet is None:
                raise ServiceError("invalid_sensor_packet", "슬리퍼 패킷 형식이 올바르지 않습니다.", 400, {"errors": packet_errors})
            existing = conn.execute(
                """SELECT content_hash FROM sensor_packets
                   WHERE session_id=? AND side=? AND device_id=? AND boot_id=? AND seq=?""",
                (
                    session_id,
                    packet["side"],
                    packet["device_id"],
                    packet["boot_id"],
                    packet["seq"],
                ),
            ).fetchone()
            now_dt = self._clock()
            now_text = now_dt.astimezone(timezone.utc).isoformat(timespec="seconds")
            accepted = False
            duplicate = False
            conflict = False
            conflict_key = None
            if existing is not None:
                if existing["content_hash"] == packet["content_hash"]:
                    duplicate = True
                    conn.execute(
                        "UPDATE sensor_sessions SET duplicate_count=duplicate_count+1, last_packet_at=?, updated_at=? WHERE session_id=?",
                        (now_text, now_text, session_id),
                    )
                else:
                    conflict = True
                    conflict_key = {
                        "session_id": session_id,
                        "side": packet["side"],
                        "device_id": packet["device_id"],
                        "boot_id": packet["boot_id"],
                        "seq": packet["seq"],
                    }
                    conn.execute(
                        "UPDATE sensor_sessions SET conflict_count=conflict_count+1, last_packet_at=?, updated_at=? WHERE session_id=?",
                        (now_text, now_text, session_id),
                    )
            else:
                accepted = True
                conn.execute(
                    """INSERT INTO sensor_packets(session_id, side, device_id, boot_id, seq, t0_ms,
                       device_pair_id, rows_json, content_hash, wear_state, measuring, received_at, meta_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session_id,
                        packet["side"],
                        packet["device_id"],
                        packet["boot_id"],
                        packet["seq"],
                        packet["t0_ms"],
                        packet.get("device_pair_id"),
                        _json_dumps(packet["rows"]),
                        packet["content_hash"],
                        session_row["wear_state"],
                        1 if session_row["measurement_active"] else 0,
                        now_text,
                        _json_dumps(packet.get("sensor_meta") or {}),
                    ),
                )
                conn.execute(
                    "UPDATE sensor_sessions SET packet_count=packet_count+1, last_packet_at=?, updated_at=? WHERE session_id=?",
                    (now_text, now_text, session_id),
                )
            new_packet_row = None
            if accepted:
                inserted = conn.execute(
                    """SELECT * FROM sensor_packets WHERE session_id=? AND side=? AND device_id=? AND boot_id=? AND seq=?""",
                    (session_id, packet["side"], packet["device_id"], packet["boot_id"], packet["seq"]),
                ).fetchone()
                new_packet_row = dict(inserted) if inserted is not None else None
            self._recompute_sensor_session(conn, session_id, new_packet_row=new_packet_row)
            updated_row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
            snapshot = self._sensor_snapshot_from_row(updated_row)
            return {
                "accepted": accepted,
                "duplicate": duplicate,
                "conflict": conflict,
                "conflict_key": conflict_key,
                "packet": {
                    "side": packet["side"],
                    "device_id": packet["device_id"],
                    "boot_id": packet["boot_id"],
                    "seq": packet["seq"],
                    "t0_ms": packet["t0_ms"],
                    "row_count": len(packet["rows"]),
                },
                "snapshot": snapshot,
                "server_received_at_ms": server_received_at_ms,
                "server_processing_ms": (time.monotonic() - received_at_monotonic) * 1000.0,
            }

    def get_sensor_session_snapshot(self, session_id: str) -> dict[str, Any]:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                raise ServiceError("session_not_found", "센서 세션을 찾을 수 없습니다.", 404)
            return self._sensor_snapshot_from_row(row)

    def _latest_sensor_snapshot(self, conn: sqlite3.Connection, participant_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            """SELECT * FROM sensor_sessions WHERE participant_id=?
               ORDER BY COALESCE(last_packet_at, updated_at) DESC, started_at DESC, rowid DESC LIMIT 1""",
            (participant_id,),
        ).fetchone()
        if row is None:
            return None
        return self._sensor_snapshot_from_row(row)

    def get_realtime_for_account(self, account: dict[str, Any], share_token: str | None = None) -> dict[str, Any]:
        now_dt = self._clock()
        now_text = now_dt.astimezone(timezone.utc).isoformat(timespec="seconds")
        if account["role"] == "social_worker":
            with self._read() as conn:
                assigned = [
                    r["participant_id"]
                    for r in conn.execute(
                        "SELECT participant_id FROM social_worker_assignments WHERE account_id=? ORDER BY participant_id",
                        (account["id"],),
                    ).fetchall()
                ]
                participants = []
                for pid in assigned:
                    snap = self._snapshot(conn, pid, DEMO_DEADLINE_DATE)
                    participants.append(
                        {
                            "participant_id": pid,
                            "display_name": snap["participant"]["display_name"],
                            "realtime": self._latest_sensor_snapshot(conn, pid),
                            "daily": {
                                "today": {
                                    key: snap["today"].get(key)
                                    for key in (
                                        "steps",
                                        "m",
                                        "decrease_rate_pct",
                                        "activity_status",
                                        "activity_signal",
                                        "collection_state",
                                        "device_check",
                                        "missing_streak",
                                        "reason",
                                        "next_action",
                                    )
                                },
                                "case": snap["case"],
                                "guardian_response": snap["guardian_response"],
                            },
                            "demo": snap["demo"],
                            "fall_event": self._fall_realtime_event(pid, now_dt),
                        }
                    )
            return {
                "role": "social_worker",
                "generated_at": now_text,
                "participants": participants,
                "ai": {"enabled": False, "calls": 0, "note": "앱 LLM 기본 꺼짐 — 호출 0회"},
            }
        if account["role"] == "elder":
            if not account.get("participant_id"):
                raise ServiceError("forbidden", "어르신 본인 계정만 접근할 수 있습니다.", 403)
            with self._read() as conn:
                snapshot = self._latest_sensor_snapshot(conn, account["participant_id"])
                fall_event = self._fall_realtime_event(account["participant_id"], now_dt)
            return {
                "role": "elder",
                "generated_at": now_text,
                "participant_id": account["participant_id"],
                "realtime": snapshot,
                "fall_event": fall_event,
            }
        if account["role"] == "guardian":
            with self._read() as conn:
                participant = self._guardian_active_participant(conn, account, share_token)
                snap = self._snapshot(conn, participant["id"], DEMO_DEADLINE_DATE)
                own_responses = [
                    r for r in snap["guardian_responses"] if r["guardian_account_id"] == account["id"]
                ]
                snapshot = self._latest_sensor_snapshot(conn, participant["id"])
                fall_event = self._fall_realtime_event(participant["id"], now_dt)
            return {
                "role": "guardian",
                "generated_at": now_text,
                "participant": {
                    "id": participant["id"],
                    "display_name": participant["display_name"],
                    "sharing_active": snap["participant"]["sharing_active"],
                },
                "realtime": snapshot,
                "fall_event": fall_event,
                "case": snap["case"],
                "my_response": own_responses[-1] if own_responses else None,
                "actual_push": False,
            }
        raise ServiceError("forbidden", "접근 권한이 없습니다.", 403)

    def copy_database(self, destination: str | os.PathLike[str]) -> dict[str, Any]:
        """테스트용 독립 DB 사본(백업 API). 원본과 트랜잭션/WAL을 공유하지 않는다."""
        dest_path = Path(destination)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        if dest_path.exists():
            dest_path.unlink()
        src = self._connect()
        dst = sqlite3.connect(str(dest_path))
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()
        return {"source": self.db_path, "destination": str(dest_path)}
