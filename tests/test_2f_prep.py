from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import realtime, sensor_incremental
from app.service import WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
TOKEN = "test-device-token-2f"
BASE_MS = 1_700_000_000_000


def register_arduino(service, session_id="sess-ard", pair="ARD-PAIR-B"):
    return service.register_sensor_session(
        {
            "session_id": session_id,
            "participant_id": "B",
            "device_pair_id": pair,
            "source": "arduino_realtime",
            "wear_state": "worn",
            "measurement_active": True,
            "closed": False,
        }
    )


def raw_mpu_packet(session_id, pair, side, seq, t0_ms, *, firmware_calibrated=False, pressure_mode="adc", scenario="normal"):
    packet = build_packet(
        session_id=session_id,
        participant_id="B",
        device_pair_id=pair,
        side=side,
        seq=seq,
        t0_ms=t0_ms,
        scenario=scenario,
    )
    packet["imu_units"] = "mpu6050_raw"
    packet["imu_calibrated"] = firmware_calibrated
    packet["pressure_mode"] = pressure_mode
    for row in packet["rows"]:
        row[5] /= 9.80665
        row[6] /= 9.80665
        row[7] /= 9.80665
        row[8] *= 180.0 / math.pi
        row[9] *= 180.0 / math.pi
        row[10] *= 180.0 / math.pi
        if pressure_mode == "adc":
            row[1] = 100.0 + row[1] * 800.0
            row[2] = 100.0 + row[2] * 800.0
    return packet


def _calibration_payload(service, pair):
    payload = {
        "device_pair_id": pair,
        "side": "both",
        "status": "calibrated",
        "gyro_bias_rad_s": [0.001, 0.0, -0.002],
        "accel_offset_m_s2": [0.0, 0.0, 0.0],
        "accel_scale": [1.0, 1.0, 1.0],
        "gravity_m_s2": 9.80665,
        "sample_rate_hz": 50.0,
        "axis_orientation": "test fixture only",
        "pressure_heel_unloaded": 0.0,
        "pressure_ball_unloaded": 0.0,
        "pressure_heel_worn": 1.0,
        "pressure_ball_worn": 1.0,
        "adc_heel_unloaded": 100.0,
        "adc_heel_worn": 900.0,
        "adc_ball_unloaded": 100.0,
        "adc_ball_worn": 900.0,
        "saturation_accel": False,
        "saturation_gyro": False,
    }
    assert service.submit_sensor_calibration(payload)["ok"] is True


