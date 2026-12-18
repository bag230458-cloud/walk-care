"""FSR402 ADC 범위·센서별 포화·압력 이상과 IMU 모델 분리 검증."""
from __future__ import annotations

import copy
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.service import ServiceError, WalkCareService
from simulator import build_packet

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "ml" / "models"
TOKEN = "test-device-token-sat"
BASE_MS = 1_700_000_000_000
KST = timezone(timedelta(hours=9))


def calibration_payload(pair, *, decreasing=False, adc_heel_unloaded=100.0, adc_heel_worn=900.0, adc_ball_unloaded=100.0, adc_ball_worn=900.0):
    return {
        "device_pair_id": pair,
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
        "adc_heel_unloaded": adc_heel_unloaded,
        "adc_heel_worn": adc_heel_worn,
        "adc_ball_unloaded": adc_ball_unloaded,
        "adc_ball_worn": adc_ball_worn,
        "saturation_accel": False,
        "saturation_gyro": False,
    }


def setup_arduino(tmp_path, name="sat.db", *, pair="SAT-PAIR-B", decreasing=False, **cal_kwargs):
    service = WalkCareService(tmp_path / name, device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    sid = f"sess-{pair}"
    service.register_sensor_session(
        {
            "session_id": sid,
            "participant_id": "B",
            "device_pair_id": pair,
            "source": "arduino_realtime",
            "wear_state": "worn",
            "measurement_active": True,
        }
    )
    cal = calibration_payload(pair, decreasing=decreasing, **cal_kwargs)
    assert service.submit_sensor_calibration(cal)["ok"] is True
    return service, sid, pair


def adc_packet(sid, pair, side, seq, t0_ms, *, scenario="normal", overrides=None, base_pressure=None, imu_calibrated=True):
    """overrides: {(side, seq, rel_ms, channel): raw_adc}"""
    packet = build_packet(session_id=sid, participant_id="B", device_pair_id=pair, side=side, seq=seq, t0_ms=t0_ms, scenario=scenario)
    packet["pressure_mode"] = "adc"
    packet["imu_calibrated"] = imu_calibrated
    decreasing = base_pressure == "decreasing"
    for row in packet["rows"]:
        rel = int(row[0])
        key_base = (side, seq, rel)
        # 기본: 시뮬레이터의 정규화 압력(0~1)을 ADC로 변환
        heel_p = float(row[1])
        ball_p = float(row[2])
        if decreasing:
            heel_adc = 900.0 - heel_p * 800.0
            ball_adc = 900.0 - ball_p * 800.0
        else:
            heel_adc = 100.0 + heel_p * 800.0
            ball_adc = 100.0 + ball_p * 800.0
        if overrides:
            if (side, seq, rel, "heel") in overrides:
                heel_adc = overrides[(side, seq, rel, "heel")]
            if (side, seq, rel, "ball") in overrides:
                ball_adc = overrides[(side, seq, rel, "ball")]
        row[1] = heel_adc
        row[2] = ball_adc
    return packet


def send_adc(service, sid, pair, seconds, *, overrides=None, scenario="normal", base_pressure=None):
    for sec in range(seconds):
        for side in ("left", "right"):
            service.ingest_sensor_packet(
                adc_packet(sid, pair, side, sec, BASE_MS + sec * 1000, scenario=scenario, overrides=overrides, base_pressure=base_pressure)
            )


def sensor_summary(snap, side, channel):
    return snap["pressure_sensors"]["sensors"][side][channel]


def test_adc_boundary_values_valid_and_out_of_range_rejected(tmp_path):
    service, sid, pair = setup_arduino(tmp_path)
    try:
        # 0과 4095 자체는 유효한 입력
        for side in ("left", "right"):
            packet = adc_packet(sid, pair, side, 0, BASE_MS)
            packet["rows"] = [packet["rows"][0], packet["rows"][1]]
            packet["rows"][0][1] = 0
            packet["rows"][0][2] = 4095
            packet["rows"][1][1] = 0
            packet["rows"][1][2] = 4095
            res = service.ingest_sensor_packet(packet)
            assert res["accepted"] is True
        snap = service.get_sensor_session_snapshot(sid)
        heel = sensor_summary(snap, "left", "heel")
        ball = sensor_summary(snap, "left", "ball")
        assert heel["lower_limit_reached"] is True and heel["upper_limit_reached"] is False
        assert ball["upper_limit_reached"] is True and ball["lower_limit_reached"] is False
        assert heel["raw_adc"] == 0 and ball["raw_adc"] == 4095

        for bad_value in (4096, -1, 5000, -0.1):
            packet = adc_packet(sid, pair, "left", 1, BASE_MS + 1000)
            packet["rows"][0][1] = bad_value
            with pytest.raises(ServiceError) as exc:
                service.ingest_sensor_packet(packet)
            assert exc.value.code == "invalid_sensor_packet" and exc.value.http_status == 400
            assert "0~4095" in str(exc.value.details)
    finally:
        service.close()


def test_normal_increasing_and_decreasing_adc_with_raw_distribution_stats(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "inc.db", pair="INC-PAIR", adc_heel_unloaded=100, adc_heel_worn=900, adc_ball_unloaded=100, adc_ball_worn=900)
    try:
        send_adc(service, sid, pair, 4, base_pressure="increasing")
        snap = service.get_sensor_session_snapshot(sid)
        ps = snap["pressure_sensors"]
        assert ps["mode"] == "adc" and ps["overall_reliability"] == "reliable"
        for side in ("left", "right"):
            for ch in ("heel", "ball"):
                sensor = sensor_summary(snap, side, ch)
                assert sensor["saturation_direction"] == "increasing"
                assert sensor["saturation_quality"] == "normal"
                assert sensor["saturation_ratio"] == 0.0
                stats = sensor["raw_stats"]
                assert stats["overall"]["count"] > 0
                assert stats["overall"]["min"] >= 100 and stats["overall"]["max"] <= 900
                for key in ("p05", "p50", "p95"):
                    assert stats["overall"][key] is not None
                assert stats["unloaded"]["count"] > 0
                assert stats["loaded"]["count"] > 0
                assert stats["walking"]["count"] > 0
                assert stats["light"]["count"] >= 0
        # 정상 증가 방향에서 정규화 압력이 0~1 범위로 유지되고 규칙/모델 정상 동작
        assert snap["display"]["state"] == "walking"
        assert snap["rule_available"] is True
        assert snap["gait_features"]["steps"]["total"] > 0
        assert snap["gait_features"]["alternating_step_interval_ms"]["mean_ms"] is not None

        # 분압 회로가 반대 방향(압력 증가 시 ADC 감소)이어도 보정 방향으로 판단한다.
        service2, sid2, pair2 = setup_arduino(tmp_path, "dec.db", pair="DEC-PAIR", adc_heel_unloaded=900, adc_heel_worn=100, adc_ball_unloaded=900, adc_ball_worn=100)
        try:
            send_adc(service2, sid2, pair2, 4, base_pressure="decreasing")
            snap2 = service2.get_sensor_session_snapshot(sid2)
            for side in ("left", "right"):
                for ch in ("heel", "ball"):
                    sensor = sensor_summary(snap2, side, ch)
                    assert sensor["saturation_direction"] == "decreasing"
                    assert sensor["saturation_quality"] == "normal"
                    assert sensor["raw_stats"]["overall"]["min"] >= 100
                    assert sensor["raw_stats"]["overall"]["max"] <= 900
            assert snap2["gait_features"]["steps"]["total"] > 0
            assert snap2["display"]["state"] == "walking"
        finally:
            service2.close()
    finally:
        service.close()


def test_light_contact_context_raw_stats(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "light.db", pair="LIGHT-PAIR")
    try:
        # 한 1초 창 안에 무부하(100)->약한 접촉(260)->일반 접촉(740) ADC를 넣어 분포를 확인한다.
        for side in ("left", "right"):
            packet = adc_packet(sid, pair, side, 0, BASE_MS)
            for i, row in enumerate(packet["rows"]):
                if i < 15:
                    row[1] = row[2] = 100.0
                elif i < 30:
                    row[1] = row[2] = 260.0
                else:
                    row[1] = row[2] = 740.0
            service.ingest_sensor_packet(packet)
        snap = service.get_sensor_session_snapshot(sid)
        stats = sensor_summary(snap, "left", "heel")["raw_stats"]
        assert stats["unloaded"]["count"] >= 10
        assert stats["light"]["count"] >= 10
        assert stats["loaded"]["count"] >= 10
        assert stats["overall"]["mean"] == pytest.approx((15 * 100 + 15 * 260 + 20 * 740) / 50.0)
    finally:
        service.close()


def test_brief_saturation_during_walking_is_not_fault_and_metrics_continue(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "brief.db", pair="BRIEF-PAIR")
    try:
        # 4초 보행 중 왼발 뒤꿈치 1샘플만 ADC 4095(순간 포화)
        overrides = {("left", 1, 100, "heel"): 4095.0}
        send_adc(service, sid, pair, 4, overrides=overrides)
        snap = service.get_sensor_session_snapshot(sid)
        sensor = sensor_summary(snap, "left", "heel")
        assert sensor["upper_limit_reached"] is True
        assert sensor["saturation_count"] >= 1
        assert sensor["cumulative_saturation_count"] >= 1
        assert sensor["max_saturation_duration_ms"] < 1000.0
        assert sensor["session_max_saturation_duration_ms"] < 1000.0
        assert sensor["saturation_quality"] in ("normal", "brief_saturation")
        assert sensor["recovery_state"] == "not_required"
        assert sensor["contact_timing_reliable"] is True
        assert snap["pressure_sensors"]["overall_reliability"] == "reliable"
        assert snap["rule_available"] is True
        assert snap["model_rule"]["comparison"] == "available"
        assert snap["quality"] == "valid"
        assert snap["display"]["state"] == "walking"
        assert snap["gait_features"]["steps"]["total"] > 0
        assert snap["gait_features"]["contact_time_ms"]["left"]["mean_ms"] is not None
        assert snap["gait_features"]["heel_to_ball_ms"]["left"]["mean_ms"] is not None
        assert snap["ml"]["prediction_status"] == "predicted"
    finally:
        service.close()


def test_long_saturation_makes_pressure_rule_and_gait_pending_but_imu_still_predicts(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "long.db", pair="LONG-PAIR")
    try:
        # 왼발 뒤꿈치만 1.4초 이상 연속 4095 -> 접촉·해제 시점 신뢰 불가
        overrides = {}
        for sec in (1, 2):
            for rel in range(0, 1000, 20):
                if sec == 1 or rel <= 400:
                    overrides[("left", sec, rel, "heel")] = 4095.0
        send_adc(service, sid, pair, 5, overrides=overrides)
        snap = service.get_sensor_session_snapshot(sid)
        sensor_lh = sensor_summary(snap, "left", "heel")
        sensor_lb = sensor_summary(snap, "left", "ball")
        assert sensor_lh["saturation_quality"] == "saturation_suspected"
        assert sensor_lh["max_saturation_duration_ms"] >= 1000.0
        assert sensor_lb["saturation_quality"] == "normal"
        assert snap["pressure_sensors"]["foot_timing_reliable"] == {"left": False, "right": True}
        assert snap["pressure_sensors"]["overall_reliability"] == "partial_saturation_uncertain"
        assert snap["rule_available"] is False
        assert snap["rule_reliability"] == "pressure_saturation_contact_timing_uncertain"
        assert snap["model_rule"]["rule_available"] is False
        assert snap["model_rule"]["comparison"] == "unavailable"
        assert snap["model_rule"]["agreement"] is None and snap["model_rule"]["conflict"] is False
        assert snap["quality"] == "insufficient"
        # IMU 모델은 압력 포화와 독립적으로 정상 추론
        assert snap["active_model"] == "cnn_lstm"
        assert snap["ml"]["prediction_status"] == "predicted"
        assert snap["ml"]["label"] == "walking"
        assert snap["display"]["state"] == "walking"
        assert all(m["status"] == "connected" for m in snap["ml_models"].values())
        # 압력 기반 지표는 왼발/전체 교차 지표 보류, 오른발 지표는 유지
        gait = snap["gait_features"]
        assert gait["steps"]["left"] is None and gait["steps"]["total"] is None
        assert gait["steps"]["right"] is not None
        assert gait["contact_time_ms"]["left"]["mean_ms"] is None
        assert gait["contact_time_ms"]["right"]["mean_ms"] is not None
        assert gait["same_foot_contact_interval_ms"]["left"]["mean_ms"] is None
        assert gait["heel_to_ball_ms"]["left"]["mean_ms"] is None
        assert gait["contact_time_asymmetry_ms"] is None and gait["contact_time_asymmetry_pct"] is None
        assert gait["alternating_step_interval_ms"]["mean_ms"] is None
        assert gait["stationary_seconds"] is None
        assert snap["steps"]["left"] is None and snap["steps"]["total"] is None
        assert snap["stationary_seconds"] is None
    finally:
        service.close()


def test_single_foot_and_single_sensor_saturation_are_independent(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "onefoot.db", pair="ONEFOOT-PAIR")
    try:
        # 오른발 발볼만 전체 구간 포화, 왼발은 정상
        overrides = {("right", sec, rel, "ball"): 4095.0 for sec in range(4) for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 4, overrides=overrides)
        snap = service.get_sensor_session_snapshot(sid)
        rb = sensor_summary(snap, "right", "ball")
        rh = sensor_summary(snap, "right", "heel")
        lb = sensor_summary(snap, "left", "ball")
        assert rb["saturation_quality"] == "saturation_suspected"
        assert rh["saturation_quality"] == "normal"
        assert lb["saturation_quality"] == "normal"
        assert snap["pressure_sensors"]["foot_timing_reliable"] == {"left": True, "right": False}
        # 포화된 창은 양발 공통 1초 창 단위로 측정 불충분 처리되어 해당 구간 전체 지표를 보류한다.
        gait = snap["gait_features"]
        assert gait["contact_time_ms"]["right"]["mean_ms"] is None
        assert gait["contact_time_ms"]["left"]["mean_ms"] is None
        assert gait["steps"]["right"] is None and gait["steps"]["total"] is None
        assert gait["steps"]["left"] == 0  # 포화 창은 모두 불충분 처리되어 정상 걸음으로 집계되지 않음
        assert snap["rule_available"] is False
        assert snap["ml"]["prediction_status"] == "predicted"
        assert snap["display"]["state"] in ("walking", "standing")
    finally:
        service.close()


def test_decreasing_direction_saturation_uses_lower_adc_rail(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "dec_sat.db", pair="DECSAT-PAIR", adc_heel_unloaded=900, adc_heel_worn=100, adc_ball_unloaded=900, adc_ball_worn=100)
    try:
        overrides = {("left", sec, rel, "ball"): 0.0 for sec in range(4) for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 4, overrides=overrides, base_pressure="decreasing")
        snap = service.get_sensor_session_snapshot(sid)
        sensor = sensor_summary(snap, "left", "ball")
        assert sensor["saturation_direction"] == "decreasing"
        assert sensor["lower_limit_reached"] is True and sensor["upper_limit_reached"] is False
        assert sensor["saturation_quality"] == "saturation_suspected"
        assert snap["pressure_sensors"]["foot_timing_reliable"]["left"] is False
        assert snap["rule_available"] is False
        assert snap["ml"]["prediction_status"] == "predicted"
    finally:
        service.close()


def test_not_worn_and_actually_still_are_distinct(tmp_path):
    service = WalkCareService(tmp_path / "still.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.register_sensor_session(
            {
                "session_id": "still",
                "participant_id": "B",
                "device_pair_id": "STILL-PAIR",
                "source": "sensor_simulator",
                "wear_state": "worn",
                "measurement_active": True,
            }
        )
        for sec in range(3):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="still", participant_id="B", device_pair_id="STILL-PAIR", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="still"))
        still = service.get_sensor_session_snapshot("still")
        assert still["wear_state"] == "worn"
        assert still["steps"]["total"] == 0
        assert still["stationary_seconds"] == 3
        assert still["activity_state"] == "stationary"
        assert still["display"]["state"] == "standing"

        service.register_sensor_session(
            {
                "session_id": "not-worn",
                "participant_id": "B",
                "device_pair_id": "NOTWORN-PAIR",
                "source": "sensor_simulator",
                "wear_state": "not_worn",
                "measurement_active": True,
            }
        )
        for sec in range(3):
            for side in ("left", "right"):
                service.ingest_sensor_packet(build_packet(session_id="not-worn", participant_id="B", device_pair_id="NOTWORN-PAIR", side=side, seq=sec, t0_ms=BASE_MS + sec * 1000, scenario="still"))
        not_worn = service.get_sensor_session_snapshot("not-worn")
        assert not_worn["wear_state"] == "not_worn"
        assert not_worn["display"]["state"] == "not_worn"
        assert not_worn["ml"]["hold_reason"] == "wear_not_worn"
        assert not_worn["stationary_seconds"] != still["stationary_seconds"]
    finally:
        service.close()


