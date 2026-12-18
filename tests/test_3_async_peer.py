"""좌우 패킷 비동기 도착·고정 시간 격자·중복 추론 방지·대기 시간 초과 회귀 테스트."""
from __future__ import annotations

import copy
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.service import WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
TOKEN = "test-device-token-async"
BASE_MS = 1_700_000_000_000
PAIR = "ASYNC-PAIR-B"
SID = "async-session"
T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc)


def make_service(tmp_path, name="async.db", *, peer_wait_ms=1000.0):
    service = WalkCareService(tmp_path / name, device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    service.peer_wait_ms = peer_wait_ms
    clock = [T0]
    service._clock = lambda: clock[0]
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
    return service, clock


def packet(sec: int, side: str, *, drop_rel=None, rel_shift=None):
    p = build_packet(session_id=SID, participant_id="B", device_pair_id=PAIR, side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal")
    rows = []
    for row in p["rows"]:
        rel = int(row[0])
        if drop_rel is not None and rel == drop_rel:
            continue
        new_row = list(row)
        if rel_shift and rel in rel_shift:
            new_row[0] = rel + rel_shift[rel]
        rows.append(new_row)
    p["rows"] = rows
    return p


def send(service, sec: int, *, left_opts=None, right_opts=None):
    service.ingest_sensor_packet(packet(sec, "left", **(left_opts or {})))
    service.ingest_sensor_packet(packet(sec, "right", **(right_opts or {})))
    return service.get_sensor_session_snapshot(SID)


def send_side(service, sec: int, side: str, **opts):
    service.ingest_sensor_packet(packet(sec, side, **opts))
    return service.get_sensor_session_snapshot(SID)


def assert_valid(snap):
    win = snap["ml_window"]
    assert win["valid"] is True
    assert win["sample_count_left"] == 100 and win["sample_count_right"] == 100
    assert win["left"]["missing_slots_ms"] == [] and win["right"]["missing_slots_ms"] == []
    assert win["left"]["duplicate_times_ms"] == [] and win["right"]["duplicate_times_ms"] == []
    assert snap["ml"]["prediction_status"] == "predicted"
    assert snap["display"]["state"] in ("walking", "standing")


def assert_held(snap):
    assert snap["ml_window"]["valid"] is False
    assert snap["ml"]["prediction_status"] == "hold"
    assert snap["ml"]["label"] is None
    assert snap["display"]["state"] not in ("walking", "standing")


def test_both_feet_last_980ms_sample_missing_is_held(tmp_path):
    service, clock = make_service(tmp_path, "last_missing.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        # 세 번째 패킷 t0=2000, 양발 모두 980ms 샘플 누락. 격자는 t0+980=2980에 고정되어야 한다.
        snap = send(service, 2, left_opts={"drop_rel": 980}, right_opts={"drop_rel": 980})
        win = snap["ml_window"]
        assert win["grid_start_ms"] == BASE_MS + 1000
        assert win["grid_end_ms"] == BASE_MS + 2980
        assert win["sample_count_left"] == 99 and win["sample_count_right"] == 99
        assert win["left"]["missing_slots_ms"] == [BASE_MS + 2980]
        assert win["right"]["missing_slots_ms"] == [BASE_MS + 2980]
        assert win["span_ms_left"] is not None and win["span_ms_right"] is not None
        assert_held(snap)
    finally:
        service.close()


def test_both_feet_first_sample_missing_is_held(tmp_path):
    service, clock = make_service(tmp_path, "first_missing.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        snap = send(service, 2, left_opts={"drop_rel": 0}, right_opts={"drop_rel": 0})
        win = snap["ml_window"]
        assert win["grid_start_ms"] == BASE_MS + 1000 and win["grid_end_ms"] == BASE_MS + 2980
        assert win["sample_count_left"] == 99 and win["sample_count_right"] == 99
        assert win["left"]["missing_slots_ms"] == [BASE_MS + 2000]
        assert win["right"]["missing_slots_ms"] == [BASE_MS + 2000]
        assert_held(snap)
    finally:
        service.close()


def test_jitter_minus5_mid_and_plus5_last_is_valid_and_preserves_actual_times(tmp_path):
    service, clock = make_service(tmp_path, "jitter_5.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        # 740ms -5ms, 980ms +5ms. 격자는 t0+예정시각(2000~2980)에 고정.
        shifts = {740: -5, 980: 5}
        snap = send(service, 2, left_opts={"rel_shift": shifts}, right_opts={"rel_shift": shifts})
        win = snap["ml_window"]
        assert win["grid_start_ms"] == BASE_MS + 1000 and win["grid_end_ms"] == BASE_MS + 2980
        assert win["left"]["max_jitter_ms"] == pytest.approx(5.0)
        assert win["right"]["max_jitter_ms"] == pytest.approx(5.0)
        assert_valid(snap)
        # 실제 측정 시각은 보정/스냅되지 않고 보존된다.
        left_times = {round(s["abs_ms"]) for s in snap["imu_series"]["left"]}
        right_times = {round(s["abs_ms"]) for s in snap["imu_series"]["right"]}
        assert BASE_MS + 2000 + 735 in left_times and BASE_MS + 2000 + 985 in left_times
        assert BASE_MS + 2000 + 735 in right_times and BASE_MS + 2000 + 985 in right_times
    finally:
        service.close()


def test_jitter_tolerance_boundary_8ms_is_valid(tmp_path):
    service, clock = make_service(tmp_path, "tolerance8.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        # -8ms / +8ms 경계는 허용
        snap8 = send(service, 2, left_opts={"rel_shift": {740: -8, 980: 8}}, right_opts={"rel_shift": {740: -8, 980: 8}})
        assert snap8["ml_window"]["left"]["max_jitter_ms"] == pytest.approx(8.0)
        assert snap8["ml_window"]["right"]["max_jitter_ms"] == pytest.approx(8.0)
        assert snap8["ml_window"]["grid_end_ms"] == BASE_MS + 2980
        assert_valid(snap8)
    finally:
        service.close()


def test_jitter_tolerance_9ms_over_limit_is_held(tmp_path):
    service, clock = make_service(tmp_path, "tolerance9.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        # -9ms / +9ms는 허용 범위(8ms) 초과로 보류
        snap9 = send(service, 2, left_opts={"rel_shift": {740: -9, 980: 9}}, right_opts={"rel_shift": {740: -9, 980: 9}})
        win9 = snap9["ml_window"]
        assert win9["valid"] is False
        assert win9["grid_start_ms"] == BASE_MS + 1000 and win9["grid_end_ms"] == BASE_MS + 2980
        # -9ms 샘플(2731)은 2740 슬롯에, +9ms 샘플(2989)은 2980 슬롯에 매칭되지 않는다.
        assert BASE_MS + 2000 + 740 in win9["left"]["missing_slots_ms"]
        assert BASE_MS + 2000 + 980 in win9["left"]["missing_slots_ms"]
        assert_held(snap9)
    finally:
        service.close()


def test_left_packet_arrives_first_pending_then_right_infers_once(tmp_path):
    service, clock = make_service(tmp_path, "left_first.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        calls = []
        original = service.model_runtime.predict_all

        def counted(features, raw_window, context):
            if features is not None or raw_window is not None:
                calls.append(context.get("both_feet_valid"))
            return original(features, raw_window, context)

        service.model_runtime.predict_all = counted
        # 왼발 3초 패킷 먼저 도착: 오른발 패킷을 기다리며 pending, 새 예측 없음
        pending = send_side(service, 2, "left")
        assert pending["display"]["state"] == "pending"
        assert pending["display"]["label"] == "양발 패킷 대기 중"
        assert pending["ml"]["prediction_status"] == "hold" and pending["ml"]["hold_reason"] == "awaiting_peer_packet"
        assert pending["ml"]["label"] is None and pending["ml"]["probabilities"] is None
        assert pending["ml_window"]["valid"] is False and pending["ml_window"]["reason"] == "awaiting_peer_packet"
        assert pending["pending_inference"]["pending"] is True
        assert pending["pending_inference"]["waiting_for"] == "right"
        assert pending["pending_inference"]["arrived_side"] == "left"
        assert pending["pending_inference"]["interval_t0_ms"] == BASE_MS + 2000
        assert pending["quality"] == "pending"
        assert "previous_prediction" in pending
        assert pending["previous_prediction"]["label"] in ("walking", "standing")
        assert pending["previous_prediction"]["last_measurement_ms"] == BASE_MS + 1980
        assert calls == []  # pending 중 실제 추론 없음
        # 오른발 도착 → 같은 시간 구간 확보 후 한 번만 추론
        ready = send_side(service, 2, "right")
        assert_valid(ready)
        assert calls == [True]
        assert ready["ml_window"]["grid_start_ms"] == BASE_MS + 1000
        assert ready["ml_window"]["grid_end_ms"] == BASE_MS + 2980
        assert "pending_inference" not in ready or ready.get("pending_inference") is None
    finally:
        service.close()


def test_right_packet_arrives_first_pending_then_left_infers_once(tmp_path):
    service, clock = make_service(tmp_path, "right_first.db")
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        calls = []
        original = service.model_runtime.predict_all

        def counted(features, raw_window, context):
            if features is not None or raw_window is not None:
                calls.append(context.get("both_feet_valid"))
            return original(features, raw_window, context)

        service.model_runtime.predict_all = counted
        pending = send_side(service, 2, "right")
        assert pending["display"]["state"] == "pending"
        assert pending["pending_inference"]["waiting_for"] == "left"
        assert pending["pending_inference"]["arrived_side"] == "right"
        assert pending["previous_prediction"]["label"] in ("walking", "standing")
        assert calls == []
        ready = send_side(service, 2, "left")
        assert_valid(ready)
        assert calls == [True]
    finally:
        service.close()


def test_normal_async_arrival_duplicate_retransmission_and_sliding_window_single_inference(tmp_path):
    service, clock = make_service(tmp_path, "dedup.db")
    try:
        calls = []
        original = service.model_runtime.predict_all

        def counted(features, raw_window, context):
            if features is not None or raw_window is not None:
                calls.append((features is not None, raw_window is not None, context.get("both_feet_valid")))
            return original(features, raw_window, context)

        service.model_runtime.predict_all = counted
        # 1초차: 아직 2초 미확보 → 추론 없음
        assert_held(send(service, 0))
        assert calls == []
        # 2초차: 최초 2초 확보 → 1회 추론
        snap1 = send(service, 1)
        assert_valid(snap1)
        assert len(calls) == 1
        assert snap1["ml_window"]["grid_start_ms"] == BASE_MS
        assert snap1["ml_window"]["grid_end_ms"] == BASE_MS + 1980
        # 3초차 왼발 먼저: pending, 추론 없음
        assert send_side(service, 2, "left")["display"]["state"] == "pending"
        assert len(calls) == 1
        # 3초차 오른발 도착: 새 슬라이딩 창(1000~2980)으로 1회 추론
        snap2 = send_side(service, 2, "right")
        assert_valid(snap2)
        assert len(calls) == 2
        assert snap2["ml_window"]["grid_start_ms"] == BASE_MS + 1000
        assert snap2["ml_window"]["grid_end_ms"] == BASE_MS + 2980
        # 같은 구간 재전송/중복 패킷은 중복 추론하지 않는다.
        dup_left = service.ingest_sensor_packet(packet(2, "left"))
        dup_right = service.ingest_sensor_packet(packet(2, "right"))
        assert dup_left["duplicate"] is True and dup_right["duplicate"] is True
        after_dup = service.get_sensor_session_snapshot(SID)
        assert_valid(after_dup)
        assert len(calls) == 2
        # 동일 스냅샷 반복 조회도 추론 없음
        for _ in range(3):
            service.get_sensor_session_snapshot(SID)
        assert len(calls) == 2
        # 4초차 왼발 먼저 → 오른발: 창이 2000~3980으로 한 칸 더 이동하며 1회 추론
        assert send_side(service, 3, "left")["display"]["state"] == "pending"
        assert len(calls) == 2
        snap3 = send_side(service, 3, "right")
        assert_valid(snap3)
        assert len(calls) == 3
        assert snap3["ml_window"]["grid_start_ms"] == BASE_MS + 2000
        assert snap3["ml_window"]["grid_end_ms"] == BASE_MS + 3980
    finally:
        service.close()


def test_one_side_never_arrives_pending_times_out_then_connection_loss_distinct(tmp_path):
    service, clock = make_service(tmp_path, "timeout.db", peer_wait_ms=1000.0)
    try:
        send(service, 0)
        assert_valid(send(service, 1))
        pending = send_side(service, 2, "left")
        assert pending["display"]["state"] == "pending"
        assert pending["pending_inference"]["timed_out"] is False
        # 허용 대기 0.5초: 여전히 pending
        clock[0] = T0 + timedelta(milliseconds=500)
        waiting = service.get_sensor_session_snapshot(SID)
        assert waiting["display"]["state"] == "pending"
        assert waiting["pending_inference"]["timed_out"] is False
        assert waiting["pending_inference"]["remaining_wait_ms"] == pytest.approx(500.0)
        # 허용 대기 1초 초과(연결 자체는 아직 connected): 측정 불충분, 연결 끊김 아님
        clock[0] = T0 + timedelta(milliseconds=1100)
        timed_out = service.get_sensor_session_snapshot(SID)
        assert timed_out["connection_status"] == "connected"
        assert timed_out["pending_inference"]["timed_out"] is True
        assert timed_out["pending_inference"]["remaining_wait_ms"] == 0.0
        assert timed_out["quality"] == "insufficient"
        assert timed_out["display"]["state"] == "insufficient"
        assert timed_out["display"]["label"] == "측정 불충분"
        assert timed_out["display"]["hold_reason"] == "peer_packet_timeout"
        assert timed_out["ml"]["hold_reason"] == "peer_packet_timeout"
        assert timed_out["ml"]["probabilities"] is None
        assert timed_out["previous_prediction"]["label"] in ("walking", "standing")
        # 실제 연결 끊김(수신 자체가 오래 없음): disconnected로 구분
        clock[0] = T0 + timedelta(seconds=10)
        offline = service.get_sensor_session_snapshot(SID)
        assert offline["connection_status"] == "offline"
        assert offline["display"]["state"] == "disconnected"
        assert offline["display"]["hold_reason"] == "connection_not_connected"
        # 늦게 오른발이 도착하면 같은 시간 구간이 확보되어 다시 정상 추론
        clock[0] = T0 + timedelta(seconds=10)
        ready = send_side(service, 2, "right")
        assert_valid(ready)
        assert ready.get("pending_inference") is None
    finally:
        service.close()
