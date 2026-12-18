"""실시간 2초 IMU 입력 윈도우의 시간축·결측·중복·지터·복구 회귀 테스트."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from app.service import WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
TOKEN = "test-device-token-window"
BASE_MS = 1_700_000_000_000
PAIR = "WIN-PAIR-B"
SID = "win-session"


def make_service(tmp_path, name="window.db"):
    service = WalkCareService(tmp_path / name, device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    service.register_sensor_session(
        {
            "session_id": SID,
            "participant_id": "B",
            "device_pair_id": PAIR,
            "source": "sensor_simulator",
            "wear_state": "worn",
            "measurement_active": True,
        }
    )
    return service


def make_packet(sec: int, side: str, *, drop_rel: int | None = None, duplicate_rel: int | None = None, jitter: bool = False):
    packet = build_packet(
        session_id=SID,
        participant_id="B",
        device_pair_id=PAIR,
        side=side,
        seq=sec,
        t0_ms=BASE_MS + sec * 1000,
        scenario="normal",
    )
    rows = [list(row) for row in packet["rows"]]
    if drop_rel is not None:
        rows = [row for row in rows if int(row[0]) != drop_rel]
    if duplicate_rel is not None:
        duplicate = copy.deepcopy(next(row for row in rows if int(row[0]) == duplicate_rel))
        rows.append(duplicate)
    if jitter:
        pattern = [0, 3, -2, 1, -3, 2, -1, 0, 2, -2]
        for i, row in enumerate(rows):
            row[0] = int(row[0]) + pattern[i % len(pattern)]
    packet["rows"] = rows
    return packet


def send(service, sec: int, *, left=None, right=None):
    left_opts = left or {}
    right_opts = right or {}
    service.ingest_sensor_packet(make_packet(sec, "left", **left_opts))
    service.ingest_sensor_packet(make_packet(sec, "right", **right_opts))
    return service.get_sensor_session_snapshot(SID)


def assert_hold(snap):
    assert snap["ml_window"]["valid"] is False
    assert snap["ml"]["used"] is False
    assert snap["ml"]["prediction_status"] == "hold"
    assert snap["ml"]["label"] is None
    assert snap["display"]["state"] not in ("walking", "standing")


def assert_inferred(snap):
    assert snap["ml_window"]["valid"] is True
    assert snap["ml"]["prediction_status"] == "predicted"
    assert snap["ml"]["label"] in ("walking", "standing")
    assert snap["display"]["state"] in ("walking", "standing")
    assert snap["ml_window"]["sample_count_left"] == 100
    assert snap["ml_window"]["sample_count_right"] == 100
    assert snap["ml_window"]["left"]["missing_slots_ms"] == []
    assert snap["ml_window"]["right"]["missing_slots_ms"] == []
    assert snap["ml_window"]["left"]["duplicate_times_ms"] == []
    assert snap["ml_window"]["right"]["duplicate_times_ms"] == []


def test_left_single_missing_row_during_normal_inference_is_held(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        snap = send(service, 1)
        assert_inferred(snap)
        # 세 번째 1초 패킷의 왼발 740ms 행만 누락(이전 구간 980ms 샘플을 끌어와 채우면 안 됨)
        snap = send(service, 2, left={"drop_rel": 740})
        win = snap["ml_window"]
        assert win["sync_offset_ms"] == 0.0  # 마지막 샘플 시각은 같아도 통과하면 안 됨
        assert win["sample_count_left"] == 99 and win["sample_count_right"] == 100
        assert win["grid_start_ms"] == BASE_MS + 1000
        assert win["grid_end_ms"] == BASE_MS + 2980
        assert win["left"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert win["right"]["missing_slots_ms"] == []
        assert win["left"]["sample_count"] == 99
        assert_hold(snap)
        assert win["reason"] == "insufficient_window"
        assert "left_missing_slots=1" in (win.get("reason_detail") or "")
    finally:
        service.close()


def test_right_single_missing_row_during_normal_inference_is_held(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        snap = send(service, 2, right={"drop_rel": 740})
        win = snap["ml_window"]
        assert win["sample_count_left"] == 100 and win["sample_count_right"] == 99
        assert win["right"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert win["left"]["missing_slots_ms"] == []
        assert win["sync_offset_ms"] == 0.0
        assert_hold(snap)
    finally:
        service.close()


def test_both_feet_missing_same_timestamp_is_held(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        snap = send(service, 2, left={"drop_rel": 740}, right={"drop_rel": 740})
        win = snap["ml_window"]
        assert win["sample_count_left"] == 99 and win["sample_count_right"] == 99
        assert win["left"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert win["right"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert win["sync_offset_ms"] == 0.0
        assert_hold(snap)
    finally:
        service.close()


def test_duplicate_timestamp_with_100_sample_count_is_held(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        # 740ms 제거 + 720ms 복제 → 행 수는 50/200개 그대로지만 중복 시각이 존재
        snap = send(service, 2, left={"drop_rel": 740, "duplicate_rel": 720})
        win = snap["ml_window"]
        assert win["sample_count_left"] == 100
        assert win["left"]["duplicate_times_ms"] == [BASE_MS + 2720]
        assert win["left"]["duplicate_slots_ms"] == [BASE_MS + 2720]
        assert win["left"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert_hold(snap)
        assert "duplicate_times" in (win.get("reason_detail") or "")
    finally:
        service.close()


def test_fine_timestamp_jitter_is_allowed_but_missing_is_not(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        # ±3ms 지터(50Hz 간격 절반 미만): 100개 슬롯이 모두 채워지면 정상 추론 유지
        snap = send(service, 2, left={"jitter": True}, right={"jitter": True})
        win = snap["ml_window"]
        assert win["valid"] is True
        assert win["left"]["max_jitter_ms"] is not None and win["left"]["max_jitter_ms"] <= win["grid_tolerance_ms"]
        assert win["right"]["max_jitter_ms"] is not None and win["right"]["max_jitter_ms"] <= win["grid_tolerance_ms"]
        assert win["left"]["missing_slots_ms"] == [] and win["left"]["duplicate_times_ms"] == []
        assert_inferred(snap)
        # 같은 지터 상태에서 한 행이 빠지면(다음 창) 누락으로 보류
        snap = send(service, 3, left={"jitter": True, "drop_rel": 740}, right={"jitter": True})
        assert_hold(snap)
    finally:
        service.close()


def test_missing_window_recovers_automatically_after_two_seconds_of_valid_data(tmp_path):
    service = make_service(tmp_path)
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        assert_hold(send(service, 2, left={"drop_rel": 740}))
        # 3초 패킷까지는 2초 창이 결측 시각(2740ms)을 포함해 여전히 보류
        snap3 = send(service, 3)
        assert snap3["ml_window"]["grid_start_ms"] == BASE_MS + 2000
        assert BASE_MS + 2740 in snap3["ml_window"]["left"]["missing_slots_ms"]
        assert_hold(snap3)
        # 4초 패킷을 더하면 최근 2초 창(3000~4980ms)에서 결측이 빠져 자동 복구
        snap4 = send(service, 4)
        assert snap4["ml_window"]["grid_start_ms"] == BASE_MS + 3000
        assert snap4["ml_window"]["grid_end_ms"] == BASE_MS + 4980
        assert_inferred(snap4)
    finally:
        service.close()


def test_server_restart_preserves_incomplete_quality_judgment(tmp_path):
    db_path = tmp_path / "restart_window.db"
    service = make_service(tmp_path, "restart_window.db")
    try:
        send(service, 0)
        assert_inferred(send(service, 1))
        before = send(service, 2, left={"drop_rel": 740})
        assert_hold(before)
        before_win = copy.deepcopy(before["ml_window"])
        service.close()
        service = WalkCareService(db_path, device_token=TOKEN, model_dir=MODEL_DIR)
        assert service.initialize() is False
        after = service.get_sensor_session_snapshot(SID)
        assert_hold(after)
        after_win = after["ml_window"]
        for key in (
            "valid", "reason", "sample_count_left", "sample_count_right",
            "grid_start_ms", "grid_end_ms", "expected_samples", "expected_interval_ms",
            "grid_tolerance_ms", "span_ms_left", "span_ms_right", "sync_offset_ms",
        ):
            assert after_win[key] == before_win[key]
        assert after_win["left"]["missing_slots_ms"] == [BASE_MS + 2740]
        assert after_win["right"]["missing_slots_ms"] == []
        # 재시작 뒤에도 정상 2초가 쌓이면 복구된다.
        send(service, 3)
        assert_inferred(send(service, 4))
    finally:
        service.close()