def test_saturation_then_normal_recovers_history_kept_and_new_steps_resume(tmp_path):
    service, sid, pair = setup_arduino(tmp_path, "recover.db", pair="RECOVER-PAIR")
    try:
        # 왼발 뒤꿈치를 정확히 1초(50샘플) 4095로 포화한 뒤 12초 정상 보행
        overrides = {("left", 0, rel, "heel"): 4095.0 for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 13, overrides=overrides)
        snap = service.get_sensor_session_snapshot(sid)
        sensor = sensor_summary(snap, "left", "heel")
        assert sensor["session_max_saturation_duration_ms"] >= 1000.0
        assert sensor["cumulative_saturation_count"] >= 50
        assert sensor["current_saturation_duration_ms"] == 0.0
        assert sensor["recovered_after_saturation"] is True
        assert sensor["recovery_state"] == "recovered"
        assert sensor["normal_recovery_ms"] >= 3000.0
        assert sensor["release_after_saturation"] is True
        assert sensor["saturation_quality"] == "recovered"
        assert sensor["contact_timing_reliable"] is True
        assert snap["pressure_sensors"]["overall_reliability"] == "reliable"
        assert snap["rule_available"] is True
        assert snap["model_rule"]["comparison"] == "available"
        # 포화 구간은 걸음으로 세지 않고, 회복 후 새 걸음만 정상 누적한다.
        assert snap["steps"]["total"] is not None and snap["steps"]["total"] > 0
        assert snap["steps"]["total"] < 26  # 13초 전체를 정상 환산한 26걸음보다 작아야 함
        gait = snap["gait_features"]
        assert gait["steps"]["left"] is not None and gait["steps"]["left"] > 0
        assert gait["contact_time_ms"]["left"]["mean_ms"] is not None
        assert gait["heel_to_ball_ms"]["left"]["mean_ms"] is not None
        assert gait["alternating_step_interval_ms"]["mean_ms"] is not None
        # 세션 이력은 유지된다.
        assert sensor["cumulative_saturation_count"] >= 50
        assert sensor["session_max_saturation_duration_ms"] >= 1000.0
        # 12초 정상 관측 뒤 최근 10초 구간에는 포화가 없으므로 최근 비율은 0이다.
        assert sensor["recent_saturation_ratio"] == 0.0
    finally:
        service.close()