def test_arduino_units_calibration_adc_and_firmware_skip(tmp_path):
    service = WalkCareService(tmp_path / "ard.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        register_arduino(service, "ard-1", "ARD-PAIR-1")
        for seq in range(2):
            for side in ("left", "right"):
                service.ingest_sensor_packet(raw_mpu_packet("ard-1", "ARD-PAIR-1", side, seq, BASE_MS + seq * 1000))
        before = service.get_sensor_session_snapshot("ard-1")
        assert before["calibration"]["status"] == "uncalibrated"
        assert before["display"]["state"] == "calibration_required"
        assert before["processing"]["actual_calibration_allowed"] is True
        assert before["processing"]["unit_conversion_applied_packets"] == 4
        assert before["processing"]["imu_calibration_applied_packets"] == 0
        assert before["processing"]["pressure_adc_missing_calibration_packets"] == 4
        assert before["steps"]["total"] == 0
        assert before["ml"]["hold_reason"] == "calibration_required"

        _calibration_payload(service, "ARD-PAIR-1")
        after = service.get_sensor_session_snapshot("ard-1")
        assert after["calibration"]["status"] == "calibrated"
        assert after["processing"]["imu_calibration_applied_packets"] == 4
        assert after["processing"]["pressure_adc_conversion_applied_packets"] == 4
        assert after["processing"]["pressure_adc_missing_calibration_packets"] == 0
        assert after["steps"]["total"] == 4
        assert after["display"]["state"] == "walking"
        assert after["ml"]["prediction_status"] == "predicted"
        assert 0.0 <= after["pressure"]["left"]["heel"] <= 1.0
        assert 0.0 <= after["pressure"]["right"]["ball"] <= 1.0
        # 변환 후 원래 물리 단위에 가까워졌는지 확인(테스트 보정값 기준).
        sample = after["imu_series"]["left"][-1]
        assert -20.0 <= sample["ax"] <= 20.0
        assert abs(sample["gx"]) <= 30.0

        # 펌웨어에서 이미 보정한 패킷은 서버 보정을 중복 적용하지 않는다.
        register_arduino(service, "ard-fw", "ARD-PAIR-FW")
        fw_cal = copy.deepcopy({
            "device_pair_id": "ARD-PAIR-FW",
            "side": "both",
            "status": "calibrated",
            "gyro_bias_rad_s": [0.5, 0.5, 0.5],
            "accel_offset_m_s2": [0.0, 0.0, 0.0],
            "accel_scale": [1.0, 1.0, 1.0],
            "gravity_m_s2": 9.80665,
            "sample_rate_hz": 50.0,
            "axis_orientation": "test fixture only",
            "pressure_heel_unloaded": 0.0,
            "pressure_ball_unloaded": 0.0,
            "pressure_heel_worn": 1.0,
            "pressure_ball_worn": 1.0,
            "saturation_accel": False,
            "saturation_gyro": False,
        })
        assert service.submit_sensor_calibration(fw_cal)["ok"] is True
        fw_packet = raw_mpu_packet("ard-fw", "ARD-PAIR-FW", "left", 0, BASE_MS, firmware_calibrated=True, pressure_mode="normalized")
        service.ingest_sensor_packet(fw_packet)
        fw_snap = service.get_sensor_session_snapshot("ard-fw")
        assert fw_snap["processing"]["unit_conversion_applied_packets"] == 1
        assert fw_snap["processing"]["imu_calibration_applied_packets"] == 0
        assert fw_snap["processing"]["firmware_calibrated_packets"] == 1
        raw_row = fw_packet["rows"][0]
        expected_gx = raw_row[8] * math.pi / 180.0
        assert abs(fw_snap["imu_series"]["left"][0]["gx"] - expected_gx) < 1e-9

        # 시뮬레이터에는 보정 레코드가 있어도 실제 기기 보정과 단위 변환을 적용하지 않는다.
        service.register_sensor_session(
            {
                "session_id": "sim-sep",
                "participant_id": "B",
                "device_pair_id": "SIM-PAIR-SEP",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        sim_cal = copy.deepcopy(fw_cal)
        sim_cal["device_pair_id"] = "SIM-PAIR-SEP"
        assert service.submit_sensor_calibration(sim_cal)["ok"] is True
        for side in ("left", "right"):
            service.ingest_sensor_packet(build_packet(session_id="sim-sep", participant_id="B", device_pair_id="SIM-PAIR-SEP", side=side, seq=0, t0_ms=BASE_MS, scenario="normal"))
        sim_snap = service.get_sensor_session_snapshot("sim-sep")
        assert sim_snap["calibration"]["status"] == "simulation"
        assert sim_snap["processing"]["actual_calibration_allowed"] is False
        assert sim_snap["processing"]["imu_calibration_applied_packets"] == 0
        assert sim_snap["processing"]["unit_conversion_applied_packets"] == 0
        assert sim_snap["processing"]["pressure_adc_conversion_applied_packets"] == 0
    finally:
        service.close()


def _normalize(value):
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items() if k != "inference_ms"}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    return value


def assert_incremental_matches_full(service: WalkCareService, session_id: str):
    with service._read() as conn:
        row = conn.execute("SELECT * FROM sensor_sessions WHERE session_id=?", (session_id,)).fetchone()
        session = dict(row)
        packets = [dict(r) for r in conn.execute("SELECT * FROM sensor_packets WHERE session_id=? ORDER BY t0_ms, side, seq", (session_id,)).fetchall()]
        calibration = service._calibration_for_session(conn, session)
        state = service._sensor_state_load(conn, session_id)
    assert state is not None
    incremental = sensor_incremental.render_base(
        state,
        session,
        calibration_info=calibration,
        model_runtime=service.model_runtime,
        ml_runner=service.model_runner,
    )
    full = realtime.evaluate_session(
        session,
        packets,
        ml_runner=service.model_runner,
        model_runtime=service.model_runtime,
        calibration=calibration,
    )
    assert _normalize(incremental) == _normalize(full)


def test_incremental_parity_retransmission_reverse_gap_restart_and_pruning(tmp_path):
    service = WalkCareService(tmp_path / "inc.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.register_sensor_session(
            {
                "session_id": "inc",
                "participant_id": "B",
                "device_pair_id": "SIM-PAIR-INC",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        rebuild_calls = {"n": 0}
        original_rebuild = service._rebuild_sensor_state

        def counted_rebuild(*args, **kwargs):
            rebuild_calls["n"] += 1
            return original_rebuild(*args, **kwargs)

        service._rebuild_sensor_state = counted_rebuild
        # 같은 초에 오른발이 먼저 도착해도 정상 증분 처리되고 전체 재계산과 일치한다.
        for sec in range(3):
            order = ("right", "left") if sec == 1 else ("left", "right")
            for side in order:
                service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal"))
        assert_incremental_matches_full(service, "inc")
        assert rebuild_calls["n"] == 0  # 세션 등록 시 빈 상태 저장, 정상 수신은 전체 재계산 없음

        # 3초를 건너뛰고 4초가 오면 누락 창을 불충분으로 반영한다.
        for side in ("left", "right"):
            service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side=side, seq=4, t0_ms=BASE_MS + 4000, scenario="normal"))
        assert_incremental_matches_full(service, "inc")
        gap = service.get_sensor_session_snapshot("inc")
        assert gap["insufficient_seconds"] >= 1
        assert gap["quality"] == "insufficient"
        assert any("4000ms" not in r and "3000ms 창" in r for r in gap["reasons"])

        # 뒤늦게 도착한 이전 창 패킷은 전체 재구성으로 정확히 반영된다.
        service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side="left", seq=3, t0_ms=BASE_MS + 3000, scenario="normal"))
        service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side="right", seq=3, t0_ms=BASE_MS + 3000, scenario="normal"))
        assert_incremental_matches_full(service, "inc")
        assert rebuild_calls["n"] >= 1

        # 재전송은 중복 집계하지 않는다.
        dup = service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side="left", seq=4, t0_ms=BASE_MS + 4000, scenario="normal"))
        assert dup["duplicate"] is True
        after_dup = dup["snapshot"]
        assert_incremental_matches_full(service, "inc")

        # 서버 재시작 후에도 증분 상태가 이어지고 누적 걸음·중복 수가 유지된다.
        steps_before = after_dup["steps"]["total"]
        service.close()
        service = WalkCareService(tmp_path / "inc.db", device_token=TOKEN, model_dir=MODEL_DIR)
        assert service.initialize() is False
        rebuild_calls["n"] = 0
        original_rebuild = service._rebuild_sensor_state

        def counted_rebuild2(*args, **kwargs):
            rebuild_calls["n"] += 1
            return original_rebuild(*args, **kwargs)

        service._rebuild_sensor_state = counted_rebuild2
        for side in ("left", "right"):
            service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side=side, seq=5, t0_ms=BASE_MS + 5000, scenario="normal"))
        after_restart = service.get_sensor_session_snapshot("inc")
        assert after_restart["steps"]["total"] == steps_before + 2
        assert after_restart["duplicate_count"] == 1
        assert rebuild_calls["n"] == 0
        assert_incremental_matches_full(service, "inc")

        # 오래 쌓여도 원본 테일·최근 버퍼는 상한이 유지된다.
        for sec in range(6, 36):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="inc", participant_id="B", device_pair_id="SIM-PAIR-INC", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal"))
        long_snap = service.get_sensor_session_snapshot("inc")
        with service._read() as conn:
            state = service._sensor_state_load(conn, "inc")
        assert len(state["tail_windows"]) <= sensor_incremental.TAIL_WINDOWS
        assert len(state["feature_series"]["left"]) <= sensor_incremental.FEATURE_BUFFER
        assert len(state["feature_series"]["right"]) <= sensor_incremental.FEATURE_BUFFER
        assert len(state["pressure_series"]["left"]) <= sensor_incremental.PRESSURE_BUFFER
        assert len(state["pressure_series"]["right"]) <= sensor_incremental.PRESSURE_BUFFER
        assert long_snap["valid_seconds"] >= 30
        assert long_snap["steps"]["total"] > steps_before
        assert_incremental_matches_full(service, "inc")
    finally:
        service.close()