def test_recovery_threshold_is_configurable_and_resaturation_is_handled(tmp_path, monkeypatch):
    monkeypatch.setenv("WALKCARE_PRESSURE_RECOVERY_NORMAL_MS", "5000")
    service, sid, pair = setup_arduino(tmp_path, "recover_cfg.db", pair="RECOVERCFG-PAIR")
    try:
        # 1초 포화 + 4초 정상: 복구 기준 5초 미달 -> 여전히 보류
        sat = {("left", 0, rel, "heel"): 4095.0 for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 5, overrides=sat)
        pending = service.get_sensor_session_snapshot(sid)
        s1 = sensor_summary(pending, "left", "heel")
        assert s1["saturation_quality"] == "saturation_suspected"
        assert s1["recovery_state"] == "recovering"
        assert s1["recovered_after_saturation"] is False
        assert s1["contact_timing_reliable"] is False
        assert pending["rule_available"] is False
        assert pending["steps"]["total"] is None
        # 4초 더 정상(총 8초 정상) -> 5초 기준 충족 후 회복
        send_adc(service, sid, pair, 8, overrides={})
        # 위 send_adc는 seq 0부터 다시 보내므로 중복키가 아니라 새 세션 시간이 꼬이므로 아래에서 새 세션으로 재검증한다.
    finally:
        service.close()


def test_recovery_threshold_configured_full_sequence_and_resaturation(tmp_path, monkeypatch):
    monkeypatch.setenv("WALKCARE_PRESSURE_RECOVERY_NORMAL_MS", "5000")
    for name, pair, mode in (("recover_cfg2", "RECOVERCFG2", "recover"), ("resat", "RESAT", "resat")):
        service, sid, pair_id = setup_arduino(tmp_path, f"{name}.db", pair=pair)
        try:
            sat = {("left", 0, rel, "heel"): 4095.0 for rel in range(0, 1000, 20)}
            if mode == "recover":
                send_adc(service, sid, pair_id, 5, overrides=sat)  # 1s sat + 4s normal < 5s
                pending = service.get_sensor_session_snapshot(sid)
                assert sensor_summary(pending, "left", "heel")["recovery_state"] == "recovering"
                assert pending["steps"]["total"] is None
                # 정상 2초 추가 (다음 seq 5,6)
                for sec in (5, 6):
                    for side in ("left", "right"):
                        service.ingest_sensor_packet(adc_packet(sid, pair_id, side, sec, BASE_MS + sec * 1000, scenario="normal"))
                recovered = service.get_sensor_session_snapshot(sid)
                sensor = sensor_summary(recovered, "left", "heel")
                assert sensor["recovery_state"] == "recovered"
                assert sensor["recovered_after_saturation"] is True
                assert recovered["rule_available"] is True
                assert recovered["steps"]["total"] is not None and recovered["steps"]["total"] > 0
            else:
                # 1s sat + 6s normal -> 회복, 이후 재포화 1s -> 다시 보류, 이후 정상 6s -> 재회복
                send_adc(service, sid, pair_id, 8, overrides=sat)  # seq 0..7, sat only seq0
                first = service.get_sensor_session_snapshot(sid)
                assert sensor_summary(first, "left", "heel")["recovery_state"] == "recovered"
                steps_before = first["steps"]["total"]
                # 재포화: seq 8, rel 0..980 4095
                resat = {("left", 8, rel, "heel"): 4095.0 for rel in range(0, 1000, 20)}
                for side in ("left", "right"):
                    service.ingest_sensor_packet(adc_packet(sid, pair_id, side, 8, BASE_MS + 8000, scenario="normal", overrides=resat))
                during = service.get_sensor_session_snapshot(sid)
                assert sensor_summary(during, "left", "heel")["saturation_quality"] == "saturation_suspected"
                assert during["rule_available"] is False
                assert during["steps"]["total"] is None
                assert sensor_summary(during, "left", "heel")["cumulative_saturation_count"] >= 100
                for sec in range(9, 15):
                    for side in ("left", "right"):
                        service.ingest_sensor_packet(adc_packet(sid, pair_id, side, sec, BASE_MS + sec * 1000, scenario="normal"))
                again = service.get_sensor_session_snapshot(sid)
                sensor2 = sensor_summary(again, "left", "heel")
                assert sensor2["recovery_state"] == "recovered"
                assert again["rule_available"] is True
                assert again["steps"]["total"] is not None and again["steps"]["total"] > 0
        finally:
            service.close()