def test_mpu6050_register_lsb_units_distinct_from_raw_g_dps(tmp_path):
    from app.calibration import transform_packet_rows
    from app.slipper import normalize_packet

    # 레지스터 정수값(LSB)은 범위 설정이 없으면 거절한다(임의 기본 범위 추정 금지).
    raw_payload = build_packet(session_id="s", participant_id="B", device_pair_id="P", side="left", seq=0, t0_ms=BASE_MS, scenario="normal")
    raw_payload["imu_units"] = "mpu6050_lsb"
    raw_payload["rows"][0][5:11] = [1, 0, 0, 0, 0, 0]
    packet, errors = normalize_packet(raw_payload)
    assert packet is None and any("mpu6050_accel_range_g" in e or "mpu6050_gyro_range_dps" in e for e in errors)

    raw_payload["mpu6050_accel_range_g"] = 2
    raw_payload["mpu6050_gyro_range_dps"] = 250
    packet, errors = normalize_packet(raw_payload)
    assert packet is not None and errors == []
    physical_g_dps = {
        "rows": [copy.deepcopy(o) for o in raw_payload["rows"]],
        "imu_units": "mpu6050_raw",
        "imu_calibrated": False,
        "pressure_mode": "normalized",
    }
    for row in physical_g_dps["rows"]:
        row[5] = row[5] / 16384.0
        row[6] = row[6] / 16384.0
        row[7] = row[7] / 16384.0
        row[8] = row[8] / 131.0
        row[9] = row[9] / 131.0
        row[10] = row[10] / 131.0
    common = {"required": True, "status": "calibrated", "sides": {"left": {"status": "calibrated", "data": {"gyro_bias_rad_s": [0.0, 0.0, 0.0], "accel_offset_m_s2": [0.0, 0.0, 0.0], "accel_scale": [1.0, 1.0, 1.0]}}}}
    lsb_rows, lsb_info = transform_packet_rows(raw_payload["rows"], side="left", source="arduino_realtime", is_public_replay=False, sensor_meta=packet["sensor_meta"], calibration=common)
    raw_rows, raw_info = transform_packet_rows(physical_g_dps["rows"], side="left", source="arduino_realtime", is_public_replay=False, sensor_meta=physical_g_dps, calibration=common)
    assert lsb_info["register_lsb_conversion_applied"] is True and raw_info["register_lsb_conversion_applied"] is False
    for i in range(len(lsb_rows)):
        for idx in range(5, 11):
            assert abs(float(lsb_rows[i][idx]) - float(raw_rows[i][idx])) < 1e-9

    service = WalkCareService(tmp_path / "lsb.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        register_arduino(service, "ard-lsb", "ARD-PAIR-LSB")
        _calibration_payload(service, "ARD-PAIR-LSB")
        payload = build_packet(session_id="ard-lsb", participant_id="B", device_pair_id="ARD-PAIR-LSB", side="left", seq=0, t0_ms=BASE_MS, scenario="normal")
        payload["imu_units"] = "mpu6050_lsb"
        payload["mpu6050_accel_range_g"] = 2
        payload["mpu6050_gyro_range_dps"] = 250
        for row in payload["rows"]:
            row[5] = row[5] / 9.80665 * 16384.0
            row[6] = row[6] / 9.80665 * 16384.0
            row[7] = row[7] / 9.80665 * 16384.0
            row[8] = row[8] * 180.0 / math.pi * 131.0
            row[9] = row[9] * 180.0 / math.pi * 131.0
            row[10] = row[10] * 180.0 / math.pi * 131.0
        service.ingest_sensor_packet(payload)
        snap = service.get_sensor_session_snapshot("ard-lsb")
        assert snap["processing"]["register_lsb_conversion_packets"] == 1
        assert snap["processing"]["unit_conversion_applied_packets"] == 1
        assert snap["processing"]["imu_calibration_applied_packets"] == 1
        assert snap["imu_series"]["left"][0]["ax"] == pytest.approx(payload["rows"][0][5] / 16384.0 * 9.80665, rel=1e-6)
    finally:
        service.close()


def test_adc_missing_or_equal_calibration_is_insufficient_not_zero_pressure(tmp_path):
    service = WalkCareService(tmp_path / "adc.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        register_arduino(service, "adc-missing", "ADC-PAIR-1")
        base_cal = {
            "device_pair_id": "ADC-PAIR-1",
            "side": "both",
            "status": "calibrated",
            "gyro_bias_rad_s": [0.0, 0.0, 0.0],
            "accel_offset_m_s2": [0.0, 0.0, 0.0],
            "accel_scale": [1.0, 1.0, 1.0],
            "gravity_m_s2": 9.80665,
            "sample_rate_hz": 50.0,
            "axis_orientation": "test fixture only",
            "pressure_heel_unloaded": 0.0,
            "pressure_ball_unloaded": 0.0,
            "pressure_heel_worn": 1.0,
            "pressure_ball_worn": 1.0,
            "saturation_accel": False,
            "saturation_gyro": False,
        }
        assert service.submit_sensor_calibration(base_cal)["ok"] is True
        for seq in range(2):
            for side in ("left", "right"):
                service.ingest_sensor_packet(raw_mpu_packet("adc-missing", "ADC-PAIR-1", side, seq, BASE_MS + seq * 1000, pressure_mode="adc"))
        snap = service.get_sensor_session_snapshot("adc-missing")
        assert snap["processing"]["pressure_adc_missing_calibration_packets"] == 4
        assert snap["calibration"]["status"] != "calibrated"
        assert snap["calibration"]["adc_calibration"]["calibrated"] is False
        assert snap["display"]["state"] == "calibration_required"
        assert snap["quality"] == "insufficient"
        assert any("ADC 보정 미완료" in r for r in snap["reasons"])
        assert snap["pressure"]["left"]["heel"] == 0.0 and snap["steps"]["total"] == 0

        # 무부하와 착용 ADC 기준값이 동일해도 보정 불가로 처리한다.
        register_arduino(service, "adc-equal", "ADC-PAIR-2")
        equal_cal = copy.deepcopy(base_cal)
        equal_cal.update({"device_pair_id": "ADC-PAIR-2", "adc_heel_unloaded": 100.0, "adc_heel_worn": 100.0, "adc_ball_unloaded": 100.0, "adc_ball_worn": 900.0})
        assert service.submit_sensor_calibration(equal_cal)["ok"] is True
        for seq in range(2):
            for side in ("left", "right"):
                service.ingest_sensor_packet(raw_mpu_packet("adc-equal", "ADC-PAIR-2", side, seq, BASE_MS + seq * 1000, pressure_mode="adc"))
        eq = service.get_sensor_session_snapshot("adc-equal")
        assert eq["processing"]["pressure_adc_missing_calibration_packets"] == 4
        assert eq["calibration"]["status"] != "calibrated"
        assert eq["quality"] == "insufficient"
        assert eq["display"]["state"] == "calibration_required"
    finally:
        service.close()


def test_four_channel_pressure_gait_features(tmp_path):
    service = WalkCareService(tmp_path / "gait.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.register_sensor_session(
            {
                "session_id": "gait-normal",
                "participant_id": "B",
                "device_pair_id": "GAIT-PAIR",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        for sec in range(4):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="gait-normal", participant_id="B", device_pair_id="GAIT-PAIR", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal"))
        snap = service.get_sensor_session_snapshot("gait-normal")
        gait = snap["gait_features"]
        assert gait["pressure_available"] is True
        assert gait["steps"]["total"] == 8
        assert gait["contact_time_ms"]["left"]["count"] == 4
        assert gait["contact_time_ms"]["right"]["count"] == 4
        assert gait["contact_time_ms"]["left"]["mean_ms"] > 0
        assert gait["step_interval_ms"]["left"]["count"] == 3
        assert gait["step_interval_ms"]["right"]["count"] == 3
        assert gait["step_interval_ms"]["left"]["mean_ms"] == pytest.approx(1000.0, abs=60.0)
        assert gait["step_interval_ms"]["left"]["std_ms"] is not None
        assert gait["step_interval_ms"]["left"]["cv"] is not None
        # 같은 발 연속 접촉 간격과 양발 번갈아 접촉 간격을 구분한다.
        assert gait["same_foot_contact_interval_ms"]["left"]["mean_ms"] == pytest.approx(1000.0, abs=60.0)
        assert gait["alternating_step_interval_ms"]["mean_ms"] == pytest.approx(500.0, abs=60.0)
        assert gait["alternating_step_interval_ms"]["count"] >= 6
        assert gait["heel_to_ball_ms"]["left"]["count"] >= 1
        assert gait["heel_to_ball_ms"]["right"]["count"] >= 1
        assert gait["contact_time_asymmetry_ms"] is not None
        assert gait["stationary_seconds"] == 0
        assert len(gait["activity_by_minute"]) == 1
        assert gait["activity_by_minute"][0]["steps_total"] == 8

        service.register_sensor_session(
            {
                "session_id": "gait-still",
                "participant_id": "B",
                "device_pair_id": "GAIT-PAIR-2",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        for sec in range(3):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="gait-still", participant_id="B", device_pair_id="GAIT-PAIR-2", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="still"))
        still = service.get_sensor_session_snapshot("gait-still")
        assert still["gait_features"]["steps"]["total"] == 0
        assert still["gait_features"]["stationary_seconds"] == 3
        assert still["gait_features"]["contact_time_ms"]["left"]["count"] == 0
    finally:
        service.close()


def test_pressure_unavailable_public_replay_gait_features_are_null(tmp_path):
    service = WalkCareService(tmp_path / "gait-replay.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.register_sensor_session(
            {
                "session_id": "replay-gait",
                "participant_id": "B",
                "device_pair_id": "REPLAY-GAIT-PAIR",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
                "replay_source": "simul_public_imu",
                "replay_file": "x.csv",
                "replay_participant_id": "7",
            }
        )
        for sec in range(2):
            for side in ("left", "right"):
                packet = build_packet(session_id="replay-gait", participant_id="B", device_pair_id="REPLAY-GAIT-PAIR", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="normal")
                for row in packet["rows"]:
                    row[1] = 0.0
                    row[2] = 0.0
                service.ingest_sensor_packet(packet)
        snap = service.get_sensor_session_snapshot("replay-gait")
        gait = snap["gait_features"]
        assert snap["pressure_available"] is False
        assert gait["pressure_available"] is False
        assert gait["steps"] == {"left": None, "right": None, "total": None}
        assert gait["stationary_seconds"] is None
        assert gait["activity_by_minute"] == []
    finally:
        service.close()