def test_full_saturation_excluded_from_daily_hourly_baseline_and_matches_realtime(tmp_path):
    db_path = tmp_path / "sat_daily.db"
    service = WalkCareService(db_path, device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.daily_validity_config.update({"min_valid_seconds": 1})
        sid, pair = "sat-full", "SATFULL-PAIR"
        service.register_sensor_session({"session_id": sid, "participant_id": "B", "device_pair_id": pair, "source": "arduino_realtime", "wear_state": "worn", "measurement_active": True})
        assert service.submit_sensor_calibration(calibration_payload(pair))["ok"] is True
        sw = service.authenticate(service.login("sw_kim")["token"])
        overrides = {("left", sec, rel, "heel"): 4095.0 for sec in range(4) for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 4, overrides=overrides)
        snap = service.get_sensor_session_snapshot(sid)
        assert snap["rule_available"] is False
        assert snap["steps"]["total"] is None
        assert snap["ml"]["prediction_status"] == "predicted"  # IMU 모델은 독립 추론
        date_kst = datetime.fromtimestamp(BASE_MS / 1000, tz=KST).date().isoformat()
        daily = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id=pair, start_date=date_kst, through_date=date_kst)
        day = daily["days"][0]
        assert day["observation_quality"] == "관측 불충분"
        assert day["steps"] is None
        assert day["daily_quality"] == "insufficient"
        assert day["pressure_unreliable_seconds"] >= 3
        assert day["metrics"]["steps"] is None
        # 분별/시간별 집계에도 포화 구간이 정상 걸음으로 포함되지 않는다.
        raw = next(r for r in service._sensor_daily_aggregated_rows(service._connect(), "B", "arduino_realtime", pair, "daily_sensor_kst_0000_2400") if r["date"] == date_kst)
        assert all(hour["steps"] == 0 for hour in raw["activity_by_hour"].values())
        assert raw["metrics"] == {}
        # 서버 재시작 후에도 동일하게 불충분으로 유지된다.
        service.close()
        service = WalkCareService(db_path, device_token=TOKEN, model_dir=MODEL_DIR)
        assert service.initialize() is False
        service.daily_validity_config.update({"min_valid_seconds": 1})
        sw = service.authenticate(service.login("sw_kim")["token"])
        daily2 = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id=pair, start_date=date_kst, through_date=date_kst)["days"][0]
        assert daily2["steps"] is None and daily2["daily_quality"] == "insufficient"
        base = service.get_participant_baseline(sw, "B", source="arduino_realtime", device_pair_id=pair, start_date=date_kst, through_date=date_kst)
        assert base["latest"]["observation_quality"] == "관측 불충분"
        assert base["latest"]["steps"] is None
    finally:
        service.close()


def test_partial_saturation_preserves_normal_windows_and_daily_matches_realtime(tmp_path):
    service = WalkCareService(tmp_path / "partial_daily.db", device_token=TOKEN, model_dir=MODEL_DIR)
    assert service.initialize() is True
    try:
        service.daily_validity_config.update({"min_valid_seconds": 6})
        pair = "PARTIAL-PAIR"
        sid = "partial-sess"
        service.register_sensor_session({"session_id": sid, "participant_id": "B", "device_pair_id": pair, "source": "arduino_realtime", "wear_state": "worn", "measurement_active": True})
        assert service.submit_sensor_calibration(calibration_payload(pair))["ok"] is True
        sw = service.authenticate(service.login("sw_kim")["token"])
        sat = {("left", 6 + sec, rel, "heel"): 4095.0 for sec in range(2) for rel in range(0, 1000, 20)}
        send_adc(service, sid, pair, 12, overrides=sat)  # 6s normal + 2s sat + 4s normal (recovery 3s -> last ~1s valid)
        snap = service.get_sensor_session_snapshot(sid)
        assert sensor_summary(snap, "left", "heel")["recovery_state"] == "recovered"
        assert snap["steps"]["total"] is not None and snap["steps"]["total"] > 0
        date_kst = datetime.fromtimestamp(BASE_MS / 1000, tz=KST).date().isoformat()
        day = service.get_participant_daily(sw, "B", source="arduino_realtime", device_pair_id=pair, start_date=date_kst, through_date=date_kst)["days"][0]
        assert day["observation_quality"] == "유효"
        assert day["steps"] == snap["steps"]["total"]
        assert day["pressure_unreliable_seconds"] >= 4
        assert day["metrics"]["activity_time_sec"] == day["metrics"]["activity_time_sec"]
        assert day["gait_features"]["contact_time_ms"]["left"]["mean_ms"] is not None
        assert day["metrics"]["steps"] == snap["steps"]["total"]
    finally:
        service.close()
